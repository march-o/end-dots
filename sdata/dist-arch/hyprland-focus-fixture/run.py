#!/usr/bin/env python3
"""Build and run the fixed focus fixture under private virtual KWin and Hyprland."""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
from enum import IntEnum
import json
import os
from pathlib import Path
import selectors
import shutil
import struct
import subprocess
import sys
import tempfile
import time


SOURCE = Path(__file__).resolve().parent
VERSION = "efb50993780079460b0cbed1363e2166a2de1d9f"
REQUEST = struct.Struct("=QQIi16s64s128s")
RECEIPT = struct.Struct("=QQQII")
SEAT = b"Hyprland"
VERIFY = 0b1111110
ATTEMPT = 1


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


def inside():
    work = Path("/work")
    assert work.is_mount() and not Path("/run/user").exists()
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
        channel = Channel()
        stack.callback(channel.close)
        config = runtime / "hyprland.lua"
        config.write_text("""hl.config({
  misc = { disable_hyprland_logo = true, disable_splash_rendering = true },
  input = { follow_mouse = 1 },
  xwayland = { enabled = false }
})
hl.monitor({ output = "", mode = "preferred", position = "auto", scale = 1 })
hl.plugin.load("/work/guarded-focus-fixture.so")
""")
        compositor = stack.enter_context(process(
            ["Hyprland", "--config", config], work / "hyprland.log",
            env | {"WAYLAND_DISPLAY": "wayland-1", "HYPR_FOCUS_FIXTURE_REQUEST": str(channel.request_read),
                   "HYPR_FOCUS_FIXTURE_RECEIPT": str(channel.receipt_write)},
            pass_fds=(channel.request_read, channel.receipt_write),
        ))
        channel.release_server_ends()
        wait_for(lambda: (runtime / "wayland-2").is_socket(), "nested Hyprland socket", compositor)
        instance = wait_for(lambda: signature(runtime), "nested Hyprland CLI socket", compositor)
        env |= {"WAYLAND_DISPLAY": "wayland-2", "HYPRLAND_INSTANCE_SIGNATURE": instance}
        assert json.loads(command(["hyprctl", "-j", "version"], env))["commit"] == VERSION
        print("Nested Hyprland " + VERSION, flush=True)
        test(work, stack, channel, env)


def main():
    if len(sys.argv) == 2 and sys.argv[1] == "--inside":
        inside()
        return 0
    if len(sys.argv) != 2 or not (output := Path(sys.argv[1]).absolute()).is_dir() or any(output.iterdir()):
        print(f"Usage: {sys.argv[0]} EMPTY_EVIDENCE_DIRECTORY", file=sys.stderr)
        return 2
    for tool in ("bwrap", "dbus-run-session", "kwin_wayland", "Hyprland", "hyprctl",
                 "g++", "cc", "pkg-config", "wayland-scanner"):
        if not shutil.which(tool):
            raise RuntimeError(f"Missing fixture dependency: {tool}")
    args = [
        "bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
        "--setenv", "PATH", "/usr/bin", "--setenv", "LANG", "C.UTF-8",
        "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc", "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64", "--proc", "/proc",
        "--dev", "/dev", "--ro-bind", "/sys", "/sys", "--tmpfs", "/run", "--tmpfs", "/tmp",
        "--ro-bind", str(SOURCE), "/source", "--bind", str(output), "/work",
    ]
    for render in sorted(Path("/dev/dri").glob("renderD*")):
        args += ["--dev-bind", str(render), str(render)]
    trace = output / "receipts.log"
    with trace.open("w") as logfile:
        run = subprocess.run(args + ["dbus-run-session", "--", "python3", "/source/run.py", "--inside"],
                             stdout=logfile, stderr=subprocess.STDOUT, timeout=105)
    print(trace.read_text(), end="")
    return run.returncode


if __name__ == "__main__":
    sys.exit(main())
