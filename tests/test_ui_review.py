"""UI regression guarantees grouped by review."""

import unittest
from unittest.mock import patch

from ui_fixtures import ControllerFixtures


class ReviewTests(ControllerFixtures):
    """Review identity and explicit app controls are the approval boundary."""

    def test_subset_rebuild_removes_folders_and_invalidates_old_confirmation(self):
        old = self.review()
        self.c.open_confirmation(old.plan_id)
        self.c.select_moves(old.plan_id, ("f1",))
        self.assertIsNone(self.c.confirmation)
        self.assertFalse(self.c.busy)
        self.assertEqual(self.worker.jobs, [])
        self.c.open_confirmation(old.plan_id)
        self.assertIsNone(self.c.plan)  # metadata planning is off the UI thread
        self.worker.run()
        new = self.c.plan
        self.assertNotEqual(new.plan_id, old.plan_id)
        self.assertEqual([op.request.destination for op in new.operations], ["Docs", "Docs/a.txt"])
        self.assertFalse(self.c.confirm_moves(old.plan_id))
        self.assertFalse((self.root / "Docs").exists())

    def test_empty_subset_cannot_open_confirmation(self):
        plan = self.review()
        self.c.select_moves(plan.plan_id, ())
        self.assertEqual(self.worker.jobs, [])
        self.assertEqual(self.c.cards[-1].selected, ())
        self.assertFalse(self.c.open_confirmation(self.c.plan.plan_id))

    # Subset edits keep one active review location, but never keep its approval.
    def test_subset_updates_the_same_review_card_with_fresh_plan_and_unchanged_summary(self):
        plan = self.review()
        card = self.c.cards[-1]
        timeline_length = len(self.c.timeline)
        self.c.open_confirmation(plan.plan_id)
        self.c.select_moves(plan.plan_id, ("f1",))
        self.assertIsNone(self.c.confirmation)
        self.c.open_confirmation(plan.plan_id)
        self.worker.run()
        self.assertEqual(len(self.c.cards), 1)
        self.assertEqual(len(self.c.timeline), timeline_length)
        self.assertIs(self.c.cards[-1], card)
        self.assertIs(card.plan, self.c.plan)
        self.assertNotEqual(card.plan.plan_id, plan.plan_id)
        self.assertIn("Unchanged by this selection: b.jpg", card.explanation)
        self.assertFalse(self.c.open_confirmation(plan.plan_id))
        self.assertFalse(self.c.confirm_moves(plan.plan_id))

    def test_failed_subset_rebuild_blocks_entire_review_and_discards_confirmation(self):
        plan = self.review()
        self.c.open_confirmation(plan.plan_id)
        with patch.object(self.services, "plan", side_effect=ValueError("Source changed since scan.")):
            self.c.select_moves(plan.plan_id, ("f1",))
            self.c.open_confirmation(plan.plan_id)
            self.worker.run()
        self.assertIsNone(self.c.plan)
        self.assertIsNone(self.c.confirmation)
        self.assertEqual(self.c.cards[-1].status, "Superseded")
        self.assertIn("global", self.c.messages[-1][1])
        self.assertIn("Inspect / rescan", self.c.messages[-1][1])
        self.assertFalse(self.c.confirm_moves(plan.plan_id))

    def test_late_subset_plan_after_rescan_cannot_restore_review_or_confirmation(self):
        plan = self.review()
        card = self.c.cards[-1]
        self.c.open_confirmation(plan.plan_id)
        self.c.select_moves(plan.plan_id, ("f1",))
        self.c.open_confirmation(plan.plan_id)
        self.worker.compute()
        self.c.rescan()
        self.worker.deliver()
        self.worker.run()
        self.assertIsNone(self.c.plan)
        self.assertIsNone(self.c.confirmation)
        self.assertEqual(card.status, "Superseded")
        self.assertFalse(self.c.open_confirmation(plan.plan_id))

    def test_root_scan_and_model_changes_invalidate_existing_confirmation(self):
        for action in (lambda: self.c.select_root(self.root), self.c.rescan,
                       lambda: self.c.select_model("other:local")):
            plan = self.review()
            self.c.open_confirmation(plan.plan_id)
            action()
            self.assertIsNone(self.c.confirmation)
            self.assertFalse(self.c.confirm_moves(plan.plan_id))
            while self.worker.jobs:
                self.worker.run()

    def test_execution_exception_retains_uncertainty_and_requires_inspection(self):
        """An unexpected executor failure never leaves a reusable review/context."""
        plan = self.review()
        self.c.open_confirmation(plan.plan_id)
        with patch.object(self.services, "execute", side_effect=OSError("Worker failed")):
            self.c.confirm_moves(plan.plan_id)
            self.worker.run()
        self.assertTrue(self.c.recovery_blocked)
        self.assertIsNone(self.c.plan)
        self.assertIsNone(self.c.snapshot)
        self.assertEqual(self.c.history, [])
        self.assertFalse(self.c.send("Retry"))

    def test_only_confirm_current_summary_approves_once_and_freezes_context(self):
        plan = self.review()
        self.assertFalse(self.c.confirm_moves(plan.plan_id))
        self.assertTrue(self.c.open_confirmation(plan.plan_id))
        self.assertIs(self.c.confirmation, plan)
        self.assertFalse((self.root / "Docs").exists())
        with patch.object(self.services, "approve", wraps=self.services.approve) as approve:
            self.assertTrue(self.c.confirm_moves(plan.plan_id))
            self.assertFalse(self.c.confirm_moves(plan.plan_id))
            self.assertFalse(self.c.select_root(self.area))
            self.assertFalse(self.c.rescan())
            self.assertFalse(self.c.select_model("other"))
            self.assertFalse(self.c.send("Change it"))
            approve.assert_called_once_with(plan, workspace=self.root.resolve(),
                                            scan_id=plan.scan_id, confirmed=True)
        self.c.cancel()
        self.worker.run()
        _, root, executed, args = self.services.calls[-1]
        self.assertIs(executed, plan)
        self.assertEqual((root, args["scan_id"]), (self.root.resolve(), plan.scan_id))
        self.assertTrue(args["cancel_event"].is_set())
        self.assertEqual(self.c.state, "finished")
        self.assertEqual(self.c.report.not_started, tuple(op.plan_id for op in plan.operations))
        self.assertIsNone(self.c.snapshot)
        self.assertEqual(self.c.history, [])

    def test_cancel_confirmation_and_typed_approval_never_execute(self):
        plan = self.review()
        self.c.open_confirmation(plan.plan_id)
        self.c.cancel_confirmation()
        self.assertFalse(self.c.confirm_moves(plan.plan_id))
        for text in ("yes", "apply", "go ahead"):
            self.c.send(text)
            if self.worker.jobs:
                self.worker.run()
        self.assertFalse(any(call[0] == "execute" for call in self.services.calls))
        self.assertFalse((self.root / "Docs").exists())


if __name__ == "__main__":
    unittest.main()
