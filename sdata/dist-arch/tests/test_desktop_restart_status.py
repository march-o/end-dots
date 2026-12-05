from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import unittest
from uuid import UUID


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from desktop_restart_status import Acceptance, Host, Observation, RestartStatus


ACCEPTED = datetime(2026, 12, 5, 9, 49, 21, tzinfo=timezone.utc)
BOOTED = datetime(2026, 12, 5, 9, 51, 29, tzinfo=timezone.utc)
DESKTOP = Host("ash-desktop", "martins-pc", UUID(int=1))
OLD_BOOT = UUID(int=2)
NEW_BOOT = UUID(int=3)
RECEIPT = Acceptance(DESKTOP, UUID(int=4), OLD_BOOT, ACCEPTED)


class DesktopRestartStatusTest(unittest.TestCase):
    def setUp(self):
        self.check = RestartStatus(RECEIPT, timedelta(seconds=120))

    def test_acceptance_and_old_boot_are_unverified_even_with_picture_and_graphics(self):
        before = self.check.snapshot(ACCEPTED)
        self.assertEqual(before["acceptance"], "accepted")
        self.assertFalse(before["new_boot_verified"])
        after = ACCEPTED + timedelta(seconds=85)
        self.check.observe(Observation(DESKTOP, OLD_BOOT, after, ACCEPTED - timedelta(days=1), True, True))
        observed = self.check.snapshot(after)
        self.assertEqual(observed["last_probe"], "old_boot")
        for key in ("new_boot_verified", "graphical_ready", "physical_picture_verified"):
            self.assertFalse(observed[key])

    def test_wrong_host_does_not_count_even_with_the_expected_alias_and_hostname(self):
        other = replace(DESKTOP, machine_id=UUID(int=5))
        self.check.observe(Observation(other, NEW_BOOT, BOOTED, BOOTED, True, True))
        observed = self.check.snapshot(BOOTED)
        self.assertEqual(observed["last_probe"], "wrong_host")
        self.assertFalse(observed["new_boot_verified"])
        self.assertFalse(observed["graphical_ready"])
        self.assertFalse(observed["physical_picture_verified"])

    def test_late_boot_graphical_readiness_and_owner_picture_are_distinct(self):
        waiting = self.check.snapshot(ACCEPTED + timedelta(seconds=120))
        self.assertTrue(waiting["initial_wait_elapsed"])
        self.assertFalse(waiting["new_boot_verified"])

        first = BOOTED + timedelta(seconds=3)
        sample = Observation(DESKTOP, NEW_BOOT, first, BOOTED)
        self.check.observe(sample)
        boot = self.check.snapshot(first)
        self.assertTrue(boot["new_boot_verified"])
        self.assertEqual(boot["acceptance_to_boot_seconds"], 128)
        self.assertFalse(boot["graphical_ready"])
        self.assertFalse(boot["physical_picture_verified"])

        graphics = first + timedelta(seconds=8)
        self.check.observe(replace(sample, at=graphics, graphical_ready=True))
        graphical = self.check.snapshot(graphics)
        self.assertTrue(graphical["graphical_ready"])
        self.assertFalse(graphical["physical_picture_verified"])

        picture = graphics + timedelta(seconds=7)
        self.check.observe(replace(sample, at=picture, owner_confirmed_picture=True))
        self.assertTrue(self.check.snapshot(picture)["physical_picture_verified"])

    def test_duplicate_receipt_neither_resets_wait_nor_produces_a_dispatch(self):
        late = ACCEPTED + timedelta(seconds=121)
        before = self.check.snapshot(late)
        self.assertEqual(self.check.reconcile_acceptance(RECEIPT), "duplicate_ignored")
        with self.assertRaises(ValueError):
            self.check.reconcile_acceptance(replace(RECEIPT, at=late))
        self.assertEqual(self.check.snapshot(late), before)
        self.assertTrue(before["initial_wait_elapsed"])

    def test_stale_observation_cannot_erase_milestones_or_claim_a_picture(self):
        first = BOOTED + timedelta(seconds=3)
        self.check.observe(Observation(DESKTOP, NEW_BOOT, first, BOOTED, True))
        self.check.observe(Observation(DESKTOP, NEW_BOOT, BOOTED, BOOTED, False, True))
        latest = self.check.snapshot(first)
        self.assertTrue(latest["graphical_ready"])
        self.assertFalse(latest["physical_picture_verified"])

    def test_report_contains_no_private_boot_machine_or_request_ids(self):
        self.check.observe(Observation(DESKTOP, NEW_BOOT, BOOTED, BOOTED))
        output = json.dumps(self.check.snapshot(BOOTED))
        for identity in (DESKTOP.machine_id, OLD_BOOT, NEW_BOOT, RECEIPT.request_id):
            self.assertNotIn(str(identity), output)

    def test_graphical_readiness_and_picture_do_not_carry_to_a_second_boot(self):
        self.check.observe(Observation(DESKTOP, NEW_BOOT, BOOTED, BOOTED, True, True))
        second = BOOTED + timedelta(minutes=5)
        self.check.observe(Observation(DESKTOP, UUID(int=6), second, second))
        latest = self.check.snapshot(second)
        self.assertTrue(latest["new_boot_verified"])
        self.assertEqual(latest["acceptance_to_boot_seconds"], 128)
        self.assertFalse(latest["graphical_ready"])
        self.assertFalse(latest["physical_picture_verified"])

    def test_changed_boot_id_with_inconsistent_time_does_not_count(self):
        self.check.observe(Observation(DESKTOP, NEW_BOOT, BOOTED, ACCEPTED - timedelta(seconds=1), True, True))
        latest = self.check.snapshot(BOOTED)
        self.assertEqual(latest["last_probe"], "inconsistent_boot_time")
        self.assertFalse(latest["new_boot_verified"])


if __name__ == "__main__":
    unittest.main()
