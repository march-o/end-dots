#define _GNU_SOURCE
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <wayland-client.h>
#include <xkbcommon/xkbcommon.h>

#include "xdg-shell-client.h"
#include "session-lock-client.h"
#include "virtual-keyboard-client.h"

static struct wl_compositor *compositor;
static struct wl_shm *shm;
static struct wl_seat *seat;
static struct xdg_wm_base *shell;
static struct ext_session_lock_manager_v1 *lock_manager;
static struct zwp_virtual_keyboard_manager_v1 *keyboard_manager;
static struct wl_output *outputs[16];
static size_t output_count;
static bool ready;

static void ping(void *data, struct xdg_wm_base *object, uint32_t serial) {
    xdg_wm_base_pong(object, serial);
}
static const struct xdg_wm_base_listener wm_listener = { .ping = ping };

static void registry_add(void *data, struct wl_registry *registry, uint32_t name, const char *type, uint32_t version) {
    if (strcmp(type, wl_compositor_interface.name) == 0)
        compositor = wl_registry_bind(registry, name, &wl_compositor_interface, 1);
    else if (strcmp(type, wl_shm_interface.name) == 0)
        shm = wl_registry_bind(registry, name, &wl_shm_interface, 1);
    else if (strcmp(type, wl_seat_interface.name) == 0 && !seat)
        seat = wl_registry_bind(registry, name, &wl_seat_interface, 1);
    else if (strcmp(type, xdg_wm_base_interface.name) == 0) {
        shell = wl_registry_bind(registry, name, &xdg_wm_base_interface, 1);
        xdg_wm_base_add_listener(shell, &wm_listener, NULL);
    } else if (strcmp(type, ext_session_lock_manager_v1_interface.name) == 0)
        lock_manager = wl_registry_bind(registry, name, &ext_session_lock_manager_v1_interface, 1);
    else if (strcmp(type, zwp_virtual_keyboard_manager_v1_interface.name) == 0)
        keyboard_manager = wl_registry_bind(registry, name, &zwp_virtual_keyboard_manager_v1_interface, 1);
    else if (strcmp(type, wl_output_interface.name) == 0 && output_count < 16)
        outputs[output_count++] = wl_registry_bind(registry, name, &wl_output_interface, 1);
}
static void registry_remove(void *data, struct wl_registry *registry, uint32_t name) {}
static const struct wl_registry_listener registry_listener = {
    .global = registry_add, .global_remove = registry_remove,
};

static void draw(struct wl_surface *surface, uint32_t width, uint32_t height) {
    if (width > 4096 || height > 4096)
        exit(1);
    int fd = memfd_create("focus-fixture-pixels", MFD_CLOEXEC);
    size_t bytes = width * height * 4;
    if (fd < 0 || ftruncate(fd, bytes) != 0)
        exit(1);
    uint32_t *pixels = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (pixels == MAP_FAILED)
        exit(1);
    for (size_t i = 0; i < bytes / 4; ++i)
        pixels[i] = 0xff293a4c;
    munmap(pixels, bytes);
    struct wl_shm_pool *pool = wl_shm_create_pool(shm, fd, bytes);
    struct wl_buffer *buffer = wl_shm_pool_create_buffer(pool, 0, width, height, width * 4, WL_SHM_FORMAT_XRGB8888);
    wl_shm_pool_destroy(pool);
    close(fd);
    wl_surface_attach(surface, buffer, 0, 0);
    wl_surface_damage(surface, 0, 0, width, height);
    wl_surface_commit(surface);
    wl_buffer_destroy(buffer);
}

static void window_configure(void *data, struct xdg_surface *object, uint32_t serial) {
    xdg_surface_ack_configure(object, serial);
    if (!ready) {
        draw(data, 160, 110);
        ready = true;
        puts("mapped");
    }
}
static const struct xdg_surface_listener window_listener = { .configure = window_configure };
static void toplevel_configure(void *data, struct xdg_toplevel *object, int32_t w, int32_t h, struct wl_array *state) {}
static void toplevel_close(void *data, struct xdg_toplevel *object) { exit(0); }
static const struct xdg_toplevel_listener toplevel_listener = {
    .configure = toplevel_configure, .close = toplevel_close,
};

static void add_window(const char *id, bool fullscreen) {
    if (!compositor || !shell || !shm)
        exit(1);
    struct wl_surface *surface = wl_compositor_create_surface(compositor);
    struct xdg_surface *xdg = xdg_wm_base_get_xdg_surface(shell, surface);
    struct xdg_toplevel *top = xdg_surface_get_toplevel(xdg);
    xdg_surface_add_listener(xdg, &window_listener, surface);
    xdg_toplevel_add_listener(top, &toplevel_listener, NULL);
    xdg_toplevel_set_app_id(top, id);
    xdg_toplevel_set_title(top, id);
    if (fullscreen)
        xdg_toplevel_set_fullscreen(top, NULL);
    wl_surface_commit(surface);
}

