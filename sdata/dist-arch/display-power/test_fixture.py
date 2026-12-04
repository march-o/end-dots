#!/usr/bin/env python3
"""Exercise the CLI and MCP against a private, simulated output-power compositor."""
from collections import defaultdict
from contextlib import contextmanager
import json
import os
from pathlib import Path
import selectors
import shutil
import statistics
import subprocess
import tempfile
import time
import unittest


SOURCE = Path(__file__).resolve().parent
XML = SOURCE / "wlr-output-power-management-unstable-v1.xml"


class DisplayPowerFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="display-power-")
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name)
        cls.env = os.environ | {"XDG_RUNTIME_DIR": temp.name, "WAYLAND_DISPLAY": "power-fixture"}
        cls.env.pop("WAYLAND_SOCKET", None)
        drm = cls.work / "drm"
        drm.mkdir()
        for card, driver in [(0, "amdgpu"), (1, "evdi")]:
            device = drm / f"card{card}" / "device"
            device.mkdir(parents=True)
            (device / "driver").symlink_to(f"../../../drivers/{driver}")
        for card, name, status in (
            (0, "DP-1", "connected"), (0, "DP-2", "connected"),
            (0, "HDMI-A-1", "connected"), (0, "DP-3", "disconnected"), (0, "DP-4", "connected"),
            (1, "DVI-I-1", "connected"), (0, "HEADLESS-1", "connected"),
        ):
            connector = drm / f"card{card}-{name}"
            connector.mkdir()
            (connector / "status").write_text(status + "\n")

        for mode, output in (
            ("client-header", "output-power-client.h"),
            ("server-header", "output-power-server.h"),
            ("private-code", "protocol.c"),
        ):
            subprocess.run(["wayland-scanner", mode, XML, cls.work / output], check=True)

        def compile_fixture(source, library, output, *options):
            flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", library], text=True).split()
            subprocess.run([
                "cc", "-std=c17", "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter",
                *options, "-I", cls.work, SOURCE / source, cls.work / "protocol.c", *flags,
                "-o", cls.work / output,
            ], check=True)

        compile_fixture("client.c", "wayland-client", "display-power-wayland", f'-DDRM_ROOT="{drm}"')
        compile_fixture("fixture.c", "wayland-server", "server")
        cls.launcher = shutil.copy2(SOURCE / "display-power", cls.work)

    @contextmanager
    def server(self, scenario="normal"):
        (self.work / "power-fixture").unlink(missing_ok=True)
        with subprocess.Popen([self.work / "server", scenario], env=self.env, stdout=subprocess.PIPE, text=True) as server:
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(server.stdout, selectors.EVENT_READ)
                    self.assertTrue(selector.select(timeout=2), "fixture startup timed out")
                self.assertEqual(server.stdout.readline(), "ready\n")
                audit = []
                yield audit
            finally:
                server.terminate()
                stdout, _ = server.communicate(timeout=2)
                audit.extend(stdout.splitlines())

    def cli(self, *args):
        process = subprocess.run(
            [self.launcher, *args], env=self.env, text=True, capture_output=True, timeout=4,
        )
        return process.returncode, json.loads(process.stdout)

    def test_exact_and_noop(self):
        with self.server() as audit:
            self.assertEqual(self.cli("off", "DP-2"), (0, {
                "scope": "exact", "connector": "DP-2", "status": "off", "verification": "wayland_output_power_mode",
                "outputs": [{"connector": "DP-2", "status": "off"}],
            }))
            self.assertEqual(self.cli("off", "DP-2")[1]["status"], "already_off")
            self.assertEqual(self.cli("off", "HDMI-A-1")[1]["status"], "already_off")
        self.assertEqual(audit, ["set DP-2 0"])

    def test_all_excludes_remote_virtual_and_disconnected(self):
        with self.server() as audit:
            code, receipt = self.cli("off-all-physical")
            self.assertEqual((code, receipt["status"]), (0, "off"))
            self.assertEqual(receipt["outputs"], [
                {"connector": "DP-1", "status": "off"}, {"connector": "DP-2", "status": "off"},
                {"connector": "HDMI-A-1", "status": "already_off"},
            ])
            self.assertEqual(self.cli("off-all-physical")[1]["status"], "already_off")
        self.assertEqual(audit, ["set DP-1 0", "set DP-2 0"])

    def test_unavailable_never_mutates(self):
        for scenario, connector in [
            ("normal", "DP-3"), ("normal", "DP-30"), ("normal", "HEADLESS-1"), ("normal", "DVI-I-1"),
            ("duplicate", "DP-2"), ("no-manager", "DP-2"), ("failed", "DP-2"),
        ]:
            with self.subTest(scenario=scenario, connector=connector), self.server(scenario) as audit:
                code, receipt = self.cli("off", connector)
                self.assertEqual((code, receipt["status"]), (1, "unavailable"))
            self.assertEqual(audit, [])

    def test_partial_reports_each_output(self):
        with self.server("failed") as audit:
            code, receipt = self.cli("off-all-physical")
            self.assertEqual((code, receipt["status"]), (1, "partial"))
            self.assertEqual(receipt["outputs"], [
                {"connector": "DP-1", "status": "off"}, {"connector": "DP-2", "status": "unavailable"},
                {"connector": "HDMI-A-1", "status": "already_off"},
            ])
        self.assertEqual(audit, ["set DP-1 0"])

    def test_hotplug_is_reported_without_retargeting(self):
        with self.server("hotplug") as audit:
            code, receipt = self.cli("off-all-physical")
            self.assertEqual((code, receipt["status"]), (1, "partial"))
            self.assertIn({"connector": "DP-4", "status": "unavailable"}, receipt["outputs"])
        self.assertEqual(audit, ["set DP-1 0", "set DP-2 0"])

    def test_sent_without_confirmed_off_is_never_replayed(self):
        for scenario in ("dropped", "silent", "wake-after-request"):
            with self.subTest(scenario=scenario), self.server(scenario) as audit:
                code, receipt = self.cli("off", "DP-2")
                self.assertEqual((code, receipt["status"]), (1, "unconfirmed"))
                self.assertEqual(receipt["outputs"], [{"connector": "DP-2", "status": "unconfirmed"}])
            self.assertEqual(audit, ["set DP-2 0"])

    def test_mcp_scope_and_strict_arguments(self):
        def message(method, params=None, request_id=None):
            data = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                data["params"] = params
            if request_id is not None:
                data["id"] = request_id
            return json.dumps(data) + "\n"

        requests = "".join([
            message("initialize", {"protocolVersion": "2025-11-25"}, 1),
            message("notifications/initialized"),
            message("tools/list", {}, 2),
            message("tools/call", {"name": "display_power_off", "arguments": {"connector": "DP-2", "mode": "on"}}, 3),
            message("tools/call", {"name": "display_power_off", "arguments": {"connector": "DP-2"}}, 4),
            message("tools/call", {"name": "display_power_off_all_physical", "arguments": {}}, 5),
        ])
        with self.server() as audit:
            process = subprocess.run([self.launcher, "mcp"], env=self.env, input=requests,
                                     text=True, capture_output=True, check=True, timeout=4)
            replies = {reply["id"]: reply for reply in map(json.loads, process.stdout.splitlines())}
            self.assertEqual({tool["name"] for tool in replies[2]["result"]["tools"]},
                             {"display_power_off", "display_power_off_all_physical"})
            self.assertEqual(replies[3]["error"]["code"], -32602)
            self.assertEqual(replies[4]["result"]["structuredContent"]["outputs"],
                             [{"connector": "DP-2", "status": "off"}])
            self.assertEqual(replies[5]["result"]["structuredContent"]["status"], "off")
        self.assertEqual(audit, ["set DP-2 0", "set DP-1 0"])

    def test_fixture_timings(self):
        elapsed = defaultdict(list)
        for _ in range(20):
            with self.server():
                for label, args, expected in (
                    ("exact on-to-off", ("off", "DP-2"), "off"),
                    ("exact already off", ("off", "DP-2"), "already_off"),
                    ("all physical, mixed modes", ("off-all-physical",), "off"),
                ):
                    start = time.perf_counter_ns()
                    self.assertEqual(self.cli(*args)[1]["status"], expected)
                    elapsed[label].append((time.perf_counter_ns() - start) / 1e6)
        for label, timings in elapsed.items():
            ordered = sorted(timings)
            print(f"{label}: n={len(timings)} p50={statistics.median(timings):.1f} ms "
                  f"p95={ordered[18]:.1f} ms max={ordered[-1]:.1f} ms")
        with self.server("silent"):
            start = time.perf_counter_ns()
            self.assertEqual(self.cli("off", "DP-2")[1]["status"], "unconfirmed")
            print(f"no OFF event: {(time.perf_counter_ns() - start) / 1e6:.1f} ms")


if __name__ == "__main__":
    unittest.main()
