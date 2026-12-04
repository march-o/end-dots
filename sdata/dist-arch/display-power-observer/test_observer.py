#!/usr/bin/env python3
"""Private Wayland fixtures for stock control and passive output-power observations."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import selectors
import shlex
import subprocess
import tempfile
import time
import unittest


SOURCE = Path(__file__).resolve().parent
REPO = SOURCE.parents[2]
XML = SOURCE / "wlr-output-power-management-unstable-v1.xml"
STOCK_CONFIG = REPO / "dots/.config/hypr/hypridle.conf"
STOCK_COMMANDS = {
    ("dispatch", 'hl.dsp.dpms({ action = "disable" })'): b"D",
    ("dispatch", 'hl.dsp.dpms({ action = "enable" })'): b"E",
}


class Lines:
    def __init__(self, process):
        self.fd = process.stdout.fileno()
        self.pending = b""

    def read(self, timeout=3):
        deadline = time.monotonic() + timeout
        with selectors.DefaultSelector() as selector:
            selector.register(self.fd, selectors.EVENT_READ)
            while b"\n" not in self.pending:
                if not selector.select(max(0, deadline - time.monotonic())):
                    raise AssertionError("Timed out waiting for fixture output")
                chunk = os.read(self.fd, 65536)
                if not chunk:
                    raise AssertionError("Fixture closed before its expected output")
                self.pending += chunk
        line, self.pending = self.pending.split(b"\n", 1)
        return line.decode()

    def receipt(self):
        return json.loads(self.read())


@contextmanager
def fixtures(scenario="normal"):
    with tempfile.TemporaryDirectory(prefix="power-observe-") as directory:
        work = Path(directory)
        fifo = work / "dispatcher"
        os.mkfifo(fifo, 0o600)
        env = os.environ | {"XDG_RUNTIME_DIR": directory, "WAYLAND_DISPLAY": "power-observer-fixture"}
        env.pop("WAYLAND_SOCKET", None)
        subprocess.run([SOURCE / "build", work], check=True, timeout=10)
        subprocess.run(["wayland-scanner", "server-header", XML, work / "output-power-server.h"], check=True)
        subprocess.run(["wayland-scanner", "private-code", XML, work / "protocol.c"], check=True)
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "wayland-server"], text=True).split()
        subprocess.run([
            "cc", "-std=c17", "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter",
            "-I", work, SOURCE / "fixture.c", work / "protocol.c", *flags, "-o", work / "fixture",
        ], check=True, timeout=10)
        with subprocess.Popen([work / "fixture", scenario, fifo], env=env, stdout=subprocess.PIPE) as server:
            audit = Lines(server)
            try:
                assert audit.read() == "ready"
                yield work / "display-power-observe", env, fifo, server, audit
            finally:
                if server.poll() is None:
                    server.terminate()
                remaining, _ = server.communicate(timeout=3)
                assert b"FORBIDDEN Wayland set_mode" not in audit.pending + remaining


@contextmanager
def stream(observer, env):
    with subprocess.Popen([observer], env=env, stdout=subprocess.PIPE) as process:
        try:
            yield Lines(process)
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=3)


def model_input(fifo, value):
    fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
    try:
        os.write(fd, value)
    finally:
        os.close(fd)


def stock_cli_fixture(fifo, args):
    value = STOCK_COMMANDS.get(tuple(args))
    if value is None:
        raise ValueError(f"Unknown stock DPMS arguments: {args!r}")
    model_input(fifo, value)


def stock_idle_command(hook):
    for line in STOCK_CONFIG.read_text().splitlines():
        key, _, arg = line.partition("=")
        if key.strip() == hook and "hl.dsp.dpms" in arg:
            argv = shlex.split(arg)
            assert argv[0] == "hyprctl"
            return argv[1:]
    raise AssertionError(f"Missing stock {hook} DPMS command")


def mode_map(snapshot):
    return {entry["name"]: entry["mode"] for entry in snapshot["outputs"]}


class ObserverTests(unittest.TestCase):
    def test_initial_and_stock_cli_readback(self):
        with fixtures() as (observer, env, fifo, _, audit), stream(observer, env) as events:
            initial = events.receipt()
            self.assertEqual((initial["kind"], initial["status"], initial["generation"]), ("snapshot", "complete", 1))
            self.assertEqual(mode_map(initial), {"DP-1": "on", "DP-2": "off"})
            for hook, expected, outputs in [
                ("on-timeout", "off", {"DP-1"}),
                ("on-resume", "on", {"DP-1", "DP-2"}),
            ]:
                stock_cli_fixture(fifo, stock_idle_command(hook))
                self.assertEqual(audit.read(), "dispatcher " + expected)
                readbacks = [events.receipt() for _ in outputs]
                self.assertEqual({event["name"] for event in readbacks}, outputs)
                self.assertTrue(all((event["kind"], event["mode"], event["generation"]) ==
                                    ("readback", expected, 1) for event in readbacks))

    def test_initial_incomplete_and_unavailable(self):
        for scenario, status, reason in [
            ("empty", "incomplete", "no_outputs"),
            ("duplicate", "incomplete", "output_unknown"),
            ("old-output", "incomplete", "output_unknown"),
            ("missing-alert", "incomplete", "output_unknown"),
            ("no-manager", "unavailable", "power_manager_missing"),
        ]:
            with self.subTest(scenario=scenario), fixtures(scenario) as (observer, env, *_):
                result = subprocess.run([observer, "--once"], env=env, capture_output=True, timeout=3)
                receipt = json.loads(result.stdout)
                self.assertEqual((result.returncode, receipt["status"], receipt["reason"]), (1, status, reason))

    def test_exclusive_denial_preserves_first_observer_and_dispatcher(self):
        with fixtures("exclusive") as (observer, env, fifo, _, audit):
            with stream(observer, env) as owner:
                self.assertEqual(owner.receipt()["status"], "complete")
                denied = subprocess.run([observer, "--once"], env=env, capture_output=True, timeout=3)
                receipt = json.loads(denied.stdout)
                self.assertEqual((denied.returncode, receipt["status"], receipt["reason"]),
                                 (1, "incomplete", "power_object_failed"))
                self.assertEqual(set(mode_map(receipt).values()), {"unknown"})
                self.assertEqual({audit.read(), audit.read()}, {"denied DP-1", "denied DP-2"})
                stock_cli_fixture(fifo, stock_idle_command("on-timeout"))
                self.assertEqual(audit.read(), "dispatcher off")
                self.assertEqual(owner.receipt()["mode"], "off")
            readback = subprocess.run([observer, "--once"], env=env, capture_output=True, timeout=3)
            self.assertEqual(readback.returncode, 0)
            self.assertEqual(mode_map(json.loads(readback.stdout)), {"DP-1": "off", "DP-2": "off"})

    def test_topology_refresh_and_stale_generation_fence(self):
        with fixtures() as (observer, env, fifo, *_), stream(observer, env) as events:
            self.assertEqual(events.receipt()["generation"], 1)
            model_input(fifo, b"A")
            self.assertEqual(events.receipt(), {"kind": "invalidated", "generation": 1, "reason": "topology_changed"})
            added = events.receipt()
            self.assertEqual((added["generation"], added["status"], mode_map(added)),
                             (2, "complete", {"DP-1": "on", "DP-2": "off", "HEADLESS-1": "on"}))
            model_input(fifo, b"R")
            self.assertEqual(events.receipt(), {"kind": "invalidated", "generation": 2, "reason": "topology_changed"})
            removed = events.receipt()
            self.assertEqual((removed["generation"], removed["status"], mode_map(removed)),
                             (3, "complete", {"DP-1": "on", "HEADLESS-1": "on"}))

    def test_observer_loss_invalidates_receipt(self):
        with fixtures() as (observer, env, fifo, server, _), stream(observer, env) as events:
            self.assertEqual(events.receipt()["status"], "complete")
            model_input(fifo, b"P")
            self.assertEqual(events.receipt(), {"kind": "invalidated", "generation": 1, "reason": "power_object_failed"})
        with fixtures() as (observer, env, fifo, server, _), stream(observer, env) as events:
            self.assertEqual(events.receipt()["status"], "complete")
            server.terminate()
            server.wait(timeout=3)
            self.assertEqual(events.receipt(), {"kind": "invalidated", "generation": 1, "reason": "display_disconnected"})


if __name__ == "__main__":
    unittest.main()
