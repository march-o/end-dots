from dataclasses import replace
import unittest
from uuid import UUID

from lock_confirmation import LockConfirmation, Receipt, Session


REQUEST = UUID(int=1)
SESSION = Session(UUID(int=2), 1000, "seat0", "7", "instance", 100, 20)


class LockConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.lock = LockConfirmation(REQUEST, SESSION, 10, 30, initially_locked=False)

    def test_receipt_is_not_compositor_or_prompt_evidence(self):
        self.assertTrue(self.lock.record_dispatch(SESSION, 14))
        self.assertTrue(self.lock.record_receipt(Receipt(REQUEST, "locked")))
        self.assertEqual(self.lock.snapshot(30), {
            "route_outcome": "locked", "compositor_lock": "timed_out", "prompt": "unobserved",
        })

    def test_native_lock_without_output_or_prompt(self):
        self.assertTrue(self.lock.record_dispatch(SESSION, 14))
        self.assertTrue(self.lock.observe_lock_event(SESSION, SESSION, 15, initial=False))
        self.assertTrue(self.lock.record_receipt(Receipt(REQUEST, "accepted")))
        self.assertEqual(self.lock.snapshot(30), {
            "route_outcome": "accepted", "compositor_lock": "locked", "prompt": "unobserved",
        })

    def test_no_observer_output_cannot_arm_confirmation(self):
        lock = LockConfirmation(REQUEST, SESSION, 10, 30, initially_locked=None)
        self.assertFalse(lock.record_dispatch(SESSION, 14))
        self.assertTrue(lock.record_receipt(Receipt(REQUEST, "accepted")))
        self.assertFalse(lock.observe_lock_event(SESSION, SESSION, 15, initial=False))
        self.assertEqual(lock.snapshot(30), {
            "route_outcome": "accepted", "compositor_lock": "unavailable", "prompt": "unobserved",
        })

    def test_usable_prompt_requires_matching_owner_observation(self):
        self.lock.record_dispatch(SESSION, 14)
        self.lock.observe_lock_event(SESSION, SESSION, 15, initial=False)
        self.assertFalse(self.lock.observe_prompt(UUID(int=3), SESSION, 16, usable=True))
        self.assertFalse(self.lock.observe_prompt(REQUEST, SESSION, 14, usable=True))
        self.assertTrue(self.lock.observe_prompt(REQUEST, SESSION, 16, usable=True))
        self.assertFalse(self.lock.observe_prompt(REQUEST, SESSION, 17, usable=False))
        self.assertEqual(self.lock.snapshot(17)["prompt"], "owner_verified_usable")

    def test_already_locked_initial_state_cannot_be_a_new_transition(self):
        lock = LockConfirmation(REQUEST, SESSION, 10, 30, initially_locked=True)
        self.assertFalse(lock.record_dispatch(SESSION, 14))
        self.assertFalse(lock.observe_lock_event(SESSION, SESSION, 15, initial=True))
        self.assertFalse(lock.observe_lock_event(SESSION, SESSION, 16, initial=False))
        self.assertEqual(lock.snapshot(16)["compositor_lock"], "already_locked")
        self.assertEqual(lock.snapshot(16)["prompt"], "unobserved")

    def test_initial_event_and_event_before_dispatch_do_not_confirm_lock(self):
        self.assertFalse(self.lock.observe_lock_event(SESSION, SESSION, 12, initial=False))
        self.lock.record_dispatch(SESSION, 14)
        self.assertFalse(self.lock.observe_lock_event(SESSION, SESSION, 13, initial=False))
        self.assertFalse(self.lock.observe_lock_event(SESSION, SESSION, 15, initial=True))
        self.assertFalse(self.lock.observe_lock_event(SESSION, SESSION, 30, initial=False))
        self.assertEqual(self.lock.snapshot(30)["compositor_lock"], "timed_out")

    def test_wrong_observer_and_changed_active_session(self):
        self.lock.record_dispatch(SESSION, 14)
        self.assertFalse(self.lock.observe_lock_event(replace(SESSION, uid=1001), SESSION, 15, initial=False))
        changed = replace(SESSION, compositor_started=SESSION.compositor_started + 1)
        self.assertFalse(self.lock.observe_lock_event(SESSION, changed, 16, initial=False))
        self.assertFalse(self.lock.observe_lock_event(SESSION, SESSION, 17, initial=False))
        self.assertFalse(self.lock.observe_prompt(REQUEST, SESSION, 18, usable=True))
        self.assertEqual(self.lock.snapshot(18)["compositor_lock"], "session_changed")

    def test_replay_dedup_never_dispatches_again_or_extends_deadline(self):
        self.assertTrue(self.lock.record_dispatch(SESSION, 14))
        self.assertFalse(self.lock.record_dispatch(SESSION, 15))
        self.assertTrue(self.lock.record_receipt(Receipt(REQUEST, "uncertain")))
        self.assertFalse(self.lock.record_receipt(Receipt(REQUEST, "accepted", replayed=True)))
        self.assertFalse(self.lock.record_receipt(Receipt(REQUEST, "accepted")))
        self.assertEqual(self.lock.snapshot(30)["route_outcome"], "uncertain")
        self.assertEqual(self.lock.snapshot(30)["compositor_lock"], "timed_out")

    def test_lost_receipt_can_coexist_with_exact_native_confirmation(self):
        self.lock.record_dispatch(SESSION, 14)
        self.assertFalse(self.lock.record_receipt(Receipt(REQUEST, "accepted", replayed=True)))
        self.assertTrue(self.lock.observe_lock_event(SESSION, SESSION, 15, initial=False))
        self.assertIsNone(self.lock.snapshot(16)["route_outcome"])

    def test_owner_can_report_unusable_after_native_lock(self):
        self.lock.record_dispatch(SESSION, 14)
        self.lock.observe_lock_event(SESSION, SESSION, 15, initial=False)
        self.assertTrue(self.lock.observe_prompt(REQUEST, SESSION, 16, usable=False))
        self.assertEqual(self.lock.snapshot(16)["prompt"], "owner_observed_unusable")
