#!/usr/bin/env python3
"""Build and run the fixed focus fixture under private virtual KWin and Hyprland."""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
from enum import IntEnum
import json
import os
from pathlib import Path
import selectors
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time

import owner_bootstrap
import sddm_profile
import freecad_focus

SOURCE = Path(__file__).resolve().parent
VERSION = "efb50993780079460b0cbed1363e2166a2de1d9f"
REQUEST = struct.Struct("=QQIi16s64s128s")
RECEIPT = struct.Struct("=QQQII")
SEAT = b"Hyprland"
VERIFY = 0b1111110
ATTEMPT = 1
LOCK_UPDATE = struct.Struct("=QQII")


class Status(IntEnum):
    READY = 1
    FOCUSED = 2
    ALREADY_FOCUSED = 3
    INVALID = 4
    LOCKED = 5
    SEAT_UNAVAILABLE = 6
    OUTSIDE_CONTEXT = 7
    STALE = 8
    ABSENT = 9
    AMBIGUOUS = 10
    UNSUPPORTED = 11
    POSTCONDITION_FAILED = 12
    LOCK_PENDING = 13
    LOCK_UNKNOWN = 14


@dataclass(frozen=True)
class Receipt:
    id: int
    ticket: int
    generation: int
    status: Status
    flags: int
    elapsed_ms: float


def command(args, env=None, timeout=10):
    process = subprocess.run(args, env=env, text=True, capture_output=True, timeout=timeout)
    if process.returncode:
        raise RuntimeError(f"{args[0]} returned {process.returncode}\n{process.stdout}{process.stderr}")
    return process.stdout.strip()


def build(work):
    cflags = command(["pkg-config", "--cflags", "hyprland"]).split()
    command(["g++", "-std=c++23", "-O2", "-shared", "-fPIC", "-pthread", "-Wall", "-Wextra",
             "-Wno-missing-field-initializers", *cflags, SOURCE / "plugin.cpp",
             "-o", work / "guarded-focus-fixture.so"], timeout=45)
    module = work / "imports/Fixture/FocusPending"
    module.mkdir(parents=True)
    (module / "qmldir").write_text("module Fixture.FocusPending\nplugin focuspendingfixture\n")
    qt_flags = command(["pkg-config", "--cflags", "Qt6Core", "Qt6Qml"]).split()
    qt_libs = command(["pkg-config", "--libs", "Qt6Core", "Qt6Qml"]).split()
    command(["/usr/lib/qt6/moc", *qt_flags, SOURCE / "lock-publisher.cpp", "-o", module / "lock-publisher.moc"])
    command(["g++", "-std=c++23", "-O2", "-shared", "-fPIC", "-Wall", "-Wextra",
             "-I", module, *qt_flags, SOURCE / "lock-publisher.cpp", *qt_libs,
             "-o", module / "libfocuspendingfixture.so"], timeout=45)
    build_client(work)


def build_client(work):
    protocols = Path("/usr/share/wayland-protocols")
    archives = [
        ("xdg-shell", protocols / "stable/xdg-shell/xdg-shell.xml"),
        ("session-lock", protocols / "staging/ext-session-lock/ext-session-lock-v1.xml"),
        ("virtual-keyboard", SOURCE / "virtual-keyboard-unstable-v1.xml"),
    ]
    sources = []
    for name, xml in archives:
        command(["wayland-scanner", "client-header", xml, work / f"{name}-client.h"])
        source = work / f"{name}-protocol.c"
        command(["wayland-scanner", "private-code", xml, source])
        sources.append(source)
    flags = command(["pkg-config", "--cflags", "--libs", "wayland-client", "xkbcommon"]).split()
    command(["cc", "-std=c17", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter",
             "-I", work, SOURCE / "client.c", *sources, *flags, "-o", work / "focus-fixture-client"])


@contextmanager
def process(args, log, env, *, pass_fds=(), control=False):
    with log.open("w") as output, subprocess.Popen(
        args, env=env, pass_fds=pass_fds, stderr=output,
        stdout=subprocess.PIPE if control else output,
        stdin=subprocess.PIPE if control else subprocess.DEVNULL,
    ) as child:
        try:
            yield child
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=2)


class Channel:
    def __init__(self):
        self.request_read, self.request_write = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        self.receipt_read, self.receipt_write = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        self.serial = 0

    def close(self):
        for fd in (self.request_read, self.request_write, self.receipt_read, self.receipt_write):
            if fd >= 0:
                os.close(fd)

    def release_server_ends(self):
        for attr in ("request_read", "receipt_write"):
            os.close(getattr(self, attr))
            setattr(self, attr, -1)

    def request(self, operation, *, app="guard.target", monitor="WAYLAND-1", workspace=1, ticket=0, seat=SEAT):
        self.serial += 1
        frame = REQUEST.pack(self.serial, ticket, operation, workspace, seat, monitor.encode(), app.encode())
        start = time.perf_counter()
        assert os.write(self.request_write, frame) == REQUEST.size
        with selectors.DefaultSelector() as selector:
            selector.register(self.receipt_read, selectors.EVENT_READ)
            if not selector.select(timeout=1):
                raise TimeoutError("Focus fixture receipt timed out. Outcome is uncertain; no replay was attempted.")
        id_, token, generation, status, flags = RECEIPT.unpack(os.read(self.receipt_read, RECEIPT.size))
        assert id_ == self.serial
        return Receipt(id_, token, generation, Status(status), flags, (time.perf_counter() - start) * 1000)


def wait_for(predicate, description, child=None):
    end = time.monotonic() + 10
    while time.monotonic() < end and (child is None or child.poll() is None):
        result = predicate()
        if result:
            return result
        time.sleep(0.025)
    raise RuntimeError(f"Timed out waiting for {description}")


def signature(runtime):
    found = [entry.name for entry in (runtime / "hypr").glob("*") if (entry / ".socket.sock").is_socket()]
    return found[0] if len(found) == 1 else None


def state(env):
    window = json.loads(command(["hyprctl", "-j", "activewindow"], env))
    monitors = json.loads(command(["hyprctl", "-j", "monitors"], env))
    current = [entry for entry in monitors if entry["focused"]]
    return {
        "address": window.get("address"), "app": window.get("class"),
        "monitor": current[0]["name"] if len(current) == 1 else None,
        "workspace": current[0]["activeWorkspace"]["id"] if len(current) == 1 else None,
        "cursor": json.loads(command(["hyprctl", "-j", "cursorpos"], env)),
    }


