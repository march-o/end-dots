#pragma once

#include <cstdint>

namespace LockWire {

enum class Operation : uint32_t { hello = 1, begin, end };
enum class State : uint32_t { unknown, unlocked, pending };
enum class Result : uint32_t { accepted = 1, rejected };

struct Update {
    uint64_t serial;
    uint64_t cycle;
    Operation operation;
    uint32_t reserved;
};

struct Ack {
    uint64_t serial;
    uint64_t cycle;
    Result result;
    State state;
};

static_assert(sizeof(Update) == 24 && sizeof(Ack) == 24);

}
