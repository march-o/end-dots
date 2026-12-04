"""Deterministic observer traces. Inputs and outputs are fixture records."""
import unittest

from observer_fixture import CycleEvent, OutputPowerObserver


class ObserverFixture(unittest.TestCase):
    def test_complete_cycle_wakes_once_and_fences_old_observations(self):
        observer = OutputPowerObserver()
        self.assertIsNone(observer.topology(1, ["DP-1", "HEADLESS-1"], complete=True))
        self.assertIsNone(observer.mode(1, "DP-1", "off"))
        self.assertIsNone(observer.mode(1, "HEADLESS-1", "on"))
        self.assertEqual(observer.mode(1, "HEADLESS-1", "off"), CycleEvent("confirmed_off", 1))
        self.assertIsNone(observer.mode(1, "DP-1", "off"))
        self.assertEqual(observer.mode(1, "DP-1", "on"), CycleEvent("wake_or_cancel", 1))
        self.assertIsNone(observer.mode(1, "DP-1", "off"))
        self.assertIsNone(observer.cancel(1))

        self.assertIsNone(observer.topology(2, ["DP-1", "HEADLESS-1"], complete=True))
        self.assertIsNone(observer.mode(1, "HEADLESS-1", "off"))
        self.assertIsNone(observer.mode(2, "DP-1", "off"))
        self.assertEqual(observer.mode(2, "HEADLESS-1", "off"), CycleEvent("confirmed_off", 2))

    def test_hotplug_and_observer_failure_cancel_pending_generations(self):
        observer = OutputPowerObserver()
        observer.topology(4, ["DP-1", "DP-2"], complete=True)
        observer.mode(4, "DP-1", "off")
        self.assertEqual(observer.topology(5, ["DP-1"], complete=False), CycleEvent("wake_or_cancel", 1))
        self.assertIsNone(observer.mode(4, "DP-2", "off"))
        self.assertIsNone(observer.mode(5, "DP-1", "off"))
        observer.topology(6, ["DP-1"], complete=True)
        self.assertEqual(observer.mode(6, "DP-1", "unknown"), CycleEvent("wake_or_cancel", 2))
        self.assertIsNone(observer.mode(6, "DP-1", "off"))
        observer.topology(7, ["DP-2"], complete=True)
        self.assertEqual(observer.mode(7, "DP-2", "off"), CycleEvent("confirmed_off", 3))
        self.assertEqual(observer.cancel(7), CycleEvent("wake_or_cancel", 3))

    def test_empty_ambiguous_and_unknown_member_cannot_confirm(self):
        observer = OutputPowerObserver()
        self.assertIsNone(observer.topology(1, [], complete=True))
        self.assertIsNone(observer.topology(2, ["DP-1", "DP-1"], complete=True))
        self.assertIsNone(observer.mode(2, "DP-1", "off"))
        self.assertIsNone(observer.topology(3, ["DP-1"], complete=True))
        self.assertEqual(observer.mode(3, "DP-2", "off"), CycleEvent("wake_or_cancel", 1))
        self.assertIsNone(observer.mode(3, "DP-1", "off"))


if __name__ == "__main__":
    unittest.main()
