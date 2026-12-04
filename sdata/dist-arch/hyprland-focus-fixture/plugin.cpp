#include "protocol.hpp"
#include "pending-lock.hpp"

#include <hyprland/src/Compositor.hpp>
#include <hyprland/src/config/ConfigValue.hpp>
#include <hyprland/src/desktop/Workspace.hpp>
#include <hyprland/src/desktop/state/FocusState.hpp>
#include <hyprland/src/desktop/state/WindowState.hpp>
#include <hyprland/src/desktop/view/WLSurface.hpp>
#include <hyprland/src/managers/SeatManager.hpp>
#include <hyprland/src/managers/SessionLockManager.hpp>
#include <hyprland/src/managers/fullscreen/FullscreenController.hpp>
#include <hyprland/src/managers/input/InputManager.hpp>
#include <hyprland/src/output/Monitor.hpp>
#include <hyprland/src/plugins/PluginAPI.hpp>
#include <hyprland/src/pointer/PointerManager.hpp>
#include <hyprland/src/protocols/core/Seat.hpp>
#include <hyprland/src/protocols/XDGShell.hpp>

#include <cerrno>
#include <charconv>
#include <chrono>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <poll.h>
#include <signal.h>
#include <stdexcept>
#include <string_view>
#include <sys/stat.h>
#include <unistd.h>
#include <utility>
#include <vector>

namespace {
using namespace FocusFixture;
using Clock = std::chrono::steady_clock;
constexpr std::string_view PINNED = "efb50993780079460b0cbed1363e2166a2de1d9f";
constexpr auto lifetime = std::chrono::seconds(2);
constexpr uint32_t verified = exact_keyboard_focus | exact_window_focus | same_context | same_cursor | unlocked | expected_seat_changes;

struct Selection {
    std::string_view seat;
    std::string_view monitor;
    std::string_view app;
    int32_t workspace;

