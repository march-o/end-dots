"""Stock FreeCAD focus-dispatch rehearsal inside the private compositor."""

from dataclasses import dataclass
import json
from pathlib import Path
import re
import socket
import time
import uuid


APP = "org.freecad.FreeCAD"
BATCH = "[[BATCH]]j/activewindow;j/clients;j/monitors;j/workspaces;j/locked"
ADDRESS = re.compile(r"0x[0-9a-f]+")
OUTPUT_FIELDS = ("id", "name", "x", "y", "width", "height", "scale", "transform", "disabled", "dpmsStatus")


@dataclass(frozen=True)
class Target:
    address: str
    pid: int
    app: str
    monitor: int
    workspace: int

    @classmethod
    def from_window(cls, window):
        return cls(window["address"], window["pid"], window["class"], window["monitor"], window["workspace"]["id"])


class FixtureIPC:
    def __init__(self, path, runtime):
        if not Path("/work").is_mount() or Path("/run/user").exists() or path.parent.parent != runtime:
            raise RuntimeError("The focus test needs the disposable sandbox")
        self.path = path

    def request(self, command, deadline):
        data = bytearray()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            def bound():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Fixture IPC deadline reached")
                conn.settimeout(min(remaining, .10))

            wire = command.encode()
            if not wire or len(wire) >= 1023:
                raise ValueError("Fixture command exceeds one short request")
            bound()
            conn.connect(str(self.path / ".socket.sock"))
            bound()
            conn.sendall(wire)
            conn.shutdown(socket.SHUT_WR)
            while True:
                bound()
                chunk = conn.recv(65536)
                if not chunk:
                    return data.decode().strip()
                data += chunk
                if len(data) > 1024 * 1024:
                    raise ValueError("Oversized focus fixture reply")

    def snapshot(self, deadline):
        active, clients, outputs, workspaces, lock = (
            json.loads(part) for part in self.request(BATCH, deadline).split("\n\n\n"))
        return active, clients, outputs, workspaces, lock["locked"]


def topology(snapshot):
    return sorted(tuple(m[key] for key in OUTPUT_FIELDS) for m in snapshot[2])


def matches(snapshot, target, *, focused):
    active, clients, outputs, workspaces, locked = snapshot
    if locked is not False:
        return False
    windows = [w for w in clients if w.get("address") == target.address and w.get("mapped") is True
               and w.get("hidden") is False]
    monitors = [m for m in outputs if m["id"] == target.monitor and m["dpmsStatus"] is True and not m["disabled"]]
    spaces = [w for w in workspaces if w["id"] == target.workspace and w["monitorID"] == target.monitor]
    if len(windows) != 1 or len(monitors) != 1 or len(spaces) != 1 or Target.from_window(windows[0]) != target:
        return False
    if not focused:
        return True
    monitor = monitors[0]
    return (bool(active) and Target.from_window(active) == target and monitor["focused"] is True
            and sum(m["focused"] is True for m in outputs) == 1
            and monitor["activeWorkspace"]["id"] == target.workspace
            and monitor["specialWorkspace"]["id"] == 0)


def focus(ipc, target, trace, *, event=True, before_dispatch=lambda: None, after_dispatch=lambda: None):
    if not ADDRESS.fullmatch(target.address) or target.app != APP or any(
        type(value) is not int for value in (target.pid, target.monitor, target.workspace)
    ):
        raise ValueError("Invalid fixture target")
    request_id = str(uuid.uuid4())
    received = time.monotonic_ns()
    marks = {"receive": 0}
    deadline = time.monotonic() + .60
    cues = set()

    def mark(name):
        marks[name] = time.monotonic_ns() - received

    def finish(outcome):
        mark("return")
        trace.write(json.dumps({"request": request_id, "outcome": outcome, "elapsed_ns": marks}) + "\n")
        trace.flush()
        return outcome, cues

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as events:
        if event:
            events.settimeout(.10)
            try:
                events.connect(str(ipc.path / ".socket2.sock"))
            except OSError:
                event = False
        try:
            before = ipc.snapshot(deadline)
            if not matches(before, target, focused=False):
                return finish("stale")
            before_dispatch()
            current = ipc.snapshot(deadline)
            if not matches(current, target, focused=False) or topology(current) != topology(before):
                return finish("stale")
            if matches(current, target, focused=True):
                mark("observed_focus")
                return finish("already_focused")

            mark("dispatch")
            selector = f"address:{target.address}"
            # Recheck the target inside the dispatch callback as well as in the
            # surrounding complete snapshots. The stock dispatcher owns focus.
            reply = ipc.request(f'''/eval local w=hl.get_window("{selector}")
                if not w or not w.mapped or w.hidden or w.pid~={target.pid} or w.class~="{APP}"
                    or not w.workspace or w.workspace.id~={target.workspace}
                    or not w.monitor or w.monitor.id~={target.monitor} or not w.monitor.dpms_status then
                    error("fixture focus target changed")
                end
                hl.dispatch(hl.dsp.focus({{window="{selector}"}}))''', deadline)
            if reply != "ok":
                return finish("uncertain")
            after_dispatch()
            buffered = b""
            monitor = next(m for m in current[2] if m["id"] == target.monitor)
            expected = {
                b"activewindowv2>>" + target.address[2:].encode(): "activewindowv2",
                b"focusedmon>>" + (monitor["name"] + "," + next(w["name"] for w in current[3]
                    if w["id"] == target.workspace)).encode(): "focusedmon",
                b"focusedmonv2>>" + (monitor["name"] + "," + str(target.workspace)).encode(): "focusedmonv2",
            }
            while time.monotonic() < deadline:
                remaining = min(.025, max(0, deadline - time.monotonic()))
                if event:
                    events.settimeout(remaining)
                    try:
                        chunk = events.recv(8192)
                        event = bool(chunk)
                        buffered += chunk
                        lines = buffered.split(b"\n")
                        buffered = lines.pop()
                        cues.update(expected[line] for line in lines if line in expected)
                        if len(buffered) > 8192:
                            return finish("uncertain")
                    except (TimeoutError, BlockingIOError):
                        pass
                else:
                    time.sleep(remaining)
                current = ipc.snapshot(deadline)
                if topology(current) != topology(before) or not matches(current, target, focused=False):
                    return finish("uncertain")
                if matches(current, target, focused=True):
                    mark("observed_focus")
                    return finish("verified")
        except (OSError, ValueError, KeyError, TypeError):
            return finish("uncertain")
    return finish("uncertain")


