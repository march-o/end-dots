#pragma once

#include "lock-wire.hpp"

#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <functional>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>
#include <utility>
#include <wayland-server-core.h>

// An anonymous seqpacket endpoint is inherited by the fixture compositor. The
// other endpoint belongs to the designated shell PID, tracked by a pidfd.
class PendingLock {
  public:
    PendingLock(wl_event_loop* loop, int socket, int ownerHandle, pid_t owner, int leaseHandle, std::function<void()> changed) :
        socket(socket), ownerHandle(ownerHandle), leaseHandle(leaseHandle), owner(owner), changed(std::move(changed)) {
        const int yes = 1;
        if (setsockopt(socket, SOL_SOCKET, SO_PASSCRED, &yes, sizeof(yes)) == 0) {
            channelSource = wl_event_loop_add_fd(loop, socket, WL_EVENT_READABLE, &handleEvent, this);
            ownerSource = wl_event_loop_add_fd(loop, ownerHandle, WL_EVENT_READABLE, &handleEvent, this);
            if (leaseHandle >= 0)
                leaseSource = wl_event_loop_add_fd(loop, leaseHandle, WL_EVENT_READABLE, &handleEvent, this);
        }
        if (!channelSource || !ownerSource || (leaseHandle >= 0 && !leaseSource))
            closeChannel();
    }

    ~PendingLock() { closeChannel(); }

    LockWire::State current() {
        // Process any publisher message or death queued before this admission,
        // even when the focus FD callback ran before the publisher FD callback.
        if (socket < 0)
            return state;
        if (!peersAlive()) {
            closeChannel();
            return state;
        }

        for (size_t count = 0; count < 32; ++count) {
            if (!receiveOne())
                return state;
        }
        closeChannel(); // A backlog may conceal a begin or channel loss.
        return state;
    }

  private:
    int socket;
    int ownerHandle;
    int leaseHandle;
    const pid_t owner;
    std::function<void()> changed;
    wl_event_source* channelSource = nullptr;
    wl_event_source* ownerSource = nullptr;
    wl_event_source* leaseSource = nullptr;
    LockWire::State state = LockWire::State::unknown;
    uint64_t lastSerial = 0;
    uint64_t activeCycle = 0;

    static int handleEvent(int, uint32_t, void* data) {
        static_cast<PendingLock*>(data)->current();
        return 0;
    }

    bool peersAlive() const {
        pollfd fds[] = {{.fd = ownerHandle, .events = POLLIN, .revents = 0},
                        {.fd = leaseHandle, .events = POLLIN, .revents = 0}};
        return poll(fds, 2, 0) == 0;
    }

    void update(LockWire::State next) {
        if (next != state) {
            state = next;
            changed();
        }
    }

    void closeChannel() {
        update(LockWire::State::unknown);
        if (channelSource)
            wl_event_source_remove(std::exchange(channelSource, nullptr));
        if (ownerSource)
            wl_event_source_remove(std::exchange(ownerSource, nullptr));
        if (leaseSource)
            wl_event_source_remove(std::exchange(leaseSource, nullptr));
        if (socket >= 0)
            close(std::exchange(socket, -1));
        if (ownerHandle >= 0)
            close(std::exchange(ownerHandle, -1));
        if (leaseHandle >= 0)
            close(std::exchange(leaseHandle, -1));
    }

    bool receiveOne() {
        LockWire::Update record{};
        alignas(cmsghdr) char ancillary[CMSG_SPACE(sizeof(ucred)) + CMSG_SPACE(sizeof(int))]{};
        iovec payload{.iov_base = &record, .iov_len = sizeof(record)};
        msghdr message{};
        message.msg_iov = &payload;
        message.msg_iovlen = 1;
        message.msg_control = ancillary;
        message.msg_controllen = sizeof(ancillary);
        const auto size = recvmsg(socket, &message, MSG_DONTWAIT | MSG_CMSG_CLOEXEC);
        if (size < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
            return false;
        if (size <= 0) {
            closeChannel();
            return false;
        }

        bool otherControl = false;
        ucred sender{};
        bool haveCredentials = false;
        for (auto* control = CMSG_FIRSTHDR(&message); control; control = CMSG_NXTHDR(&message, control)) {
            if (control->cmsg_level != SOL_SOCKET) {
                otherControl = true;
                continue;
            }
            if (control->cmsg_type == SCM_CREDENTIALS && control->cmsg_len == CMSG_LEN(sizeof(sender)) && !haveCredentials) {
                std::memcpy(&sender, CMSG_DATA(control), sizeof(sender));
                haveCredentials = true;
            } else {
                otherControl = true;
                if (control->cmsg_type == SCM_RIGHTS && control->cmsg_len >= CMSG_LEN(0))
                    for (size_t offset = 0; offset + sizeof(int) <= control->cmsg_len - CMSG_LEN(0); offset += sizeof(int)) {
                        int fd = -1;
                        std::memcpy(&fd, CMSG_DATA(control) + offset, sizeof(fd));
                        close(fd);
                    }
            }
        }
        if (!haveCredentials || sender.pid != owner || sender.uid != getuid() ||
            otherControl || (message.msg_flags & (MSG_TRUNC | MSG_CTRUNC)))
            return true;
        if (!peersAlive()) {
            closeChannel();
            return false;
        }
        if (size != sizeof(record) || record.reserved) {
            closeChannel();
            return false;
        }

        using namespace LockWire;
        const Ack ack{record.serial, record.cycle, apply(record), state};
        if (send(socket, &ack, sizeof(ack), MSG_DONTWAIT | MSG_NOSIGNAL) != sizeof(ack)) {
            closeChannel();
            return false;
        }
        return true;
    }

    LockWire::Result apply(const LockWire::Update& record) {
        using namespace LockWire;
        if (!record.serial || record.serial <= lastSerial)
            return Result::rejected;

        switch (record.operation) {
            case Operation::hello:
                if (lastSerial || record.cycle)
                    return Result::rejected;
                update(State::unlocked);
                break;
            case Operation::begin:
                if (state != State::unlocked || record.cycle <= activeCycle)
                    return Result::rejected;
                activeCycle = record.cycle;
                update(State::pending);
                break;
            case Operation::end:
                if (state != State::pending || record.cycle != activeCycle)
                    return Result::rejected;
                update(State::unlocked);
                break;
            default:
                return Result::rejected;
        }
        lastSerial = record.serial;
        return Result::accepted;
    }
};