def ready(client, message):
    with selectors.DefaultSelector() as selector:
        selector.register(client.stdout, selectors.EVENT_READ)
        if not selector.select(timeout=8):
            raise TimeoutError(f"Missing fixture client event {message!r}")
    actual = client.stdout.readline().decode().strip()
    assert actual == message, (actual, message)


def lock_state(env):
    return json.loads(command(["hyprctl", "-j", "locked"], env))["locked"]


def print_receipt(label, receipt):
    print(f"{label}: {receipt.status.name} g={receipt.generation} ticket={receipt.ticket} "
          f"flags=0x{receipt.flags:02x} {receipt.elapsed_ms:.2f} ms", flush=True)


def check_status(label, receipt, status, flags=0):
    print_receipt(label, receipt)
    assert (receipt.status, receipt.flags) == (status, flags), (receipt, status, flags)


def fixture_quickshell(runtime, env, owner_rollout=False, instrument=True):
    """Wire the publisher into the tracked lock implementation."""
    shell = runtime / ("quickshell/ii" if owner_rollout else "shell")
    shutil.copytree("/stock-shell", shell, ignore=shutil.ignore_patterns(".git", "__pycache__", ".qmlls.ini"))
    lock = shell / "modules/common/panels/lock/LockScreen.qml"
    source = lock.read_text()
    member = "property bool screenOffRequested: false"
    startup = "Component.onCompleted: {"
    begin = "function requestLock(): bool {"
    end = "GlobalStates.screenLocked = false"
    assert all(source.count(marker) == 1 for marker in (member, startup, begin, end))
    source = "import Fixture.FocusPending 1.0\n" + source.replace(
        member, member + "\n    LockPublisher { id: pendingPublisher }"
    ).replace(startup, startup + "\n        if (!GlobalStates.screenLocked) pendingPublisher.initialize();"
    ).replace(begin, begin + """
        if (Config.options.lock.security.passwordless && !GlobalStates.screenLocked)
            pendingPublisher.begin();
""").replace(end, end + """
        const cycle = pendingPublisher.activeCycle();
        Qt.callLater(() => {
            if (!GlobalStates.screenLocked) pendingPublisher.end(cycle);
        });
""")
    if instrument:
        overlay = "visible: GlobalStates.screenLocked && Config.options.lock.security.passwordless"
        handler = 'target: "lock"'
        assert all(source.count(marker) == 1 for marker in (overlay, handler))
        source = source.replace(overlay, overlay + " && !root.fixtureHoldOverlay").replace(
            handler, handler + """
        function fixtureAllowOverlay(): void { root.fixtureHoldOverlay = false; }
        function fixtureReplayPreviousEnd(): bool { return pendingPublisher.replayPreviousEndForFixture(); }
        function fixtureEndOldCycle(): bool { return pendingPublisher.endOldCycleForFixture(); }
        function fixtureBeginWasAcknowledged(): bool { return root.fixtureBeginAcknowledged; }
        function fixtureBeginMilliseconds(): real { return pendingPublisher.beginRoundTripMsForFixture(); }
""",
        ).replace(member, member + "\n    property bool fixtureHoldOverlay: true"
                  "\n    property bool fixtureBeginAcknowledged: false"
        ).replace("            pendingPublisher.begin();",
                  "            root.fixtureBeginAcknowledged = pendingPublisher.begin();")
    lock.write_text(source)
    config = runtime / "illogical-impulse/config.json"
    config.parent.mkdir()
    config.write_text(json.dumps({
        "panelFamily": "ii",
        "lock": {"useHyprlock": False, "launchOnStartup": False,
                 "security": {"passwordless": True, "unlockKeyring": False}},
    }))
    config_state = runtime / "state/quickshell/user/first_run.txt"
    config_state.parent.mkdir(parents=True)
    config_state.write_text("Focus fixture: already initialized")
    nested_env = env | {"XDG_STATE_HOME": str(runtime / "state"), "QT_QPA_PLATFORM": "wayland",
                        "QML_IMPORT_PATH": "/work/imports", "QS_NO_RELOAD_POPUP": "1"}
    return shell, nested_env


def stock_idle():
    idle_command = shlex.split(next(line.partition("=")[2] for line in Path("/stock-idle.conf").read_text().splitlines()
                                    if line.startswith("$lock_cmd =")))
    assert idle_command == ["hyprctl", "dispatch", 'hl.dsp.global("quickshell:lock")']
    return idle_command


def layer_present(env):
    layers = json.loads(command(["hyprctl", "-j", "layers"], env))
    return any(layer["namespace"] == "quickshell:passwordlessLock"
               for monitor in layers.values() for level in monitor["levels"].values() for layer in level)


