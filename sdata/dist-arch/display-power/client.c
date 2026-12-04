#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <glob.h>
#include <limits.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>

#include "output-power-client.h"

#ifndef DRM_ROOT
#define DRM_ROOT "/sys/class/drm"
#endif

enum { UNKNOWN = -1, OFF = ZWLR_OUTPUT_POWER_V1_MODE_OFF, ON = ZWLR_OUTPUT_POWER_V1_MODE_ON };
enum connector_kind { EXCLUDED, UNAVAILABLE, PHYSICAL };

struct output {
    struct wl_list link;
    struct wl_output *proxy;
    struct zwlr_output_power_v1 *power;
    uint32_t global;
    char *name;
    int mode;
    int initial;
    bool removed;
    bool failed;
    bool sent;
};

struct session {
    struct wl_display *display;
    struct zwlr_output_power_manager_v1 *manager;
    uint32_t manager_global;
    struct wl_list outputs;
};

static bool connector_name(const char *name) {
    // Match kernel connector names. DP MST can append another numeric segment.
    static const char *prefixes[] = {
        "DP-", "eDP-", "HDMI-A-", "HDMI-B-", "DVI-I-", "DVI-D-",
        "DVI-A-", "VGA-", "LVDS-", "DSI-", "DPI-",
    };
    for (size_t i = 0; i < sizeof(prefixes) / sizeof(*prefixes); ++i) {
        size_t length = strlen(prefixes[i]);
        if (strncmp(name, prefixes[i], length) != 0)
            continue;
        const char *p = name + length;
        while (true) {
            size_t digits = strspn(p, "0123456789");
            if (!digits)
                return false;
            p += digits;
            if (*p != '-')
                return *p == '\0';
            ++p;
        }
    }
    return false;
}

static enum connector_kind local_gpu(const char *status_path) {
    static const char *drivers[] = {
        "amdgpu", "radeon", "i915", "xe", "nouveau", "nvidia", "msm", "vc4", "rockchip",
    };
    // Read the owning DRM card driver. USB/emulated and virtual DRM drivers
    // are outside this command's scope.
    const char *card = status_path + sizeof(DRM_ROOT);
    size_t card_length = strcspn(card, "-");
    char path[PATH_MAX], driver[PATH_MAX];
    if (snprintf(path, sizeof(path), DRM_ROOT "/%.*s/device/driver", (int)card_length, card) >= (int)sizeof(path))
        return UNAVAILABLE;
    ssize_t length = readlink(path, driver, sizeof(driver) - 1);
    if (length < 0 || length == sizeof(driver) - 1)
        return UNAVAILABLE;
    driver[length] = '\0';
    const char *base = strrchr(driver, '/');
    base = base ? base + 1 : driver;
    for (size_t i = 0; i < sizeof(drivers) / sizeof(*drivers); ++i)
        if (strcmp(base, drivers[i]) == 0)
            return PHYSICAL;
    if (strcmp(base, "vkms") == 0 || strcmp(base, "evdi") == 0 || strcmp(base, "virtio_gpu") == 0 ||
        strcmp(base, "qxl") == 0 || strcmp(base, "vmwgfx") == 0)
        return EXCLUDED;
    return UNAVAILABLE;
}

static enum connector_kind connector_kind(const char *name) {
    if (!name || !connector_name(name) || strlen(name) > 64)
        return EXCLUDED;

    char pattern[sizeof(DRM_ROOT) + 96];
    snprintf(pattern, sizeof(pattern), DRM_ROOT "/card[0-9]*-%s/status", name);
    glob_t paths = {0};
    enum connector_kind kind = UNAVAILABLE;
    if (glob(pattern, GLOB_ERR, NULL, &paths) == 0 && paths.gl_pathc == 1) {
        kind = local_gpu(paths.gl_pathv[0]);
        if (kind == PHYSICAL) {
            FILE *file = fopen(paths.gl_pathv[0], "r");
            char line[32];
            if (!file || !fgets(line, sizeof(line), file))
                kind = UNAVAILABLE;
            else if (strcmp(line, "connected\n") != 0)
                kind = strcmp(line, "disconnected\n") == 0 ? EXCLUDED : UNAVAILABLE;
            if (file)
                fclose(file);
        }
    }
    globfree(&paths);
    return kind;
}

