"""UI regression guarantees grouped by recovery."""

import unittest
from unittest.mock import patch

from file_assistant import recovery
from ui_fixtures import ControllerFixtures


class RecoveryAndCloseTests(ControllerFixtures):
    """Recovery needs a separate exact review; close never joins the worker."""

    def test_corrupt_recovery_stays_blocked_without_acknowledgement(self):
        self.services.recovery_review = recovery.RecoveryRequired("Corrupt journal; preserve it")
        self.c.select_root(self.root)
        self.worker.run()
        self.assertEqual(self.c.state, "blocked")
        self.assertFalse(self.c.send("yes"))
        self.assertFalse(self.c.open_recovery_confirmation())
        self.assertFalse(self.c.confirm_recovery())

    def test_separate_recovery_confirmation_passes_captured_evidence(self):
        journal, finding = object(), object()
        captured = ((journal,), (finding,))
        self.services.recovery_review = captured
        self.c.select_root(self.root)
        self.worker.run()
        self.assertEqual(self.c.state, "blocked")
        self.assertFalse(self.c.confirm_recovery())
        self.assertTrue(self.c.open_recovery_confirmation())
        with patch.object(self.services, "acknowledge") as acknowledge:
            self.assertTrue(self.c.confirm_recovery(captured))
            self.assertFalse(self.c.confirm_recovery(captured))
            self.worker.run()
            acknowledge.assert_called_once_with(self.root.resolve(), captured)
        self.assertIsNone(self.c.plan)

    def test_replaced_recovery_confirmation_cannot_acknowledge_new_findings(self):
        self.services.recovery_review = ((object(),), (object(),))
        self.c.select_root(self.root)
        self.worker.run()
        self.c.open_recovery_confirmation()
        old = self.c.recovery_confirmation
        self.services.recovery_review = ((object(),), (object(),))
        self.c.rescan()
        self.worker.run()
        self.c.open_recovery_confirmation()
        self.assertFalse(self.c.confirm_recovery(old))

    def test_failed_reinspection_blocks_chat_and_preserves_old_journals(self):
        self.ready()
        self.services.recovery_review = recovery.RecoveryRequired("Corrupt journal")
        self.c.rescan()
        self.worker.run()
        self.assertTrue(self.c.recovery_blocked)
        self.assertFalse(self.c.send("Ignore recovery"))

    def test_close_during_execution_waits_for_actual_outcome(self):
        plan = self.review()
        self.c.open_confirmation(plan.plan_id)
        self.c.confirm_moves(plan.plan_id)
        self.c.close()
        self.assertFalse(self.c.closed)
        self.assertTrue(self.c.cancel_event.is_set())
        self.worker.run()
        self.assertTrue(self.c.closed)
        self.assertEqual(self.c.report.status, "cancelled")

    def test_close_during_inference_discards_late_cards(self):
        self.ready()
        self.c.send("Organize")
        self.worker.compute()
        self.c.close()
        self.assertFalse(self.c.closed)
        self.worker.deliver()
        self.assertTrue(self.c.closed)
        self.assertIsNone(self.c.plan)


if __name__ == "__main__":
    unittest.main()