def test_pending_handshake(work, channel, env, shell, shell_env, owner, attacker):
    ipc = ["qs", "-p", shell, "ipc", "call", "lock"]
    client = work / "focus-fixture-client"
    idle_command = stock_idle()

    def selection(app, child):
        baseline = wait_for(lambda: (entry if (entry := state(env))["app"] == app else None),
                            "private focus baseline for the pending lock test", child)
        return baseline, {"app": baseline["app"], "monitor": baseline["monitor"], "workspace": baseline["workspace"]}

    with ExitStack() as targets:
        target = targets.enter_context(process([client, "window", "guard.overlay.probe"],
                                               work / "overlay-probe.log", env, control=True))
        ready(target, "mapped")
        baseline, selector = selection("guard.overlay.probe", target)

        def focus(op, ticket=0):
            return channel.request(op, ticket=ticket, **selector)

        queued = focus(1)
        check_status("prepare before stock idle lock", queued, Status.READY)
        started = time.perf_counter()
        assert command(idle_command, env) == "ok"
        wait_for(lambda: command([*ipc, "isActive"], shell_env) == "true", "stock idle shell lock", owner)
        assert not layer_present(env) and not lock_state(env)
        check_status("authenticated pending before overlay rejects a prepared focus",
                     focus(2, queued.ticket), Status.LOCK_PENDING)
        assert state(env) == baseline
        print(f"Nested idle command through pending rejection: {1000 * (time.perf_counter() - started):.2f} ms",
              flush=True)
        assert command([*ipc, "fixtureBeginWasAcknowledged"], shell_env) == "true"
        begin_ms = float(command([*ipc, "fixtureBeginMilliseconds"], shell_env))
        print(f"Nested pre-lock publisher acknowledgement: {begin_ms:.2f} ms", flush=True)
        command([*ipc, "fixtureAllowOverlay"], shell_env)
        wait_for(lambda: layer_present(env), "stock passwordless layer registration", owner)
        check_status("stock overlay remains protected", focus(1), Status.LOCK_PENDING)

        command([*ipc, "deactivate"], shell_env)
        wait_for(lambda: not layer_present(env), "normal stock unlock removes the overlay", owner)
        assert not lock_state(env) and command([*ipc, "isActive"], shell_env) == "false"
        after = targets.enter_context(process([client, "window", "guard.overlay.after"],
                                              work / "overlay-after.log", env, control=True))
        ready(after, "mapped")
        baseline, selector = selection("guard.overlay.after", after)
        eligible = wait_for(lambda: (receipt if (receipt := focus(1)).status == Status.READY else None),
                            "authenticated normal unlock clears the pending lock", owner)
        check_status("ordinary unlock restores admission", eligible, Status.READY)

        assert command(idle_command, env) == "ok"
        wait_for(lambda: layer_present(env), "second stock passwordless overlay", owner)
        check_status("second overlay remains pending", focus(1), Status.LOCK_PENDING)
        # The fixture parent deliberately holds a copy of the publisher end.
        # It has the same UID and wire format but is a different kernel PID.
        attacker.sendall(LOCK_UPDATE.pack(5, 2, 3, 0))
        check_status("same-UID forged End cannot clear pending", focus(1), Status.LOCK_PENDING)
        assert command([*ipc, "fixtureReplayPreviousEnd"], shell_env) == "true"
        check_status("authenticated replay cannot clear pending", focus(1), Status.LOCK_PENDING)
        assert command([*ipc, "fixtureEndOldCycle"], shell_env) == "true"
        check_status("authenticated fresh serial for old cycle cannot clear pending", focus(1), Status.LOCK_PENDING)
        command([*ipc, "deactivate"], shell_env)
        wait_for(lambda: not layer_present(env), "second normal stock unlock", owner)
        assert not lock_state(env) and command([*ipc, "isActive"], shell_env) == "false"
        # This acknowledgement must succeed even after the rejected packets.
        third = targets.enter_context(process([client, "window", "guard.overlay.third"],
                                              work / "overlay-third.log", env, control=True))
        ready(third, "mapped")
        _, selector = selection("guard.overlay.third", third)
        eligible = wait_for(lambda: (receipt if (receipt := focus(1)).status == Status.READY else None),
                            "fresh genuine unlock after rejected packets", owner)
        check_status("matching fresh unlock still works after rejected packets", eligible, Status.READY)

        assert command(idle_command, env) == "ok"
        wait_for(lambda: layer_present(env), "stock passwordless overlay before shell exit", owner)
        check_status("publisher crash setup is pending", focus(1), Status.LOCK_PENDING)
        owner.kill()
        owner.wait(timeout=3)
        wait_for(lambda: not layer_present(env), "stock passwordless overlay vanishes on shell exit")
        assert not lock_state(env)
        check_status("publisher crash disables only guarded focus despite a duplicated socket",
                     focus(1), Status.LOCK_UNKNOWN)
        print("Passwordless UI, ordinary idle/unlock, and unlocked compositor on shell exit preserved.", flush=True)

        with process([client, "lock", "hold"], work / "native-precedence.log", env, control=True) as locker:
            ready(locker, "lock-requested")
            assert lock_state(env)
            check_status("native pending stays authoritative after publisher loss", focus(1), Status.LOCKED)
            locker.stdin.write(b"c")
            locker.stdin.flush()
            ready(locker, "locked")
            check_status("native lock cannot be bypassed by publisher loss", focus(1), Status.LOCKED)
            locker.stdin.write(b"u")
            locker.stdin.flush()
            ready(locker, "unlocked")
            assert not lock_state(env)
            check_status("native unlock cannot re-arm an absent publisher", focus(1), Status.LOCK_UNKNOWN)


def check_passwordless_lock(env, ipc, shell_env, owner, while_locked):
    assert command(stock_idle(), env) == "ok"
    wait_for(lambda: layer_present(env) and command([*ipc, "isActive"], shell_env) == "true",
             "stock passwordless lock", owner)
    assert not lock_state(env)
    while_locked()
    command([*ipc, "deactivate"], shell_env)
    wait_for(lambda: not layer_present(env), "stock unlock", owner)
    assert command([*ipc, "isActive"], shell_env) == "false" and not lock_state(env)


def test_sddm_lease(channel, env, shell, shell_env, owner, publisher_socket, lease, record, abrupt):
    ipc = ["qs", "-p", shell, "ipc", "call", "lock"]
    stripped = {"PATH": "/usr/bin"}
    identity = json.loads(record.read_text())
    stale = record.with_name("stale-withdraw.json")
    sddm_profile.write_private(stale, identity | {"start_ticks": identity["start_ticks"] + 1})
    withdraw = ["/usr/bin/python3", "/source/sddm_profile.py", "--withdraw"]
    refused = subprocess.run([*withdraw, stale], env=stripped, capture_output=True, timeout=4)
    assert refused.returncode != 0 and lease.poll() is None
    print("Independent withdrawal rejected a stale identity.", flush=True)

    check_passwordless_lock(env, ipc, shell_env, owner, lambda: check_status(
        "integrated stock idle hook guards focus while locked", channel.request(1), Status.LOCK_PENDING))
    wait_for(lambda: channel.request(1).status == Status.ABSENT, "focus admission after ordinary unlock", owner)
    with process(["/work/focus-fixture-client", "window", "guard.target"],
                 Path("/work/lease-probe.log"), env, control=True) as target:
        ready(target, "mapped")
        wait_for(lambda: state(env)["app"] == "guard.target", "lease test target", target)
        with process(["/work/focus-fixture-client", "window", "guard.before"],
                     Path("/work/lease-prior.log"), env, control=True) as prior:
            ready(prior, "mapped")
            before = wait_for(lambda: (view if (view := state(env))["app"] == "guard.before" else None),
                              "lease test focus baseline", prior)
            selected = channel.request(1)
            check_status("prepare before withdrawal", selected, Status.READY)
            if abrupt:
                # SIGKILL bypasses the lease's graceful socket shutdown. The
                # controller and shell both keep their copies of the publisher endpoint.
                lease.kill()
                assert lease.wait(timeout=3) == -signal.SIGKILL
                assert owner.poll() is None and publisher_socket.fileno() >= 0
                print("Killed only the isolated withdrawal process; publisher and controller endpoint remained open.",
                      flush=True)
            else:
                print(command([*withdraw, record], stripped), flush=True)
                assert lease.wait(timeout=3) == 0
            check_status("outstanding activation denied on withdrawal", channel.request(2, ticket=selected.ticket),
                         Status.LOCK_UNKNOWN)
            assert state(env) == before
    check_passwordless_lock(env, ipc, shell_env, owner, lambda: check_status(
        "stock lock stays usable after withdrawal", channel.request(1), Status.LOCK_UNKNOWN))
    check_status("ordinary unlock cannot re-arm a withdrawn profile", channel.request(1), Status.LOCK_UNKNOWN)
    assert owner.poll() is None


