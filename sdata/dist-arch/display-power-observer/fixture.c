#define _POSIX_C_SOURCE 200809L
#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <wayland-server.h>

#include "output-power-server.h"

struct output {
    const char *name;
    uint32_t mode;
    struct wl_global *global;
};

struct power {
    struct wl_list link;
    struct wl_resource *resource;
    struct output *output;
    struct wl_client *client;
};

static const char *scenario;
static struct wl_display *display;
static struct wl_list subscriptions;
static struct output outputs[] = {
    { .name = "DP-1", .mode = ZWLR_OUTPUT_POWER_V1_MODE_ON },
    { .name = "DP-2", .mode = ZWLR_OUTPUT_POWER_V1_MODE_OFF },
    { .name = "HEADLESS-1", .mode = ZWLR_OUTPUT_POWER_V1_MODE_ON },
};

static void destroy(struct wl_client *client, struct wl_resource *resource) {
    wl_resource_destroy(resource);
}

static const struct wl_output_interface output_interface = { .release = destroy };

static void bind_output(struct wl_client *client, void *data, uint32_t version, uint32_t id) {
    struct output *output = data;
    struct wl_resource *resource = wl_resource_create(client, &wl_output_interface, version, id);
    wl_resource_set_implementation(resource, &output_interface, output, NULL);
    if (version >= 4)
        wl_output_send_name(resource, output->name);
    wl_output_send_done(resource);
}

static void forbid_mode_write(struct wl_client *client, struct wl_resource *resource, uint32_t mode) {
    puts("FORBIDDEN Wayland set_mode");
    wl_resource_post_error(resource, 0, "observer attempted to write");
}

static const struct zwlr_output_power_v1_interface power_interface = {
    .set_mode = forbid_mode_write, .destroy = destroy,
};

static void unbind_power(struct wl_resource *resource) {
    struct power *power = wl_resource_get_user_data(resource);
    if (!power)
        return;
    wl_list_remove(&power->link);
    free(power);
}

static void get_power(struct wl_client *client, struct wl_resource *manager, uint32_t id, struct wl_resource *proxy) {
    struct output *output = wl_resource_get_user_data(proxy);
    struct wl_resource *resource = wl_resource_create(client, &zwlr_output_power_v1_interface, 1, id);
    wl_resource_set_implementation(resource, &power_interface, NULL, unbind_power);
    bool denied = !output->global;
    if (strcmp(scenario, "exclusive") == 0) {
        struct power *other;
        wl_list_for_each(other, &subscriptions, link)
            if (other->output == output && other->client != client)
                denied = true;
    }
    if (denied) {
        printf("denied %s\n", output->name);
        zwlr_output_power_v1_send_failed(resource);
        return;
    }
    struct power *power = calloc(1, sizeof(*power));
    if (!power) {
        wl_resource_post_no_memory(resource);
        return;
    }
    *power = (struct power){ .resource = resource, .output = output, .client = client };
    wl_resource_set_user_data(resource, power);
    wl_list_insert(&subscriptions, &power->link);
    if (strcmp(scenario, "missing-alert") != 0 || output != &outputs[1])
        zwlr_output_power_v1_send_mode(resource, output->mode);
}

static const struct zwlr_output_power_manager_v1_interface manager_interface = {
    .get_output_power = get_power, .destroy = destroy,
};

static void bind_manager(struct wl_client *client, void *data, uint32_t version, uint32_t id) {
    struct wl_resource *resource = wl_resource_create(client, &zwlr_output_power_manager_v1_interface, version, id);
    wl_resource_set_implementation(resource, &manager_interface, NULL, NULL);
}

static void add_output(struct output *output, unsigned int version) {
    if (!output->global)
        output->global = wl_global_create(display, &wl_output_interface, version, output, bind_output);
}

static void remove_output(struct output *output) {
    if (!output->global)
        return;
    wl_global_remove(output->global);
    // Matches the observation boundary: clients lose the output's power object.
    struct power *power;
    wl_list_for_each(power, &subscriptions, link)
        if (power->output == output)
            zwlr_output_power_v1_send_failed(power->resource);
    wl_global_destroy(output->global);
    output->global = NULL;
}

static void dispatch_all(uint32_t mode) {
    printf("dispatcher %s\n", mode == ZWLR_OUTPUT_POWER_V1_MODE_OFF ? "off" : "on");
    for (size_t i = 0; i < sizeof(outputs) / sizeof(*outputs); ++i) {
        struct output *output = &outputs[i];
        if (!output->global || output->mode == mode)
            continue;
        output->mode = mode;
        struct power *power;
        wl_list_for_each(power, &subscriptions, link)
            if (power->output == output)
                zwlr_output_power_v1_send_mode(power->resource, output->mode);
    }
}

static int commands(int fd, uint32_t mask, void *data) {
    char buffer[32];
    ssize_t count = read(fd, buffer, sizeof(buffer));
    for (ssize_t i = 0; i < count; ++i) {
        switch (buffer[i]) {
            case 'D': dispatch_all(ZWLR_OUTPUT_POWER_V1_MODE_OFF); break;
            case 'E': dispatch_all(ZWLR_OUTPUT_POWER_V1_MODE_ON); break;
            case 'A': add_output(&outputs[2], 4); break;
            case 'R': remove_output(&outputs[1]); break;
            case 'P': {
                struct power *power;
                wl_list_for_each(power, &subscriptions, link)
                    if (power->output == &outputs[0])
                        zwlr_output_power_v1_send_failed(power->resource);
                break;
            }
        }
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc != 3)
        return 2;
    scenario = argv[1];
    setvbuf(stdout, NULL, _IOLBF, 0);
    wl_list_init(&subscriptions);
    display = wl_display_create();
    int fd = open(argv[2], O_RDWR | O_NONBLOCK);
    if (!display || fd < 0 || wl_display_add_socket(display, "power-observer-fixture") < 0)
        return 1;
    wl_event_loop_add_fd(wl_display_get_event_loop(display), fd, WL_EVENT_READABLE, commands, NULL);

    if (strcmp(scenario, "no-manager") != 0)
        wl_global_create(display, &zwlr_output_power_manager_v1_interface, 1, NULL, bind_manager);
    if (strcmp(scenario, "duplicate") == 0)
        outputs[1].name = "DP-1";
    if (strcmp(scenario, "empty") != 0) {
        add_output(&outputs[0], 4);
        add_output(&outputs[1], strcmp(scenario, "old-output") == 0 ? 3 : 4);
    }
    puts("ready");
    wl_display_run(display);
    return 0;
}