def exercise(work, path, env, stack, command, process, ready, wait_for):
    ipc = FixtureIPC(path, Path(env["XDG_RUNTIME_DIR"]))

    def snapshot():
        return ipc.snapshot(time.monotonic() + .30)

    def ctl(*args):
        return command(["hyprctl", *args], env, timeout=1)

    def launch(kind, *args):
        child = stack.enter_context(process([work / "focus-fixture-client", kind, *args],
                                            work / (kind + "-" + "-".join(args) + ".log"), env, control=True))
        ready(child, {"window": "mapped", "keyboard": "keyboard", "lock": "locked"}[kind])
        return child

    def pick(app):
        return next((Target.from_window(w) for w in snapshot()[1] if w["class"] == app and w["mapped"]), None)

    def focus_other(address):
        assert ctl("dispatch", 'hl.dsp.focus({window="address:' + address + '"})') == "ok"

    launch("keyboard")
    target_process = launch("window", APP)
    launch("window", "focus.peer")
    target = wait_for(lambda: pick(APP), "stock focus target")
    other = wait_for(lambda: pick("focus.peer"), "stock focus peer")
    assert target.monitor == other.monitor
    focus_other(other.address)
    with (work / "freecad-focus.jsonl").open("w") as trace:
        result, cues = focus(ipc, target, trace)
        assert result == "verified" and cues == {"activewindowv2"}, (result, cues)
        assert focus(ipc, target, trace) == ("already_focused", set())
        focus_other(other.address)
        assert focus(ipc, target, trace, event=False) == ("verified", set())
        focus_other(other.address)

        def lose_observation():
            raise TimeoutError("simulated lost post-dispatch observation")

        assert focus(ipc, target, trace, after_dispatch=lose_observation)[0] == "uncertain"
        assert matches(snapshot(), target, focused=True)

        assert ctl("output", "create", "headless", "FOCUS-EXTRA") == "ok"
        second = wait_for(lambda: next((m for m in snapshot()[2] if m["name"] == "FOCUS-EXTRA"), None),
                          "private second output")
        assert ctl("dispatch", 'hl.dsp.window.move({workspace=' + str(second["activeWorkspace"]["id"]) +
                   ',window="address:' + target.address + '",follow=false})') == "ok"
        moved = wait_for(lambda: w if (w := pick(APP)) and w.monitor == second["id"] else None,
                         "target on second output")
        focus_other(other.address)
        assert focus(ipc, target, trace)[0] == "stale"
        result, cues = focus(ipc, moved, trace)
        assert result == "verified" and {"activewindowv2", "focusedmon", "focusedmonv2"} <= cues, (result, cues)

        focus_other(other.address)
        lockers = []

        def lock_before_dispatch():
            lockers.append(launch("lock"))

        assert focus(ipc, moved, trace, before_dispatch=lock_before_dispatch)[0] == "stale"
        locker, = lockers
        locker.stdin.write(b"u")
        locker.stdin.flush()
        ready(locker, "unlocked")
        wait_for(lambda: not snapshot()[4], "private unlock")

        def remove_output():
            assert ctl("output", "remove", "FOCUS-EXTRA") == "ok"
            wait_for(lambda: len(snapshot()[2]) == 1, "private output removal")

        assert focus(ipc, moved, trace, before_dispatch=remove_output)[0] == "stale"
        current = wait_for(lambda: w if (w := pick(APP)) and w.monitor == other.monitor else None,
                           "target returned to first output")
        focus_other(other.address)

        def remove_target():
            target_process.terminate()
            target_process.wait(timeout=1)
            wait_for(lambda: pick(APP) is None, "private target removal")

        assert focus(ipc, current, trace, after_dispatch=remove_target)[0] == "uncertain"
        assert focus(ipc, current, trace)[0] == "stale"
    print("Stock focus tested on two private outputs, including activewindowv2 and both focusedmon payloads.", flush=True)