    bool valid() const {
        return !seat.empty() && !monitor.empty() && !app.empty() && workspace > 0;
    }
};

template <size_t Size>
std::string_view field(const char (&value)[Size]) {
    const auto* end = static_cast<const char*>(std::memchr(value, 0, Size));
    return end ? std::string_view(value, end) : std::string_view{};
}

struct Context {
    PHLMONITOR monitor;
    PHLWORKSPACE workspace;
    PHLWINDOW window;
    SP<CWLSurfaceResource> surface;
};

struct Ticket {
    uint64_t number = 0;
    uint64_t generation = 0;
    Clock::time_point expires;
    PHLMONITORREF monitor;
    PHLWORKSPACEREF workspace;
    PHLWINDOWREF window;
    WP<CWLSurfaceResource> surface;
};

bool already_focused(const Context& context) {
    return Desktop::focusState()->window() == context.window &&
           g_pSeatManager->m_state.keyboardFocus == context.surface;
}

bool send_receipt(int fd, const Receipt& receipt) {
    sigset_t pipeSignal, previous, pending;
    sigemptyset(&pipeSignal);
    sigemptyset(&pending);
    sigaddset(&pipeSignal, SIGPIPE);
    if (pthread_sigmask(SIG_BLOCK, &pipeSignal, &previous) != 0)
        return false;
    sigpending(&pending);
    const auto sent = write(fd, &receipt, sizeof(receipt));
    if (sent < 0 && errno == EPIPE && !sigismember(&pending, SIGPIPE)) {
        const timespec immediately{};
        while (sigtimedwait(&pipeSignal, nullptr, &immediately) < 0 && errno == EINTR) {}
    }
    pthread_sigmask(SIG_SETMASK, &previous, nullptr);
    return sent == sizeof(receipt);
}

Status resolve(const Selection& selector, Context& result) {
    if (selector.seat != HL_SEAT_NAME || !g_pCompositor->m_sessionActive || !g_pSeatManager->m_keyboard)
        return Status::seat_unavailable;

    const auto monitor = Desktop::focusState()->monitor();
    if (!monitor || monitor->m_name != selector.monitor || !monitor->m_enabled || !monitor->m_dpmsStatus ||
        monitor->m_activeSpecialWorkspace)
        return Status::outside_context;
    const auto workspace = monitor->m_activeWorkspace;
    if (!valid(workspace) || workspace->m_id != selector.workspace || workspace->m_monitor.lock() != monitor ||
        workspace->m_isSpecialWorkspace || !workspace->isVisible())
        return Status::outside_context;

    PHLWINDOW target;
    for (const auto& candidate : Desktop::windowState()->windows()) {
        if (!candidate->m_isMapped || candidate->m_workspace != workspace ||
            candidate->m_monitor.lock() != monitor || candidate->m_class != selector.app)
            continue;
        if (target)
            return Status::ambiguous;
        target = candidate;
    }
    if (!target)
        return Status::absent;

    static const CConfigValue<Config::INTEGER> followMouse("input:follow_mouse");
    const auto prior = Desktop::focusState()->window();
    const auto seatSurface = g_pSeatManager->m_state.keyboardFocus.lock();
    const auto targetView = target->wlSurface();
    const auto surface = targetView->resource();
    const auto xdg = target->m_xdgSurface.lock();
    // rawWindowFocus takes special branches for pinned/hidden workspaces and
    // sends explicit pointer motion if follow_mouse is zero. Refuse all of them.
    if (*followMouse == 0 || target->m_isX11 || target->m_pinned || target->m_group || target->isHidden() ||
        !target->m_target || !surface || !targetView->keyboardFocusable() ||
        !xdg || !xdg->m_toplevel || xdg->m_toplevel->anyChildModal() ||
        target->m_ruleApplicator->noFocus().valueOrDefault() ||
        Fullscreen::controller()->hasFullscreen(workspace, std::nullopt) ||
        g_pSeatManager->m_seatGrab || !g_pInputManager->m_exclusiveLSes.empty() ||
        g_pInputManager->isConstrained() || targetView->constraint() ||
        !g_pInputManager->getKeysFromAllKBs().empty() ||
        !prior || !seatSurface || prior->wlSurface()->resource() != seatSurface ||
        prior->wlSurface()->constraint())
        return Status::unsupported;

    result = {monitor, workspace, target, surface};
    return Status::ready;
}

class Fixture {
  public:
    Fixture(int requests, int receipts, int lockSocket, int ownerHandle, pid_t owner, int leaseHandle) : requests(requests), receipts(receipts) {
        const auto bump = [this] { ++generation; };
        lock = std::make_unique<PendingLock>(g_pCompositor->m_wlEventLoop, lockSocket, ownerHandle, owner, leaseHandle, bump);
        auto& events = Event::bus()->m_events;
        for (auto* signal : {&events.monitor.layoutChanged, &events.config.preReload})
            hooks.push_back(signal->listen(bump));
        for (auto* signal : {&events.monitor.newMon, &events.monitor.destroyMon, &events.monitor.added,
                            &events.monitor.removed, &events.monitor.focused})
            hooks.push_back(signal->listen(bump));
        for (auto* signal : {&events.window.open, &events.window.close, &events.window.class_, &events.window.fullscreen})
            hooks.push_back(signal->listen(bump));
        for (auto* signal : {&events.layer.opened, &events.layer.closed, &events.layer.updateRules})
            hooks.push_back(signal->listen(bump));
        hooks.push_back(events.window.moveToWorkspace.listen(bump));
        hooks.push_back(events.workspace.active.listen(bump));
        hooks.push_back(events.workspace.specialActive.listen(bump));
        hooks.push_back(events.workspace.moveToMonitor.listen(bump));
        hooks.push_back(g_pSeatManager->m_events.keyboardFocusChange.listen([this] {
            ++generation;
            ++seatChanges;
        }));
        hooks.push_back(g_pSessionLockManager->m_events.lock.listen(bump));
        hooks.push_back(g_pSessionLockManager->m_events.unlock.listen(bump));

        source = wl_event_loop_add_fd(g_pCompositor->m_wlEventLoop, requests, WL_EVENT_READABLE, &handleReadable, this);
        if (!source)
            throw std::runtime_error("could not attach focus fixture");
    }

    ~Fixture() { closeChannel(); }

  private:
    int requests;
    int receipts;
    wl_event_source* source = nullptr;
    uint64_t generation = 1;
    uint64_t seatChanges = 0;
    uint64_t nextTicket = 0;
    Ticket ticket;
    std::vector<CHyprSignalListener> hooks;
    std::vector<CHyprSignalListener> ticketHooks;
    std::unique_ptr<PendingLock> lock;

    void closeChannel() {
        if (source)
            wl_event_source_remove(std::exchange(source, nullptr));
        if (requests >= 0)
            close(std::exchange(requests, -1));
        if (receipts >= 0)
            close(std::exchange(receipts, -1));
    }

    Status lockStatus() {
        if (g_pSessionLockManager->isSessionLocked())
            return Status::locked;
        switch (lock->current()) {
            case LockWire::State::unlocked: return Status::ready;
            case LockWire::State::pending: return Status::lock_pending;
            default: return Status::lock_unknown;
        }
    }

