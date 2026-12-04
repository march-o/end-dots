#!/usr/bin/env python3
"""Exercise the stock Hyprland dispatcher and Quickshell button in the CI sandbox."""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from test_observer import SOURCE, STOCK_COMMANDS, mode_map, stock_idle_command, stream


ROUTE = Path("/work/power-observer-route.json")
SESSION_KEYS = ("XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE")


def command(args, env=None):
    return subprocess.run(args, env=env, text=True, capture_output=True, check=True, timeout=8).stdout


def wait_for(child, value, description):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and child.poll() is None:
        result = value()
        if result:
            return result
        time.sleep(0.05)
    raise RuntimeError(f"Could not start {description}. See the private compositor logs.")


def only_socket(runtime):
    signatures = [path for path in (runtime / "hypr").glob("*") if (path / ".socket.sock").is_socket()]
    return signatures[0].name if len(signatures) == 1 else None


@contextmanager
def process(args, log, env):
    with log.open("w") as output, subprocess.Popen(args, env=env, stdout=output, stderr=subprocess.STDOUT) as child:
        try:
            yield child
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=3)


@contextmanager
def nested_hyprland(artifacts):
    with tempfile.TemporaryDirectory(prefix="qci-power-") as directory, ExitStack() as stack:
        runtime = Path(directory)
        env = os.environ | {"XDG_RUNTIME_DIR": directory}
        for variable in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "HYPRLAND_INSTANCE_SIGNATURE"):
            env.pop(variable, None)
        observer = runtime / "display-power-observe"
        command([SOURCE / "build", runtime], env)
        kwin = stack.enter_context(process(
            ["kwin_wayland", "--virtual", "--width", "1024", "--height", "768", "--socket", "wayland-1"],
            artifacts / "power-parent-kwin.log", env,
        ))
        wait_for(kwin, lambda: (runtime / "wayland-1").is_socket(), "virtual KWin")

        config = runtime / "hyprland.lua"
        config.write_text("""hl.config({
  misc = { disable_hyprland_logo = true, disable_splash_rendering = true },
  xwayland = { enabled = false }
})
""")
        hypr = stack.enter_context(process(
            ["Hyprland", "--config", config], artifacts / "power-nested-hyprland.log",
            env | {"WAYLAND_DISPLAY": "wayland-1"},
        ))
        wait_for(hypr, lambda: (runtime / "wayland-2").is_socket(), "nested Hyprland display")
        signature = wait_for(hypr, lambda: only_socket(runtime), "nested Hyprland command socket")
        env |= {"WAYLAND_DISPLAY": "wayland-2", "HYPRLAND_INSTANCE_SIGNATURE": signature}
        version = json.loads(command(["/usr/bin/hyprctl", "version", "-j"], env))
        assert version["version"] == "0.56.2", version["version"]
        yield observer, env, version["commit"]


def route_stock_cli(route, args):
    if route != ROUTE or not route.parent.is_mount() or os.environ.get("XDG_RUNTIME_DIR") != "/tmp/qci":
        raise ValueError("The route belongs to the isolated Quickshell fixture")
    if tuple(args) not in STOCK_COMMANDS:
        raise ValueError(f"Unsupported fixture DPMS command: {args!r}")
    private = json.loads(route.read_text())
    if set(private) != set(SESSION_KEYS):
        raise ValueError("Invalid nested fixture session fields")
    runtime = Path(private["XDG_RUNTIME_DIR"])
    if runtime.parent != Path("/tmp") or not runtime.name.startswith("qci-power-"):
        raise ValueError("Invalid nested fixture runtime")
    if private["HYPRLAND_INSTANCE_SIGNATURE"] != only_socket(runtime) or private["WAYLAND_DISPLAY"] != "wayland-2":
        raise ValueError("The route does not match the nested fixture's sockets")
    env = os.environ | private
    return command(["/usr/bin/hyprctl", *args], env)


def expect_modes(events, outputs, mode):
    receipts = [events.receipt() for _ in outputs]
    for receipt in receipts:
        assert (receipt["kind"], receipt["generation"], receipt["mode"]) == ("readback", 1, mode), receipt
    assert {receipt["name"] for receipt in receipts} == outputs, receipts
    return receipts


def check_quickshell(shell_path, route, artifacts):
    root = Path("/work")
    assert root.is_mount() and Path(os.environ["XDG_RUNTIME_DIR"]) == Path("/tmp/qci")
    assert shell_path == root / "shell" and route == ROUTE
    assert artifacts == root / "artifacts"
    ipc = ["qs", "-p", shell_path, "ipc", "call"]
    with nested_hyprland(artifacts) as (observer, env, commit), stream(observer, env) as first, stream(observer, env) as second:
        initial = first.receipt()
        modes = mode_map(initial)
        outputs = set(modes)
        assert initial["status"] == "complete" and outputs and set(modes.values()) == {"on"}, initial
        concurrent = second.receipt()
        assert concurrent["status"] == "complete" and mode_map(concurrent) == modes, concurrent
        trace = {"compositor_commit": commit, "initial": [initial, concurrent]}
        timings = trace["timings_ms"] = {}
        print(f"Hyprland 0.56.2 {commit}: two concurrent observer clients received initial mode for {sorted(outputs)}")

        start = time.perf_counter()
        assert command(["/usr/bin/hyprctl", *stock_idle_command("on-timeout")], env).strip() == "ok"
        trace["cli_disable"] = [expect_modes(first, outputs, "off"), expect_modes(second, outputs, "off")]
        readback = json.loads(command([observer, "--once"], env))
        assert readback["status"] == "complete" and mode_map(readback) == dict.fromkeys(outputs, "off"), readback
        trace["fresh_off_snapshot"] = readback
        timings["cli_disable_and_fresh_off"] = 1000 * (time.perf_counter() - start)
        print(f"Stock CLI disable through two observers and fresh OFF snapshot: {timings['cli_disable_and_fresh_off']:.1f} ms")

        start = time.perf_counter()
        assert command(["/usr/bin/hyprctl", *stock_idle_command("on-resume")], env).strip() == "ok"
        trace["cli_enable"] = [expect_modes(first, outputs, "on"), expect_modes(second, outputs, "on")]
        timings["cli_enable"] = 1000 * (time.perf_counter() - start)
        print(f"Stock CLI enable through two observers: {timings['cli_enable']:.1f} ms")

        route.write_text(json.dumps({key: env[key] for key in SESSION_KEYS}))
        try:
            start = time.perf_counter()
            assert command([*ipc, "localCi", "clickStockScreenOff"]).strip() == "true"
            trace["quickshell_button"] = [expect_modes(first, outputs, "off"), expect_modes(second, outputs, "off")]
            assert command([*ipc, "lock", "isActive"]).strip() == "true"
            trace["quickshell_locked"] = True
            timings["quickshell_click"] = 1000 * (time.perf_counter() - start)
            print(f"Stock Quickshell bar click through OFF readback and lock state: {timings['quickshell_click']:.1f} ms")
        finally:
            route.unlink()
            command([*ipc, "lock", "deactivate"])
        (artifacts / "stock-dpms-receipts.json").write_text(json.dumps(trace, indent=2) + "\n")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--route-cli":
        print(route_stock_cli(Path(sys.argv[2]), sys.argv[3:]), end="")
    else:
        check_quickshell(*(Path(argument) for argument in sys.argv[1:]))