def test_channel_loss(channel, env, shell, shell_env, owner, publisher_socket, independent=False):
    ipc = ["qs", "-p", shell, "ipc", "call", "lock"]
    if independent:
        fd = publisher_socket.fileno()
        subprocess.run(["/source/owner_bootstrap.py", "--withdraw", str(fd)],
                       input=b"withdraw\n", pass_fds=(fd,), check=True, timeout=4)
    else:
        publisher_socket.shutdown(socket.SHUT_RDWR)
    check_status("channel loss while shell is alive denies guarded focus", channel.request(1), Status.LOCK_UNKNOWN)
    command([*ipc, "fixtureAllowOverlay"], shell_env)
    assert command(stock_idle(), env) == "ok"
    wait_for(lambda: layer_present(env) and command([*ipc, "isActive"], shell_env) == "true",
             "stock passwordless lock after channel failure", owner)
    assert command([*ipc, "fixtureBeginWasAcknowledged"], shell_env) == "false" and not lock_state(env)
    check_status("lock UI survives with no handshake acknowledgement", channel.request(1), Status.LOCK_UNKNOWN)
    command([*ipc, "deactivate"], shell_env)
    wait_for(lambda: not layer_present(env), "stock unlock after channel failure", owner)
    assert command([*ipc, "isActive"], shell_env) == "false" and not lock_state(env)
    check_status("ordinary unlock over a broken channel cannot re-arm focus", channel.request(1), Status.LOCK_UNKNOWN)


def fixture_plugins(env):
    return {entry["name"] for entry in json.loads(command(["hyprctl", "-j", "plugin", "list"], env))}


def remove_fixture_plugin(channel, env, compositor, config):
    load = 'hl.plugin.load("/work/guarded-focus-fixture.so")\n'
    original = config.read_text()
    assert original.count(load) == 1
    config.write_text(original.replace(load, ""))
    assert command(["hyprctl", "reload"], env) == "ok"
    wait_for(lambda: "guarded-focus-fixture" not in fixture_plugins(env), "private compositor plugin removal", compositor)
    assert os.read(channel.receipt_read, 1) == b""
    assert compositor.poll() is None


def test_rollback(work, channel, env, shell, shell_env, owner, compositor, config):
    """Rehearse removal in the unlocked private session with both processes retained."""
    ipc = ["qs", "-p", shell, "ipc", "call"]
    lock_source = Path("/stock-shell/modules/common/panels/lock/LockScreen.qml")
    lock_target = shell / "modules/common/panels/lock/LockScreen.qml"

    def health():
        return json.loads(command([*ipc, "shellControl", "health"], shell_env))

    def outputs():
        return {entry["name"]: entry["dpmsStatus"]
                for entry in json.loads(command(["hyprctl", "-j", "monitors"], env))}

    with process([work / "focus-fixture-client", "window", "guard.rollback.probe"],
                 work / "rollback-probe.log", env, control=True) as target:
        ready(target, "mapped")
        before = wait_for(lambda: (entry if (entry := state(env))["app"] == "guard.rollback.probe" else None),
                          "private rollback focus baseline", target)
        screens = outputs()
        start = health()
        assert start["pid"] == owner.pid and not start["locked"] and not lock_state(env)
        assert screens and all(screens.values()) and "guarded-focus-fixture" in fixture_plugins(env)

        command([*ipc, "shellControl", "setWatching", "false"], shell_env)
        try:
            shutil.copyfile(lock_source, lock_target)
        finally:
            command([*ipc, "shellControl", "setWatching", str(start["watching"]).lower()], shell_env)
        command([*ipc, "shellControl", "reload"], shell_env)
        restored = wait_for(lambda: (result if (result := health())["generation"] > start["generation"] else None),
                            "new same-process stock shell generation", owner)
        assert restored["pid"] == owner.pid and not restored["locked"]
        assert lock_target.read_bytes() == lock_source.read_bytes()
        assert state(env) == before and outputs() == screens

        remove_fixture_plugin(channel, env, compositor, config)
        assert owner.poll() is None
        assert state(env) == before and outputs() == screens and not lock_state(env)
        print("Nested rollback restored stock QML in the same shell PID, unloaded the compositor plugin, "
              "and closed the focus receipt pipe. Focus, cursor, workspace, and output power matched.", flush=True)

        assert command(stock_idle(), env) == "ok"
        wait_for(lambda: layer_present(env) and command([*ipc, "lock", "isActive"], shell_env) == "true",
                 "stock lock after rollback", owner)
        command([*ipc, "lock", "deactivate"], shell_env)
        wait_for(lambda: not layer_present(env), "stock unlock after rollback", owner)
        assert command([*ipc, "lock", "isActive"], shell_env) == "false" and not lock_state(env)
        assert compositor.poll() is None and health()["pid"] == owner.pid
        print("Stock idle lock and ordinary unlock passed again after nested rollback.", flush=True)


