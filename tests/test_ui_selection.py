"""Draft checkboxes and deferred validation, grouped by controller action."""

from unittest.mock import patch
from ui_fixtures import ControllerFixtures


class DraftSelectionTests(ControllerFixtures):
    # select_moves(): instant local edits, no worker, no approval or inference.
    def test_multiple_changes_remain_local_and_only_final_subset_is_validated(self):
        plan = self.review()
        self.c.open_confirmation(plan.plan_id)
        with (
            patch.object(self.services, "plan", wraps=self.services.plan) as planner,
            patch.object(self.services, "converse") as model,
            patch.object(self.services, "approve", wraps=self.services.approve) as approve,
            patch.object(self.services, "execute") as execute,
        ):
            for selected in (("f1",), (), ("f2",), ("f1",)):
                self.assertTrue(self.c.select_moves(plan.plan_id, selected))
                self.assertEqual(self.c.cards[-1].selected, selected)
                self.assertIsNone(self.c.confirmation)
                self.assertFalse(self.c.busy)
                self.assertEqual(self.worker.jobs, [])
                self.assertFalse(self.c.confirm_moves(plan.plan_id))
            planner.assert_not_called()
            self.assertTrue(self.c.open_confirmation(plan.plan_id))
            self.assertIsNone(self.c.confirmation)
            self.assertFalse(self.c.open_confirmation(plan.plan_id))
            self.worker.run()
            planner.assert_called_once()
            self.assertEqual(planner.call_args.kwargs["selected_file_ids"], ("f1",))
            self.assertIs(self.c.confirmation, self.c.plan)
            self.assertNotEqual(self.c.plan.plan_id, plan.plan_id)
            self.assertEqual([op.request.destination for op in self.c.plan.operations], ["Docs", "Docs/a.txt"])
            self.assertFalse(self.c.confirm_moves(plan.plan_id))
            model.assert_not_called()
            approve.assert_not_called()
            execute.assert_not_called()
        self.assertFalse((self.root / "Docs").exists())

    def test_empty_selection_cannot_confirm_but_can_be_reselected(self):
        plan = self.review()
        self.c.select_moves(plan.plan_id, ())
        self.assertFalse(self.c.open_confirmation(plan.plan_id))
        self.assertEqual(self.worker.jobs, [])
        self.c.select_moves(plan.plan_id, ("f2",))
        self.assertTrue(self.c.open_confirmation(plan.plan_id))
        self.worker.run()
        self.assertEqual([op.request.source for op in self.c.confirmation.operations if op.request.action == "move"], ["b.jpg"])

    def test_unknown_or_duplicate_ids_do_not_replace_valid_selection(self):
        plan = self.review()
        for selected in (("missing",), ("f1", "f1"), ([],)):
            self.assertFalse(self.c.select_moves(plan.plan_id, selected))
        self.assertEqual(self.c.cards[-1].selected, ("f1", "f2"))
        self.assertEqual(self.worker.jobs, [])


class DeferredValidationTests(ControllerFixtures):
    # open_confirmation(): fresh validation must finish before explicit approval.
    def test_source_change_after_local_selection_blocks_confirmation(self):
        plan = self.review()
        self.c.select_moves(plan.plan_id, ("f1",))
        (self.root / "a.txt").write_bytes(b"changed disposable fixture")
        self.c.open_confirmation(plan.plan_id)
        self.worker.run()
        self.assertEqual(self.c.state, "blocked")
        self.assertIsNone(self.c.plan)
        self.assertIsNone(self.c.confirmation)

    def test_cancelled_validation_cannot_reopen_confirmation(self):
        plan = self.review()
        self.c.select_moves(plan.plan_id, ("f1",))
        self.c.open_confirmation(plan.plan_id)
        self.worker.compute()
        self.c.cancel()
        self.worker.deliver()
        self.assertIsNone(self.c.confirmation)
        self.assertIsNone(self.c.plan)
        self.assertFalse(self.c.confirm_moves(plan.plan_id))
