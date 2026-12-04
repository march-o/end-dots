#pragma once

#include <cstdint>

namespace FocusFixture {

// Local fixture ABI for inherited Linux pipes. One fixed-size record per write.
enum class Operation : uint32_t { prepare = 1, focus };
enum class Status : uint32_t {
    ready = 1, focused, already_focused, invalid, locked, seat_unavailable, outside_context,
    stale, absent, ambiguous, unsupported, postcondition_failed, lock_pending, lock_unknown,
};
enum Flag : uint32_t {
    focus_attempted = 1, exact_keyboard_focus = 2, same_context = 4,
    same_cursor = 8, unlocked = 16, exact_window_focus = 32, expected_seat_changes = 64,
};

struct Request {
    uint64_t id;
    uint64_t ticket;
    Operation operation;
    int32_t workspace;
    char seat[16];
    char monitor[64];
    char app[128];
};

struct Receipt {
    uint64_t id;
    uint64_t ticket;
    uint64_t generation;
    Status status;
    uint32_t flags;
};

static_assert(sizeof(Request) == 232 && sizeof(Receipt) == 32);

}