def test(work, stack, channel, env):
    client_path = work / "focus-fixture-client"

    def client(log, *args):
        return stack.enter_context(process([client_path, *args], work / (log + ".log"), env, control=True))

    def launch(id_, *args, log=None):
        window = client(log or id_, "window", id_, *args)
        ready(window, "mapped")
        return window

    keyboard = client("keyboard", "keyboard")
    ready(keyboard, "keyboard")
    launch("guard.target")
    other = launch("guard.other")
    before = wait_for(lambda: current if (current := state(env))["app"] == "guard.other" else None,
                      "private baseline focus", other)
    monitor, workspace = before["monitor"], before["workspace"]

    def req(op, **values):
        return channel.request(op, **({"monitor": monitor, "workspace": workspace} | values))

    def check_unchanged(expected):
        assert state(env) == expected

    check_status("unknown record operation", req(99), Status.INVALID)
    check_status("foreign seat", req(1, seat=b"foreign"), Status.SEAT_UNAVAILABLE)
    check_status("different monitor", req(1, monitor="other-output"), Status.OUTSIDE_CONTEXT)
    check_status("different workspace", req(1, workspace=workspace + 1), Status.OUTSIDE_CONTEXT)
    check_status("case-sensitive app identity", req(1, app="Guard.Target"), Status.ABSENT)
    check_unchanged(before)

    queued = req(1)
    check_status("initial exact selection", queued, Status.READY)
    with process([client_path, "lock"], work / "lock-race.log", env, control=True) as locker:
        ready(locker, "locked")
        assert lock_state(env)
        locked_before = state(env)
        check_status("lock wins after preparation", req(2, ticket=queued.ticket), Status.LOCKED)
        check_unchanged(locked_before)
        locker.stdin.write(b"u")
        locker.stdin.flush()
        ready(locker, "unlocked")
        assert not lock_state(env)
    restored = launch("guard.restored")
    wait_for(lambda: state(env)["app"] == "guard.restored", "private focus baseline after unlock", restored)
    queued = req(1)
    check_status("prepare before lock and unlock", queued, Status.READY)
    with process([client_path, "lock"], work / "lock-aba.log", env, control=True) as locker:
        ready(locker, "locked")
        locker.stdin.write(b"u")
        locker.stdin.flush()
        ready(locker, "unlocked")
    assert not lock_state(env)
    stable = state(env)
    check_status("unlock cannot reuse pre-lock ticket", req(2, ticket=queued.ticket), Status.STALE)
    check_unchanged(stable)

    duplicate = launch("guard.target", log="duplicate")
    wait_for(lambda: len([c for c in json.loads(command(["hyprctl", "-j", "clients"], env))
                         if c["class"] == "guard.target"]) == 2, "second matching app window", duplicate)
    ambiguous_before = state(env)
    check_status("ambiguous app selector", req(1), Status.AMBIGUOUS)
    check_unchanged(ambiguous_before)
    duplicate.terminate()
    duplicate.wait(timeout=3)
    wait_for(lambda: len([c for c in json.loads(command(["hyprctl", "-j", "clients"], env))
                         if c["class"] == "guard.target"]) == 1, "duplicate window removal")

    queued = req(1)
    check_status("prepare before virtual hotplug", queued, Status.READY)
    assert command(["hyprctl", "output", "create", "headless", "GUARD-EXTRA"], env) == "ok"
    wait_for(lambda: "GUARD-EXTRA" in {m["name"] for m in json.loads(command(["hyprctl", "-j", "monitors"], env))},
             "new private output")
    assert command(["hyprctl", "output", "remove", "GUARD-EXTRA"], env) == "ok"
    wait_for(lambda: "GUARD-EXTRA" not in {m["name"] for m in json.loads(command(["hyprctl", "-j", "monitors"], env))},
             "private output removal")
    current = state(env)
    check_status("hotplug fences old topology", req(2, ticket=queued.ticket), Status.STALE)
    check_unchanged(current)

    assert command(["hyprctl", "output", "create", "headless", "GUARD-EXTRA"], env) == "ok"
    outputs = wait_for(lambda: (result if len(result := json.loads(command(["hyprctl", "-j", "monitors"], env))) > 1
                               else None), "existing off-monitor context")
    current = state(env)
    off_monitor = next(output for output in outputs if output["name"] != current["monitor"])
    check_status("real off-monitor workspace rejected",
                 req(1, monitor=off_monitor["name"], workspace=off_monitor["activeWorkspace"]["id"]),
                 Status.OUTSIDE_CONTEXT)
    check_unchanged(current)
    assert command(["hyprctl", "output", "remove", "GUARD-EXTRA"], env) == "ok"
    wait_for(lambda: "GUARD-EXTRA" not in {m["name"] for m in json.loads(command(["hyprctl", "-j", "monitors"], env))},
             "off-monitor fixture removal")

    full = launch("guard.fullscreen", "fullscreen")
    wait_for(lambda: any(c["class"] == "guard.fullscreen" and c["fullscreen"] != 0
                         for c in json.loads(command(["hyprctl", "-j", "clients"], env))),
             "fullscreen fixture window", full)
    covered = state(env)
    check_status("fullscreen substitution excluded", req(1), Status.UNSUPPORTED)
    check_unchanged(covered)
    full.terminate()
    full.wait(timeout=3)
    wait_for(lambda: all(c["class"] != "guard.fullscreen"
                         for c in json.loads(command(["hyprctl", "-j", "clients"], env))), "fullscreen removal")

    prior = launch("guard.before", log="final-before")
    current = wait_for(lambda: (view if (view := state(env))["app"] == "guard.before" else None),
                       "final pre-focus window", prior)
    selected = req(1)
    check_status("fresh exact selection", selected, Status.READY)
    activated = req(2, ticket=selected.ticket)
    check_status("one exact focus and postconditions", activated, Status.FOCUSED, VERIFY | ATTEMPT)
    focused = state(env)
    assert focused["app"] == "guard.target" and focused["address"] != current["address"]
    assert {k: focused[k] for k in ("monitor", "workspace", "cursor")} == {k: current[k] for k in ("monitor", "workspace", "cursor")}
    check_status("single-use receipt ticket", req(2, ticket=selected.ticket), Status.STALE)
    # A QML layer can publish a final rule update after the real focus.
    # Let the fixture settle before preparing a new no-op transaction.
    time.sleep(0.25)
    selected = req(1)
    check_status("prepare already-active window", selected, Status.READY)
    check_status("already focused is a no-op", req(2, ticket=selected.ticket), Status.ALREADY_FOCUSED, VERIFY)
    check_unchanged(focused)
    selected = req(1, app="guard.before")
    check_status("prepare before malformed activation", selected, Status.READY)
    check_status("malformed activation is refused", req(2, ticket=selected.ticket, app=""), Status.INVALID)
    check_status("malformed activation consumes ticket", req(2, ticket=selected.ticket, app="guard.before"), Status.STALE)
    check_unchanged(focused)
    selected = req(1, app="guard.before")
    check_status("prepare an expiring selection", selected, Status.READY)
    time.sleep(2.05)
    check_status("expired ticket cannot focus", req(2, ticket=selected.ticket, app="guard.before"), Status.STALE)
    check_unchanged(focused)
    print("All nested focus checks passed.", flush=True)