    Receipt dispatch(const Request& request) {
        const auto lockState = lockStatus();
        Receipt response{request.id, 0, generation, Status::invalid, 0};
        const Selection selector{field(request.seat), field(request.monitor), field(request.app), request.workspace};
        // A ticket cannot be retried, including when rejected before mutation.
        const Ticket saved = std::exchange(ticket, {});
        ticketHooks.clear();
        if (!request.id || !selector.valid() ||
            (request.operation != Operation::prepare && request.operation != Operation::focus))
            return response;
        if (lockState != Status::ready) {
            response.status = lockState;
            return response;
        }
        if (request.operation == Operation::focus &&
            (!request.ticket || request.ticket != saved.number || saved.generation != generation ||
             Clock::now() >= saved.expires)) {
            response.status = Status::stale;
            return response;
        }
        Context context;
        response.status = resolve(selector, context);
        if (response.status != Status::ready)
            return response;

        if (request.operation == Operation::prepare) {
            if (request.ticket) {
                response.status = Status::invalid;
                return response;
            }
            const auto bump = [this] { ++generation; };
            ticketHooks.push_back(context.monitor->m_events.dpmsChanged.listen(bump));
            ticketHooks.push_back(context.monitor->m_events.modeChanged.listen(bump));
            ticketHooks.push_back(context.workspace->m_events.idChanged.listen(bump));
            ticketHooks.push_back(context.workspace->m_events.activeChanged.listen(bump));
            ticket = {++nextTicket, generation, Clock::now() + lifetime, context.monitor,
                      context.workspace, context.window, context.surface};
            response.ticket = ticket.number;
            return response;
        }

        if (saved.monitor != context.monitor ||
            saved.workspace != context.workspace || saved.window != context.window || saved.surface != context.surface) {
            response.status = Status::stale;
            return response;
        }

        const auto currentLock = lockStatus();
        if (currentLock != Status::ready || saved.generation != generation) {
            response.status = currentLock != Status::ready ? currentLock : Status::stale;
            response.generation = generation;
            return response;
        }
        const auto pointer = Pointer::mgr()->position();
        const auto pointerFocus = g_pSeatManager->m_state.pointerFocus;
        const auto keyboard = g_pSeatManager->m_keyboard;
        const auto initialSeatChanges = seatChanges;
        const bool noop = already_focused(context);
        if (!noop) {
            response.flags |= focus_attempted;
            // Deliberately skip fullWindowFocus (which can replace the target)
            // and the dispatcher (which can change workspace and warp).
            Desktop::focusState()->rawWindowFocus(context.window, Desktop::FOCUS_REASON_OTHER, context.surface);
        }

        if (g_pSeatManager->m_keyboard == keyboard && g_pSeatManager->m_state.keyboardFocus == context.surface)
            response.flags |= exact_keyboard_focus;
        if (Desktop::focusState()->window() == context.window && Desktop::focusState()->surface() == context.surface)
            response.flags |= exact_window_focus;
        if (Desktop::focusState()->monitor() == context.monitor && context.monitor->m_activeWorkspace == context.workspace &&
            !context.monitor->m_activeSpecialWorkspace && context.window->m_workspace == context.workspace &&
            context.window->m_monitor.lock() == context.monitor && context.monitor->m_enabled && context.monitor->m_dpmsStatus &&
            context.window->m_isMapped && context.window->m_class == selector.app)
            response.flags |= same_context;
        if (Pointer::mgr()->position() == pointer && pointerFocus == g_pSeatManager->m_state.pointerFocus)
            response.flags |= same_cursor;
        if (g_pCompositor->m_sessionActive && !g_pSessionLockManager->isSessionLocked())
            response.flags |= unlocked;
        if (seatChanges - initialSeatChanges == (noop ? 0u : 1u))
            response.flags |= expected_seat_changes;
        response.generation = generation;
        response.ticket = request.ticket;
        response.status = (response.flags & verified) == verified ?
            (noop ? Status::already_focused : Status::focused) : Status::postcondition_failed;
        return response;
    }