static void lock_surface_configure(void *data, struct ext_session_lock_surface_v1 *object,
                                   uint32_t serial, uint32_t width, uint32_t height) {
    ext_session_lock_surface_v1_ack_configure(object, serial);
    // A disconnected or not-yet-sized output cannot be used for a lock surface.
    if (!width || !height)
        exit(1);
    draw(data, width, height);
}
static const struct ext_session_lock_surface_v1_listener lock_surface_listener = {
    .configure = lock_surface_configure,
};

static void locked(void *data, struct ext_session_lock_v1 *lock) {
    ready = true;
    puts("locked");
}
static void finished(void *data, struct ext_session_lock_v1 *lock) { exit(1); }
static const struct ext_session_lock_v1_listener lock_listener = { .locked = locked, .finished = finished };

static int run_lock(struct wl_display *display, bool hold_mapping) {
    if (!lock_manager || !compositor || !shm || !output_count)
        return 1;
    struct ext_session_lock_v1 *lock = ext_session_lock_manager_v1_lock(lock_manager);
    ext_session_lock_v1_add_listener(lock, &lock_listener, NULL);
    if (hold_mapping) {
        if (wl_display_roundtrip(display) < 0)
            return 1;
        puts("lock-requested");
        if (getchar() != 'c')
            return 1;
    }
    for (size_t i = 0; i < output_count; ++i) {
        struct wl_surface *surface = wl_compositor_create_surface(compositor);
        struct ext_session_lock_surface_v1 *lock_surface =
            ext_session_lock_v1_get_lock_surface(lock, surface, outputs[i]);
        ext_session_lock_surface_v1_add_listener(lock_surface, &lock_surface_listener, surface);
    }
    while (!ready)
        if (wl_display_dispatch(display) < 0)
            return 1;
    // The test controller releases this lock. The private compositor is torn
    // down on failure, so this client has no force-unlock behavior.
    if (getchar() != 'u')
        return 1;
    ext_session_lock_v1_unlock_and_destroy(lock);
    if (wl_display_roundtrip(display) < 0)
        return 1;
    puts("unlocked");
    return 0;
}

static void provision_keyboard(struct wl_display *display) {
    if (!keyboard_manager || !seat)
        exit(1);
    struct xkb_context *context = xkb_context_new(XKB_CONTEXT_NO_FLAGS);
    struct xkb_keymap *keymap = xkb_keymap_new_from_names(context, NULL, XKB_KEYMAP_COMPILE_NO_FLAGS);
    if (!keymap)
        exit(1);
    char *text = xkb_keymap_get_as_string(keymap, XKB_KEYMAP_FORMAT_TEXT_V1);
    if (!text)
        exit(1);
    size_t length = strlen(text) + 1;
    int fd = memfd_create("focus-fixture-keymap", MFD_CLOEXEC);
    if (fd < 0 || write(fd, text, length) != (ssize_t)length)
        exit(1);
    struct zwp_virtual_keyboard_v1 *keyboard =
        zwp_virtual_keyboard_manager_v1_create_virtual_keyboard(keyboard_manager, seat);
    // A keymap grants the private seat a keyboard. This client sends no input.
    zwp_virtual_keyboard_v1_keymap(keyboard, WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1, fd, length);
    close(fd);
    free(text);
    xkb_keymap_unref(keymap);
    xkb_context_unref(context);
    if (wl_display_roundtrip(display) < 0)
        exit(1);
    puts("keyboard");
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    if (argc < 2)
        return 2;
    struct wl_display *display = wl_display_connect(NULL);
    if (!display)
        return 1;
    struct wl_registry *registry = wl_display_get_registry(display);
    wl_registry_add_listener(registry, &registry_listener, NULL);
    if (wl_display_roundtrip(display) < 0)
        return 1;

    if (strcmp(argv[1], "lock") == 0)
        return run_lock(display, argc == 3 && strcmp(argv[2], "hold") == 0);
    if (strcmp(argv[1], "keyboard") == 0)
        provision_keyboard(display);
    else if (argc >= 3 && strcmp(argv[1], "window") == 0)
        add_window(argv[2], argc == 4 && strcmp(argv[3], "fullscreen") == 0);
    else
        return 2;
    while (wl_display_dispatch(display) >= 0)
        continue;
    return 1;
}