def run_publisher(bootstrap, shell):
    with os.fdopen(bootstrap, "rb") as control:
        instance = control.read(128).decode()
    if not instance.startswith(VERSION + "_") or not Path("/work").is_mount() or Path("/run/user").exists():
        raise RuntimeError("publisher launch must name the pinned nested compositor")
    env = os.environ | {"WAYLAND_DISPLAY": "wayland-2", "HYPRLAND_INSTANCE_SIGNATURE": instance}
    named = env.pop("QUICKSHELL_FIXTURE_OWNER_LAUNCH", "") == "1"
    args = ["-c", "ii", "--no-duplicate"] if named else ["-p", shell]
    os.execve("/usr/bin/qs", ["qs", "--no-color", *args], env)


def test_stock_fallback(channel, env, shell, shell_env, owner):
    ipc = ["qs", "-p", shell, "ipc", "call", "lock"]
    assert json.loads(command(["hyprctl", "-j", "plugin", "list"], env)) == []
    assert os.read(channel.receipt_read, 1) == b""
    assert command(stock_idle(), env) == "ok"
    wait_for(lambda: layer_present(env) and command([*ipc, "isActive"], shell_env) == "true",
             "stock idle lock after unavailable bootstrap", owner)
    command([*ipc, "deactivate"], shell_env)
    wait_for(lambda: not layer_present(env), "stock unlock after unavailable bootstrap", owner)
    assert command([*ipc, "isActive"], shell_env) == "false" and not lock_state(env)
    print("Unavailable owner bootstrap started the stock profile; no focus endpoint; idle lock and unlock passed.", flush=True)


def owner_shells(env):
    instances = command(["qs", "list", "-c", "ii", "--json"], env)
    if instances.startswith("No running instances"):
        return []
    return [int(entry["pid"]) for entry in json.loads(instances)]