static void output_name(void *data, struct wl_output *proxy, const char *name) {
    (void)proxy;
    struct output *output = data;
    free(output->name);
    output->name = strdup(name);
}

static void output_geometry(void *data, struct wl_output *proxy, int32_t x, int32_t y,
                            int32_t width, int32_t height, int32_t subpixel, const char *make,
                            const char *model, int32_t transform) {}
static void output_mode(void *data, struct wl_output *proxy, uint32_t flags, int32_t width, int32_t height, int32_t refresh) {}
static void output_done(void *data, struct wl_output *proxy) {}
static void output_scale(void *data, struct wl_output *proxy, int32_t scale) {}
static void output_description(void *data, struct wl_output *proxy, const char *description) {}

static const struct wl_output_listener output_listener = {
    .geometry = output_geometry, .mode = output_mode, .done = output_done, .scale = output_scale,
    .name = output_name, .description = output_description,
};

static void power_mode(void *data, struct zwlr_output_power_v1 *power, uint32_t mode) {
    (void)power;
    struct output *output = data;
    if (mode == ON || mode == OFF)
        output->mode = mode;
    else
        output->failed = true;
}

static void power_failed(void *data, struct zwlr_output_power_v1 *power) {
    (void)power;
    struct output *output = data;
    output->failed = true;
}

static const struct zwlr_output_power_v1_listener power_listener = {
    .mode = power_mode, .failed = power_failed,
};

static void global_added(void *data, struct wl_registry *registry, uint32_t name, const char *interface, uint32_t version) {
    struct session *session = data;
    if (strcmp(interface, zwlr_output_power_manager_v1_interface.name) == 0 && version >= 1 && !session->manager) {
        session->manager = wl_registry_bind(registry, name, &zwlr_output_power_manager_v1_interface, 1);
        session->manager_global = name;
    }
    if (strcmp(interface, wl_output_interface.name) != 0 || version < 4)
        return;

    struct output *output = calloc(1, sizeof(*output));
    if (!output)
        exit(3);
    output->global = name;
    output->mode = UNKNOWN;
    output->initial = UNKNOWN;
    output->proxy = wl_registry_bind(registry, name, &wl_output_interface, 4);
    wl_output_add_listener(output->proxy, &output_listener, output);
    wl_list_insert(session->outputs.prev, &output->link);
}

static void global_removed(void *data, struct wl_registry *registry, uint32_t name) {
    (void)registry;
    struct session *session = data;
    if (name == session->manager_global)
        session->manager_global = 0;

    struct output *output;
    wl_list_for_each(output, &session->outputs, link) {
        if (output->global == name)
            output->removed = true;
    }
}

static const struct wl_registry_listener registry_listener = {
    .global = global_added, .global_remove = global_removed,
};

static int64_t milliseconds(void) {
    struct timespec time;
    clock_gettime(CLOCK_MONOTONIC, &time);
    return (int64_t)time.tv_sec * 1000 + time.tv_nsec / 1000000;
}

static bool read_events(struct wl_display *display, int64_t deadline) {
    if (wl_display_prepare_read(display) != 0)
        return wl_display_dispatch_pending(display) >= 0;

    struct pollfd fd = { .fd = wl_display_get_fd(display), .events = POLLIN };
    if (wl_display_flush(display) < 0) {
        if (errno != EAGAIN) {
            wl_display_cancel_read(display);
            return false;
        }
        fd.events |= POLLOUT;
    }
    int64_t remaining = deadline - milliseconds();
    if (remaining <= 0 || poll(&fd, 1, (int)remaining) <= 0 || !(fd.revents & POLLIN)) {
        wl_display_cancel_read(display);
        return remaining > 0 && (fd.revents & POLLOUT);
    }
    return wl_display_read_events(display) >= 0 && wl_display_dispatch_pending(display) >= 0;
}

static void sync_done(void *data, struct wl_callback *callback, uint32_t serial) {
    (void)callback;
    (void)serial;
    *(bool *)data = true;
}