    static int handleReadable(int fd, uint32_t mask, void* data) {
        auto& fixture = *static_cast<Fixture*>(data);
        Request request{};
        if (!(mask & WL_EVENT_READABLE) || read(fd, &request, sizeof(request)) != sizeof(request)) {
            fixture.closeChannel();
            return 0;
        }
        // Avoid an attempt when an abandoned pipe has no receipt reader.
        pollfd sink{.fd = fixture.receipts, .events = POLLOUT, .revents = 0};
        if (poll(&sink, 1, 0) != 1 || sink.revents != POLLOUT) {
            fixture.closeChannel();
            return 0;
        }
        const Receipt response = fixture.dispatch(request);
        if (!send_receipt(fixture.receipts, response))
            fixture.closeChannel();
        return 0;
    }
};

std::unique_ptr<Fixture> fixture;

int inherited_pipe(const char* key, int access) {
    const char* text = std::getenv(key);
    if (!text)
        throw std::runtime_error("fixture requires both private inherited pipes");
    int fd = -1;
    const auto end = text + std::strlen(text);
    const auto [last, error] = std::from_chars(text, end, fd);
    struct stat identity{};
    int flags = fcntl(fd, F_GETFL);
    if (error != std::errc{} || last != end || fd < 3 || flags < 0 ||
        !(flags & O_NONBLOCK) || (flags & O_ACCMODE) != access ||
        fstat(fd, &identity) != 0 || !S_ISFIFO(identity.st_mode))
        throw std::runtime_error("invalid fixture pipe");
    if (fcntl(fd, F_SETFD, FD_CLOEXEC) != 0)
        throw std::runtime_error("could not isolate fixture pipe");
    return fd;
}

int fixture_number(const char* key) {
    const char* text = std::getenv(key);
    if (!text)
        throw std::runtime_error("missing pending-lock fixture descriptor");
    int number = -1;
    const auto end = text + std::strlen(text);
    const auto [last, error] = std::from_chars(text, end, number);
    if (error != std::errc{} || last != end || number <= 0)
        throw std::runtime_error("invalid pending-lock fixture descriptor");
    return number;
}

int fixture_descriptor(const char* key) {
    const int fd = fixture_number(key);
    if (fd < 3 || fcntl(fd, F_SETFD, FD_CLOEXEC) < 0)
        throw std::runtime_error("could not isolate pending-lock fixture descriptor");
    return fd;
}

int pidfd_process(int handle) {
    std::ifstream details("/proc/self/fdinfo/" + std::to_string(handle));
    std::string field;
    while (std::getline(details, field)) {
        if (field.starts_with("Pid:\t")) {
            const auto pid = field.substr(5);
            int reported = -1;
            const auto [end, error] = std::from_chars(pid.data(), pid.data() + pid.size(), reported);
            if (error == std::errc{} && end == pid.data() + pid.size())
                return reported;
        }
    }
    throw std::runtime_error("invalid pending-lock pidfd");
}
}

APICALL EXPORT std::string PLUGIN_API_VERSION() { return HYPRLAND_API_VERSION; }

APICALL EXPORT PLUGIN_DESCRIPTION_INFO PLUGIN_INIT(HANDLE handle) {
    if (std::string_view(GIT_COMMIT_HASH) != PINNED || HyprlandAPI::getHyprlandVersion(handle).hash != PINNED ||
        std::string_view(__hyprland_api_get_hash()) != __hyprland_api_get_client_hash())
        throw std::runtime_error("Hyprland focus fixture requires the pinned v0.56.2 ABI");
    const int socket = fixture_descriptor("HYPR_PENDING_FIXTURE_SOCKET");
    const int ownerHandle = fixture_descriptor("HYPR_PENDING_FIXTURE_PIDFD");
    const pid_t owner = fixture_number("HYPR_PENDING_FIXTURE_OWNER");
    if (pidfd_process(ownerHandle) != owner)
        throw std::runtime_error("pending-lock pidfd does not identify the designated shell");
    const int leaseHandle = std::getenv("HYPR_PENDING_FIXTURE_LEASE_PIDFD")
        ? fixture_descriptor("HYPR_PENDING_FIXTURE_LEASE_PIDFD") : -1;
    if (leaseHandle >= 0 && pidfd_process(leaseHandle) == owner)
        throw std::runtime_error("the withdrawal lease must be independent of the designated shell");
    sockaddr_storage local{}, peer{};
    socklen_t localLength = sizeof(local), peerLength = sizeof(peer);
    int type = 0;
    socklen_t typeLength = sizeof(type);
    if (getsockopt(socket, SOL_SOCKET, SO_TYPE, &type, &typeLength) != 0 || type != SOCK_SEQPACKET ||
        getsockname(socket, reinterpret_cast<sockaddr*>(&local), &localLength) != 0 || local.ss_family != AF_UNIX ||
        getpeername(socket, reinterpret_cast<sockaddr*>(&peer), &peerLength) != 0 || peer.ss_family != AF_UNIX ||
        localLength != sizeof(sa_family_t) || peerLength != sizeof(sa_family_t))
        throw std::runtime_error("pending-lock fixture requires an unnamed local socket pair");
    fixture = std::make_unique<Fixture>(inherited_pipe("HYPR_FOCUS_FIXTURE_REQUEST", O_RDONLY),
                                        inherited_pipe("HYPR_FOCUS_FIXTURE_RECEIPT", O_WRONLY),
                                        socket, ownerHandle, owner, leaseHandle);
    return {"guarded-focus-fixture", "One same-seat exact native Wayland focus in a private fixture", "Martins", "0.1"};
}

APICALL EXPORT void PLUGIN_EXIT() { fixture.reset(); }