def inside(channel_loss=False, owner_rollout=False, stock_fallback=False, sddm_login=False, lease_death=False,
           stock_focus=False):
    work = Path("/work")
    assert work.is_mount() and not Path("/run/user").exists()
    if stock_focus:
        build_client(work)
    else:
        build(work)
    # The pinned compositor's IPC path also carries its long instance signature.
    with tempfile.TemporaryDirectory(prefix="gf-") as base, ExitStack() as stack:
        runtime = Path(base)
        env = os.environ | {"XDG_RUNTIME_DIR": base, "HOME": base, "XDG_CONFIG_HOME": base}
        kwin = stack.enter_context(process(
            ["kwin_wayland", "--virtual", "--width", "1024", "--height", "768", "--socket", "wayland-1"],
            work / "kwin.log", env,
        ))
        wait_for(lambda: (runtime / "wayland-1").is_socket(), "virtual KWin socket", kwin)
        if stock_focus:
            config = runtime / "hyprland.lua"
            config.write_text('hl.config({ misc = { disable_hyprland_logo = true, '
                              'disable_splash_rendering = true }, xwayland = { enabled = false } })\n')
            compositor = stack.enter_context(process(
                ["Hyprland", "--config", config], work / "hyprland.log", env | {"WAYLAND_DISPLAY": "wayland-1"}))
            wait_for(lambda: (runtime / "wayland-2").is_socket(), "nested Hyprland socket", compositor)
            instance = wait_for(lambda: signature(runtime), "nested Hyprland CLI socket", compositor)
            env |= {"WAYLAND_DISPLAY": "wayland-2", "HYPRLAND_INSTANCE_SIGNATURE": instance}
            assert json.loads(command(["hyprctl", "-j", "version"], env))["commit"] == VERSION
            freecad_focus.exercise(work, runtime / "hypr" / instance, env, stack, command, process, ready, wait_for)
            return
        channel = Channel()
        stack.callback(channel.close)
        server_socket, publisher_socket = socket.socketpair(
            socket.AF_UNIX, socket.SOCK_SEQPACKET | socket.SOCK_NONBLOCK | socket.SOCK_CLOEXEC)
        stack.enter_context(server_socket)
        stack.enter_context(publisher_socket)
        start_read_fd, start_write_fd = os.pipe2(os.O_CLOEXEC)
        start_read = stack.enter_context(os.fdopen(start_read_fd, "rb"))
        start_write = stack.enter_context(os.fdopen(start_write_fd, "wb"))
        integrated = sddm_login and (channel_loss or lease_death)
        shell, shell_env = fixture_quickshell(runtime, env, owner_rollout, instrument=not integrated)
        if stock_fallback:
            relative_lock = "modules/common/panels/lock/LockScreen.qml"
            shutil.copyfile(Path("/stock-shell") / relative_lock, shell / relative_lock)
        publisher_env = shell_env.copy()
        if owner_rollout:
            publisher_env |= {"QUICKSHELL_FIXTURE_OWNER_LAUNCH": "1"}
        if not stock_fallback:
            publisher_env |= {"QUICKSHELL_PENDING_FIXTURE_SOCKET": str(publisher_socket.fileno())}
        owner = stack.enter_context(process(
            ["python3", "/source/run.py", "--publisher", str(start_read_fd), shell],
            work / "quickshell-lock.log",
            publisher_env,
            pass_fds=(start_read_fd,) if stock_fallback else (start_read_fd, publisher_socket.fileno()),
        ))
        start_read.close()
        config = runtime / "hyprland.lua"
        base_config = """hl.config({
  misc = { disable_hyprland_logo = true, disable_splash_rendering = true },
  input = { follow_mouse = 1 },
  xwayland = { enabled = false }
})
hl.monitor({ output = "", mode = "preferred", position = "auto", scale = 1 })
"""
        config.write_text(base_config + 'hl.plugin.load("/work/guarded-focus-fixture.so")\n')
        owner_handle = os.pidfd_open(owner.pid)
        try:
            descriptors = (channel.request_read, channel.receipt_write, server_socket.fileno(), owner_handle)
            launch_env = env | {"WAYLAND_DISPLAY": "wayland-1", "HYPR_PENDING_FIXTURE_OWNER": str(owner.pid)}
            if owner_rollout:
                stock = runtime / "stock-hyprland.lua"
                stock.write_text(base_config)
                launcher = ["/usr/bin/start-hyprland", "--path", "/source/owner_bootstrap.py", "--", "--config", stock]
                if sddm_login:
                    profile = runtime / "focus-owner"
                    profile.mkdir(mode=0o700)
                    (profile / "bin").mkdir(mode=0o700)
                    (profile / "bin/Hyprland").symlink_to("/source/owner_bootstrap.py")
                    (runtime / "hypr").mkdir()
                    (runtime / "hypr/hyprland.lua").write_text(base_config)
                    (runtime / ".zprofile").write_bytes(Path("/source/sddm-profile.zsh").read_bytes())
                    (runtime / ".zprofile").chmod(0o600)
                    launch_env |= {"SHELL": "/usr/bin/zsh", "ZDOTDIR": str(runtime),
                                   "XDG_SESSION_TYPE": "wayland", "XDG_SESSION_ID": "isolated-focus-fixture"}
                    if not stock_fallback:
                        sddm_profile.write_private(profile / "arm", {
                            "intent": sddm_profile.INTENT, "uid": os.getuid(),
                            "expires_ns": time.monotonic_ns() + 60_000_000_000,
                        })
                        assert command(["/usr/bin/zsh", "-l", "-c", "command -v Hyprland"], launch_env) == "/usr/bin/Hyprland"
                        login_path = command(["/usr/bin/zsh", "-l", "-c", "printenv PATH"], launch_env).encode()
                        assert (profile / "arm").is_file()
                        lease_record = profile / "withdraw.json"
                        fd = publisher_socket.fileno()
                        lease = stack.enter_context(process(
                            ["/usr/bin/python3", "/source/sddm_profile.py", "--lease", str(fd), lease_record],
                            work / "withdrawal-process.log", {"PATH": "/usr/bin"}, pass_fds=(fd,),
                        ))
                        wait_for(lambda: lease_record.is_file() and lease_record.stat().st_size,
                                 "independent owner withdrawal record", lease)
                        lease_fd = stack.enter_context(os.fdopen(os.pidfd_open(lease.pid), "rb"))
                        descriptors += (lease_fd.fileno(),)
                    launcher = ["/usr/share/sddm/scripts/wayland-session", "/usr/bin/start-hyprland"]
                boot_controller, boot_child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET | socket.SOCK_CLOEXEC)
                with boot_controller, boot_child:
                    boot_controller.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
                    watchdog = stack.enter_context(process(
                        launcher,
                        work / "hyprland.log",
                        launch_env | {"HYPR_OWNER_FIXTURE_BOOT_FD": str(boot_child.fileno()),
                                      "HYPR_OWNER_FIXTURE_CONTROLLER": str(os.getpid()),
                                      "HYPR_OWNER_FIXTURE_CONFIG": str(config)},
                        pass_fds=() if sddm_login and stock_fallback else (boot_child.fileno(),),
                    ))
                    if stock_fallback:
                        boot_controller.shutdown(socket.SHUT_RDWR)
                    else:
                        nested_pid = owner_bootstrap.handoff(boot_controller, watchdog.pid, descriptors)
                compositor = watchdog
            else:
                compositor = stack.enter_context(process(
                    ["Hyprland", "--config", config], work / "hyprland.log",
                    launch_env | dict(zip(owner_bootstrap.CAPABILITY_KEYS, map(str, descriptors), strict=True)),
                    pass_fds=descriptors,
                ))
        finally:
            os.close(owner_handle)
        server_socket.close()
        channel.release_server_ends()
        wait_for(lambda: (runtime / "wayland-2").is_socket(), "nested Hyprland socket", compositor)
        instance = wait_for(lambda: signature(runtime), "nested Hyprland CLI socket", compositor)
        env |= {"WAYLAND_DISPLAY": "wayland-2", "HYPRLAND_INSTANCE_SIGNATURE": instance}
        shell_env |= {"WAYLAND_DISPLAY": "wayland-2", "HYPRLAND_INSTANCE_SIGNATURE": instance}
        assert json.loads(command(["hyprctl", "-j", "version"], env))["commit"] == VERSION
        print("Nested Hyprland " + VERSION, flush=True)
        if owner_rollout and not stock_fallback:
            assert os.path.samefile(f"/proc/{nested_pid}/exe", "/usr/bin/Hyprland")
            watcher_fds = {os.readlink(fd) for fd in Path(f"/proc/{watchdog.pid}/fd").iterdir()
                           if fd.is_symlink()}
            assert os.readlink(f"/proc/self/fd/{channel.receipt_read}") not in watcher_fds
            print("Authenticated the installed start-hyprland's compositor child; watchdog held no focus receipt writer.",
                  flush=True)
            if sddm_login:
                assert not (profile / "arm").exists() and len(list(profile.glob("consumed-*"))) == 1
                child_env = Path(f"/proc/{nested_pid}/environ").read_bytes().split(b"\0")
                assert b"PATH=" + login_path in child_env
                assert not any(item.startswith(b"HYPR_OWNER_FIXTURE_SDDM_PATH=") for item in child_env)
                assert not any(item.startswith(os.fsencode(owner_bootstrap.LEASE_KEY) + b"=")
                               for item in Path(f"/proc/{owner.pid}/environ").read_bytes().split(b"\0"))
                print("The installed SDDM Zsh launcher consumed one arm. An unrelated login kept the stock path. "
                      "The compositor inherited the original PATH.", flush=True)
        if not stock_fallback:
            check_status("focus denied before authenticated initialization", channel.request(1), Status.LOCK_UNKNOWN)
            publisher_socket.sendall(LOCK_UPDATE.pack(1, 0, 1, 0))
            check_status("same-UID forged Hello cannot establish unlocked", channel.request(1), Status.LOCK_UNKNOWN)
        marker = runtime / "hypr" / instance / "quickshell-lock-state"
        if owner_rollout:
            marker.write_text("pending")
        start_write.write(instance.encode())
        start_write.close()
        wait_for(lambda: "quickshell:lock" in command(["hyprctl", "globalshortcuts"], env),
                 "stock Quickshell lock publisher", owner)
        if owner_rollout:
            assert os.path.samefile(f"/proc/{owner.pid}/exe", "/usr/bin/quickshell")
            wait_for(lambda: marker.read_text() == "unlocked" and owner_shells(shell_env) == [owner.pid],
                     "named owner shell and stock recovery state", owner)
            supervisor = stack.enter_context(process(
                ["/usr/bin/bash", "/stock-quickshell-supervise", "ii", "--session-start"],
                work / "quickshell-supervise.log",
                shell_env | {"XDG_SESSION_ID": "isolated-focus-fixture"},
            ))
            wait_for(lambda: (marker.parent / "quickshell-supervise.lock").is_file(),
                     "stock supervisor's nested session lock", supervisor)
            assert owner_shells(shell_env) == [owner.pid]
            print("Installed named ii owner shell published unlocked recovery state; stock supervisor sees one shell.", flush=True)
        if stock_fallback:
            test_stock_fallback(channel, env, shell, shell_env, owner)
            return
        wait_for(lambda: channel.request(1).status != Status.LOCK_UNKNOWN,
                 "authenticated publisher initialization", owner)
        if integrated or channel_loss:
            if integrated:
                test_sddm_lease(channel, env, shell, shell_env, owner, publisher_socket, lease, lease_record, lease_death)
            else:
                test_channel_loss(channel, env, shell, shell_env, owner, publisher_socket, owner_rollout)
            test_rollback(work, channel, env, shell, shell_env, owner, compositor, config)
        else:
            test(work, stack, channel, env)
            test_pending_handshake(work, channel, env, shell, shell_env, owner, publisher_socket)
            if owner_rollout:
                # The stock supervisor polls five seconds when an instance vanishes.
                # The marker from the interrupted lock stays locked without a retry.
                time.sleep(5.2)
                assert supervisor.poll() is None and marker.read_text() == "locked"
                assert owner_shells(shell_env) == []
                print("Authenticated publisher crash retained the stock locked recovery marker and no shell respawned.",
                      flush=True)
                relative_lock = "modules/common/panels/lock/LockScreen.qml"
                shutil.copyfile(Path("/stock-shell") / relative_lock, shell / relative_lock)
                remove_fixture_plugin(channel, env, compositor, config)
                assert marker.read_text() == "locked" and owner_shells(shell_env) == [] and not lock_state(env)
                assert os.path.samefile(f"/proc/{nested_pid}/exe", "/usr/bin/Hyprland")
                print("Independent rollback restored stock source and closed focus with the publisher absent; "
                      "the original compositor and stock recovery marker survived.", flush=True)


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--publisher":
        run_publisher(int(sys.argv[2]), sys.argv[3])
        return 2
    flags = set(sys.argv[2:])
    known = {"--channel-loss", "--owner-rollout", "--stock-fallback", "--sddm-profile", "--lease-death",
             "--freecad-focus"}
    stock_focus = "--freecad-focus" in flags
    channel_loss, owner_rollout, stock_fallback = (flag in flags for flag in
                                                   ("--channel-loss", "--owner-rollout", "--stock-fallback"))
    sddm_login = "--sddm-profile" in flags
    lease_death = "--lease-death" in flags
    valid_flags = (len(flags) == len(sys.argv[2:]) and flags <= known and
                   (not stock_fallback or owner_rollout and not channel_loss) and
                   (not lease_death or sddm_login and not stock_fallback and not channel_loss) and
                   (not sddm_login or owner_rollout) and (not stock_focus or len(flags) == 1))
    if valid_flags and len(sys.argv) >= 2 and sys.argv[1] == "--inside":
        inside(channel_loss, owner_rollout, stock_fallback, sddm_login, lease_death, stock_focus)
        return 0
    if not valid_flags or len(sys.argv) < 2 or not (output := Path(sys.argv[1]).absolute()).is_dir() or any(output.iterdir()):
        print(f"Usage: {sys.argv[0]} EMPTY_EVIDENCE_DIRECTORY [--owner-rollout [--sddm-profile]] "
              "[--channel-loss | --stock-fallback | --lease-death | --freecad-focus]", file=sys.stderr)
        return 2
    repo = SOURCE.parents[2]
    for tool in ("bwrap", "dbus-run-session", "kwin_wayland", "Hyprland", "hyprctl",
                 "g++", "cc", "pkg-config", "wayland-scanner", "qs", "start-hyprland"):
        if not shutil.which(tool):
            raise RuntimeError(f"Missing fixture dependency: {tool}")
    args = [
        "bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
        "--setenv", "PATH", "/usr/bin", "--setenv", "LANG", "C.UTF-8",
        "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc", "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64", "--proc", "/proc",
        "--dev", "/dev", "--ro-bind", "/sys", "/sys", "--tmpfs", "/run", "--tmpfs", "/tmp",
        "--ro-bind", str(SOURCE), "/source", "--bind", str(output), "/work",
        "--ro-bind", str(repo / "dots/.config/quickshell/ii"), "/stock-shell",
        "--ro-bind", str(repo / "sdata/dist-arch/config/hypridle-pc.conf"), "/stock-idle.conf",
        "--ro-bind", str(repo / "sdata/dist-arch/bin/quickshell-supervise"), "/stock-quickshell-supervise",
    ]
    for render in sorted(Path("/dev/dri").glob("renderD*")):
        args += ["--dev-bind", str(render), str(render)]
    trace = output / "receipts.log"
    with trace.open("w") as logfile:
        run = subprocess.run(args + ["dbus-run-session", "--", "python3", "/source/run.py", "--inside"]
                             + sorted(flags),
                             stdout=logfile, stderr=subprocess.STDOUT, timeout=105)
    print(trace.read_text(), end="")
    return run.returncode


if __name__ == "__main__":
    sys.exit(main())
