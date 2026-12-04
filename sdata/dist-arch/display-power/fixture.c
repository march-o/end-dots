#define _POSIX_C_SOURCE 200809L
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wayland-server.h>

#include "output-power-server.h"

struct output {
    const char *name;
    uint32_t mode;
    struct wl_global *global;
};

static const char *scenario;
static struct wl_display *display;
static struct output outputs[] = {
    { .name = "DP-1", .mode = ZWLR_OUTPUT_POWER_V1_MODE_ON },
    { .name = "DP-2", .mode = ZWLR_OUTPUT_POWER_V1_MODE_ON },
    { .name = "HDMI-A-1", .mode = ZWLR_OUTPUT_POWER_V1_MODE_OFF },
    { .name = "HEADLESS-1", .mode = ZWLR_OUTPUT_POWER_V1_MODE_ON },
    { .name = "DVI-I-1", .mode = ZWLR_OUTPUT_POWER_V1_MODE_ON },
    { .name = "DP-3", .mode = ZWLR_OUTPUT_POWER_V1_MODE_ON },
    { .name = "DP-4", .mode = ZWLR_OUTPUT_POWER_V1_MODE_ON },
};

static void destroy(struct wl_client *client, struct wl_resource *resource) {
    wl_resource_destroy(resource);
}

static const struct wl_output_interface output_interface = { .release = destroy };

static void bind_output(struct wl_client *client, void *data, uint32_t version, uint32_t id) {
    struct output *output = data;
    struct wl_resource *resource = wl_resource_create(client, &wl_output_interface, version, id);
    wl_resource_set_implementation(resource, &output_interface, output, NULL);
    wl_output_send_name(resource, output->name);
    wl_output_send_done(resource);
}

static void set_mode(struct wl_client *client, struct wl_resource *resource, uint32_t mode) {
    struct output *output = wl_resource_get_user_data(resource);
    printf("set %s %u\n", output->name, mode);
    fflush(stdout);
    if (mode != ZWLR_OUTPUT_POWER_V1_MODE_OFF)
        abort();
    if (output == &outputs[1] && strcmp(scenario, "dropped") == 0) {
        wl_global_remove(output->global);
        zwlr_output_power_v1_send_failed(resource);
        return;
    }
    if (output == &outputs[1] && strcmp(scenario, "silent") == 0)
        return;

    output->mode = mode;
    zwlr_output_power_v1_send_mode(resource, output->mode);
    if (output == &outputs[1] && strcmp(scenario, "hotplug") == 0)
        outputs[6].global = wl_global_create(display, &wl_output_interface, 4, &outputs[6], bind_output);
    if (output == &outputs[1] && strcmp(scenario, "wake-after-request") == 0) {
        output->mode = ZWLR_OUTPUT_POWER_V1_MODE_ON;
        zwlr_output_power_v1_send_mode(resource, output->mode);
    }
}

static const struct zwlr_output_power_v1_interface power_interface = {
    .set_mode = set_mode, .destroy = destroy,
};

static void get_power(struct wl_client *client, struct wl_resource *manager, uint32_t id, struct wl_resource *proxy) {
    struct output *output = wl_resource_get_user_data(proxy);
    struct wl_resource *power = wl_resource_create(client, &zwlr_output_power_v1_interface, 1, id);
    wl_resource_set_implementation(power, &power_interface, output, NULL);
    if (output == &outputs[1] && strcmp(scenario, "failed") == 0) {
        zwlr_output_power_v1_send_failed(power);
        return;
    }
    zwlr_output_power_v1_send_mode(power, output->mode);
}

static const struct zwlr_output_power_manager_v1_interface manager_interface = {
    .get_output_power = get_power, .destroy = destroy,
};

static void bind_manager(struct wl_client *client, void *data, uint32_t version, uint32_t id) {
    struct wl_resource *resource = wl_resource_create(client, &zwlr_output_power_manager_v1_interface, version, id);
    wl_resource_set_implementation(resource, &manager_interface, NULL, NULL);
}

int main(int argc, char **argv) {
    if (argc != 2)
        return 2;
    scenario = argv[1];
    display = wl_display_create();
    if (!display || wl_display_add_socket(display, "power-fixture") < 0)
        return 1;
    if (strcmp(scenario, "no-manager") != 0)
        wl_global_create(display, &zwlr_output_power_manager_v1_interface, 1, NULL, bind_manager);
    if (strcmp(scenario, "duplicate") == 0)
        outputs[5].name = "DP-2";
    for (size_t i = 0; i + 1 < sizeof(outputs) / sizeof(*outputs); ++i)
        outputs[i].global = wl_global_create(display, &wl_output_interface, 4, &outputs[i], bind_output);

    puts("ready");
    fflush(stdout);
    wl_display_run(display);
    return 0;
}