static const struct wl_callback_listener sync_listener = { .done = sync_done };

static bool sync_display(struct wl_display *display, int64_t deadline) {
    bool done = false;
    struct wl_callback *callback = wl_display_sync(display);
    if (!callback)
        return false;
    wl_callback_add_listener(callback, &sync_listener, &done);
    while (!done && read_events(display, deadline))
        continue;
    wl_callback_destroy(callback);
    return done;
}

static bool unique_live_output(struct session *session, const struct output *target) {
    struct output *output;
    wl_list_for_each(output, &session->outputs, link) {
        if (output != target && !output->removed && output->name && strcmp(output->name, target->name) == 0)
            return false;
    }
    return !target->removed;
}

static bool matches(const struct output *output, const char *target) {
    return output->name && (!target || strcmp(output->name, target) == 0);
}

static void select_outputs(struct session *session, const char *target) {
    struct output *output;
    wl_list_for_each(output, &session->outputs, link) {
        if (!matches(output, target) || !unique_live_output(session, output) || connector_kind(output->name) != PHYSICAL)
            continue;
        output->power = zwlr_output_power_manager_v1_get_output_power(session->manager, output->proxy);
        zwlr_output_power_v1_add_listener(output->power, &power_listener, output);
    }
}

static void request_off(struct session *session) {
    struct output *output;
    wl_list_for_each(output, &session->outputs, link) {
        if (!output->power || output->removed || output->failed || !session->manager_global ||
            !unique_live_output(session, output) || connector_kind(output->name) != PHYSICAL)
            continue;
        output->initial = output->mode;
        if (output->initial == ON) {
            output->sent = true;
            zwlr_output_power_v1_set_mode(output->power, OFF);
        }
    }
}

static bool pending(struct session *session) {
    struct output *output;
    wl_list_for_each(output, &session->outputs, link)
        if (output->sent && !output->removed && !output->failed && output->mode != OFF)
            return true;
    return false;
}

static void report_outputs(struct session *session, const char *target, bool synchronized) {
    struct output *output;
    wl_list_for_each(output, &session->outputs, link) {
        enum connector_kind kind = connector_kind(output->name);
        if (!output->power && !(matches(output, target) && !output->removed && kind != EXCLUDED))
            continue;
        const bool observed_off = synchronized && output->initial != UNKNOWN && output->mode == OFF &&
            session->manager_global && !output->failed && unique_live_output(session, output) && kind == PHYSICAL;
        const char *status = observed_off ? (output->sent ? "off" : "already_off") :
            (output->sent ? "unconfirmed" : "unavailable");
        printf("%s\t%s\n", output->name, status);
    }
}

int main(int argc, char **argv) {
    if (argc != 2 || (strcmp(argv[1], "all") != 0 && !connector_name(argv[1])))
        return 2;

    const char *target = strcmp(argv[1], "all") == 0 ? NULL : argv[1];
    struct session session = {0};
    wl_list_init(&session.outputs);
    session.display = wl_display_connect(NULL);
    if (!session.display)
        return 1;
    struct wl_registry *registry = wl_display_get_registry(session.display);
    wl_registry_add_listener(registry, &registry_listener, &session);
    int64_t deadline = milliseconds() + 1500;
    if (!sync_display(session.display, deadline) || !sync_display(session.display, deadline)) {
        wl_display_disconnect(session.display);
        return 1;
    }
    if (session.manager_global)
        select_outputs(&session, target);
    if (session.manager_global && sync_display(session.display, deadline)) {
        request_off(&session);
        bool synchronized = sync_display(session.display, deadline);
        while (synchronized && pending(&session) && milliseconds() < deadline)
            if (!read_events(session.display, deadline))
                break;
        // A final barrier processes removals and any names bound after discovery.
        if (!pending(&session))
            synchronized = sync_display(session.display, deadline);
        report_outputs(&session, target, synchronized);
    } else {
        report_outputs(&session, target, false);
    }
    wl_display_disconnect(session.display);
    struct output *output, *next;
    wl_list_for_each_safe(output, next, &session.outputs, link) {
        free(output->name);
        free(output);
    }
    return 0;
}
