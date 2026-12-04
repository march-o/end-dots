#define _POSIX_C_SOURCE 200809L
#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wayland-client.h>

#include "output-power-client.h"

enum { UNKNOWN = -1, OFF = ZWLR_OUTPUT_POWER_V1_MODE_OFF, ON = ZWLR_OUTPUT_POWER_V1_MODE_ON };

struct observer {
    struct wl_list outputs;
    struct zwlr_output_power_manager_v1 *manager;
    uint32_t manager_name;
    uint64_t generation;
    bool dirty;
    bool published;
};

struct output {
    struct wl_list link;
    struct observer *observer;
    struct wl_output *object;
    struct zwlr_output_power_v1 *power;
    uint32_t global;
    char *name;
    int mode;
    bool removed;
    bool failed;
};

static const char *mode_name(int mode) {
    switch (mode) {
        case OFF: return "off";
        case ON: return "on";
        default: return "unknown";
    }
}

static void json_name(const char *text) {
    if (!text) {
        fputs("null", stdout);
        return;
    }
    putchar('"');
    for (const unsigned char *p = (const unsigned char *)text; *p; ++p) {
        if (*p == '"' || *p == '\\')
            printf("\\%c", *p);
        else if (*p < 32)
            printf("\\u%04x", (unsigned int)*p);
        else
            putchar(*p);
    }
    putchar('"');
}

static void output_fields(const struct output *output) {
    printf("\"id\":%" PRIu32 ",\"name\":", output->global);
    json_name(output->name);
    printf(",\"mode\":\"%s\"", mode_name(output->mode));
}

static int snapshot(struct observer *observer, const char *status, const char *reason) {
    observer->published = true;
    printf("{\"kind\":\"snapshot\",\"generation\":%" PRIu64 ",\"status\":\"%s\",\"reason\":\"%s\",\"outputs\":[",
           observer->generation, status, reason);
    struct output *output;
    bool first = true;
    wl_list_for_each(output, &observer->outputs, link) {
        if (output->removed)
            continue;
        printf("%s{", first ? "" : ",");
        output_fields(output);
        putchar('}');
        first = false;
    }
    puts("]}");
    return strcmp(status, "complete") != 0;
}

static void invalidate(struct observer *observer, const char *reason) {
    if (!observer->published)
        return;
    observer->published = false;
    printf("{\"kind\":\"invalidated\",\"generation\":%" PRIu64 ",\"reason\":\"%s\"}\n",
           observer->generation, reason);
}

static void topology_changed(struct observer *observer) {
    invalidate(observer, "topology_changed");
    observer->dirty = true;
}

static void output_name(void *data, struct wl_output *proxy, const char *name) {
    struct output *output = data;
    if (output->name)
        topology_changed(output->observer);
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

static void power_failed(void *data, struct zwlr_output_power_v1 *power) {
    struct output *output = data;
    output->failed = true;
    output->mode = UNKNOWN;
    invalidate(output->observer, "power_object_failed");
}

static void power_mode(void *data, struct zwlr_output_power_v1 *power, uint32_t mode) {
    struct output *output = data;
    if (output->removed || output->failed)
        return;
    if (mode != OFF && mode != ON) {
        power_failed(data, power);
        return;
    }
    if (output->mode == (int)mode)
        return;
    output->mode = (int)mode;
    if (output->observer->published) {
        printf("{\"kind\":\"readback\",\"generation\":%" PRIu64 ",", output->observer->generation);
        output_fields(output);
        puts("}");
    }
}

static const struct zwlr_output_power_v1_listener power_listener = {
    .mode = power_mode, .failed = power_failed,
};

static void registry_add(void *data, struct wl_registry *registry, uint32_t global, const char *interface, uint32_t version) {
    struct observer *observer = data;
    if (strcmp(interface, zwlr_output_power_manager_v1_interface.name) == 0 && !observer->manager && version >= 1) {
        observer->manager = wl_registry_bind(registry, global, &zwlr_output_power_manager_v1_interface, 1);
        observer->manager_name = global;
        topology_changed(observer);
    }
    if (strcmp(interface, wl_output_interface.name) != 0)
        return;

    struct output *output = calloc(1, sizeof(*output));
    if (!output)
        exit(1);
    output->observer = observer;
    output->global = global;
    output->mode = UNKNOWN;
    if (version >= 4) {
        output->object = wl_registry_bind(registry, global, &wl_output_interface, 4);
        wl_output_add_listener(output->object, &output_listener, output);
    }
    wl_list_insert(observer->outputs.prev, &output->link);
    topology_changed(observer);
}

static void registry_remove(void *data, struct wl_registry *registry, uint32_t global) {
    struct observer *observer = data;
    if (global == observer->manager_name) {
        zwlr_output_power_manager_v1_destroy(observer->manager);
        observer->manager = NULL;
        observer->manager_name = 0;
        topology_changed(observer);
    }
    struct output *output;
    wl_list_for_each(output, &observer->outputs, link) {
        if (output->global == global) {
            output->removed = true;
            topology_changed(observer);
            break;
        }
    }
}

static const struct wl_registry_listener registry_listener = {
    .global = registry_add, .global_remove = registry_remove,
};

static void reset_subscriptions(struct observer *observer) {
    struct output *output, *next;
    wl_list_for_each_safe(output, next, &observer->outputs, link) {
        if (output->power)
            zwlr_output_power_v1_destroy(output->power);
        output->power = NULL;
        output->failed = false;
        output->mode = UNKNOWN;
        if (!output->removed)
            continue;
        if (output->object)
            wl_output_release(output->object);
        wl_list_remove(&output->link);
        free(output->name);
        free(output);
    }
}

static bool unique_name(struct observer *observer, const struct output *candidate) {
    if (!candidate->name || !*candidate->name)
        return false;
    struct output *other;
    wl_list_for_each(other, &observer->outputs, link)
        if (other != candidate && !other->removed && other->name && strcmp(other->name, candidate->name) == 0)
            return false;
    return true;
}

static int refresh(struct observer *observer, struct wl_display *display) {
    do {
        observer->dirty = false;
        reset_subscriptions(observer);
        // Get current wl_output names and retire old power objects before rebinding.
        if (wl_display_roundtrip(display) < 0)
            return -1;
        if (observer->dirty)
            continue;
        struct output *output;
        if (observer->manager) {
            wl_list_for_each(output, &observer->outputs, link) {
                if (!unique_name(observer, output))
                    continue;
                output->power = zwlr_output_power_manager_v1_get_output_power(observer->manager, output->object);
                zwlr_output_power_v1_add_listener(output->power, &power_listener, output);
            }
            if (wl_display_roundtrip(display) < 0)
                return -1;
        }
    } while (observer->dirty);

    observer->generation++;
    if (!observer->manager)
        return snapshot(observer, "unavailable", "power_manager_missing");
    if (wl_list_empty(&observer->outputs))
        return snapshot(observer, "incomplete", "no_outputs");

    struct output *output;
    wl_list_for_each(output, &observer->outputs, link) {
        if (output->failed)
            return snapshot(observer, "incomplete", "power_object_failed");
        if (output->mode == UNKNOWN)
            return snapshot(observer, "incomplete", "output_unknown");
    }
    return snapshot(observer, "complete", "observed");
}

int main(int argc, char **argv) {
    bool once = argc == 2 && strcmp(argv[1], "--once") == 0;
    if (argc != 1 && !once) {
        fputs("Usage: display-power-observe [--once]\n", stderr);
        return 2;
    }
    setvbuf(stdout, NULL, _IOLBF, 0);
    struct observer observer = {0};
    wl_list_init(&observer.outputs);
    struct wl_display *display = wl_display_connect(NULL);
    if (!display)
        return snapshot(&observer, "unavailable", "display_unreachable");
    struct wl_registry *registry = wl_display_get_registry(display);
    wl_registry_add_listener(registry, &registry_listener, &observer);

    int status = refresh(&observer, display);
    while (!once && status >= 0 && wl_display_dispatch(display) >= 0)
        if (observer.dirty)
            status = refresh(&observer, display);
    if (status < 0 || !once) {
        if (observer.generation == 0)
            snapshot(&observer, "unavailable", "display_disconnected");
        else
            invalidate(&observer, "display_disconnected");
        status = 1;
    }
    wl_display_disconnect(display);
    return status;
}
