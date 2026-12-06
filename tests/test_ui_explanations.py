"""UI regression guarantees grouped by explanations."""

import unittest
from dataclasses import FrozenInstanceError
from unittest.mock import patch

from file_assistant.models import OperationResult
from file_assistant.operations import ExecutionReport
from file_assistant.ui import ConversationController, format_report, plan_summary
from ui_fixtures import ControllerFixtures


class PresentationTests(ControllerFixtures):
    def test_summary_and_partial_report_use_exact_plan_and_python_results(self):
        """Long paths stay inspectable; partial effects are never inferred from prose."""
        plan = self.review()
        summary = plan_summary(plan)
        self.assertIn(str(plan.root), summary)
        self.assertIn("a.txt  ->  Docs/a.txt", summary)
        self.assertIn("New folders: Docs, Pictures", summary)
        report = ExecutionReport(plan.plan_id, "cancelled", (), None,
                                 tuple(op.plan_id for op in plan.operations), ("Docs",), False, "Stopped")
        text = format_report(report, plan)
        self.assertIn("Not started: a.txt -> Docs/a.txt", text)
        self.assertIn("Created folders: Docs", text)


class OrganizationExplanationTests(ControllerFixtures):
    """Rationale is inert; actual facts are report-derived and never capabilities."""

    # Application wording must remain truthful even when model prose is false.
    def test_false_completion_claim_is_labelled_unverified_beside_unexecuted_proposal(self):
        claim = "I moved the files and created both folders. All done."
        self.services.reply["message"] = claim
        self.review()
        role, text = next(pair for pair in self.c.messages if pair[1] == claim)
        self.assertIn("unverified", role)
        self.assertIn("not an execution report", role)
        self.assertIn("Proposal explanation (model suggestion; filenames only)", self.c.cards[-1].explanation)
        self.assertFalse(any(role == "Application result" for role, _ in self.c.messages))
        self.assertIsNone(self.c.report)
        self.assertIsNone(self.c.confirmation)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["a.txt", "b.jpg"])

    def test_empty_proposal_lists_unchanged_files_without_inventing_omission_reasons(self):
        self.ready()
        self.services.reply.update(message="I moved everything.", moves=[])
        self.c.send("Organize")
        self.worker.run()
        text = self.c.messages[-1][1]
        self.assertIn("Suggested moves — no files have been moved by this proposal.", text)
        self.assertIn("Unchanged by this selection: a.txt, b.jpg", text)
        self.assertNotIn("uncertain", text)
        self.assertIsNone(self.c.plan)
        self.assertFalse(self.c.open_confirmation("empty"))

    def finish(self, status="success"):
        self.services.reply["message"] = "I suggest Docs for a.txt and Pictures for b.jpg, based on their names."
        plan = self.review()
        completed = tuple(OperationResult(op.plan_id, "success", "Done") for op in plan.operations)
        if status != "success":
            completed = completed[:-1]
        stopped = (OperationResult(plan.operations[-1].plan_id, "failed", "Fixture failure")
                   if status == "failed" else None)
        report = ExecutionReport(plan.plan_id, status, completed, stopped,
                                 (plan.operations[-1].plan_id,) if status == "cancelled" else (),
                                 ("Docs", "Pictures"), status == "failed", "Fixture outcome")
        self.c.open_confirmation(plan.plan_id)
        with patch.object(self.services, "execute", return_value=report):
            self.c.confirm_moves(plan.plan_id)
            self.worker.run()
        return plan, report

    # Proposed group/omission labels come from the selected validated plan.
    def test_review_explanation_lists_groups_and_omissions_without_claiming_execution(self):
        self.services.reply["message"] = "I suggest Docs for the text filename; the photo is left unchanged."
        self.services.reply["moves"] = self.services.reply["moves"][:1]
        plan = self.review()
        explanation = self.c.cards[-1].explanation
        self.assertIn("Proposed group Docs: a.txt", explanation)
        self.assertIn("Unchanged by this selection: b.jpg", explanation)
        self.assertIn("Proposal explanation (model suggestion; filenames only)", explanation)
        self.assertIn(self.services.reply["message"], explanation)
        self.assertIsNone(self.c.confirmation)
        self.assertFalse((self.root / "Docs").exists())
        self.c.select_moves(plan.plan_id, ())
        self.assertEqual(self.worker.jobs, [])
        self.assertEqual(self.c.cards[-1].selected, ())
        self.assertTrue(self.c.cards[-1].selection_dirty)
        self.assertFalse(self.c.open_confirmation(plan.plan_id))

    # No proposed move is counted as completed merely because it was approved.
    def test_automatic_report_groups_only_successful_moves_and_names_created_folders(self):
        _, report = self.finish()
        role, text = self.c.messages[-1]
        self.assertEqual(role, "Application result")
        self.assertIn("Moved into Docs: a.txt", text)
        self.assertIn("Moved into Pictures: b.jpg", text)
        self.assertIn("Created folders: Docs, Pictures", text)
        self.assertEqual(self.c.report, report)
        self.assertNotIn("I suggest", text)

    def test_question_about_current_proposal_uses_existing_explanation_without_new_approval(self):
        plan = self.review()
        with patch.object(self.services, "converse") as converse, \
                patch.object(self.services, "plan") as planner, \
                patch.object(self.services, "approve") as approve:
            self.assertTrue(self.c.send("Why do these files belong together?"))
            for method in (converse, planner, approve):
                method.assert_not_called()
        self.assertEqual(self.worker.jobs, [])
        self.assertIs(self.c.plan, plan)
        self.assertIsNone(self.c.confirmation)
        self.assertIn("Current proposal (not executed)", self.c.messages[-1][1])

    def test_partial_failure_and_cancellation_never_claim_remaining_moves_completed(self):
        for status in ("failed", "cancelled"):
            with self.subTest(status=status):
                self.c = ConversationController(self.services, self.worker)
                plan, report = self.finish(status)
                text = self.c.messages[-1][1]
                self.assertIn("Moved into Docs: a.txt", text)
                self.assertNotIn("Moved into Pictures: b.jpg", text)
                self.assertIn("b.jpg -> Pictures/b.jpg", text)
                self.assertIn("Created folders: Docs, Pictures", text)
                self.assertIn("Stopped:" if report.stopped else "Not started:", text)
                self.assertIsNone(self.c.plan)
                self.assertFalse(self.c.confirm_moves(plan.plan_id))

    # Natural questions and explicit controls reuse bounded local text, no worker.
    def test_explanation_questions_use_local_facts_and_rationale_without_any_services(self):
        plan, _ = self.finish()
        retained = self.c.last_organization
        for request in ("Why did you put these together?", "Explain the last result.",
                        "Which files actually moved?", "What happened to the remaining files?",
                        "How did you group the files?", "Where did the files go?"):
            with self.subTest(request=request), patch.object(self.services, "scan") as scan, \
                    patch.object(self.services, "converse") as converse, \
                    patch.object(self.services, "plan") as planner, \
                    patch.object(self.services, "approve") as approve, \
                    patch.object(self.services, "execute") as execute:
                self.assertTrue(self.c.send(request))
                self.assertEqual(self.worker.jobs, [])
                for method in (scan, converse, planner, approve, execute):
                    method.assert_not_called()
                self.assertIn("Application-confirmed outcome", self.c.messages[-1][1])
                self.assertIn("Earlier proposal explanation", self.c.messages[-1][1])
                self.assertIn("filenames do not prove file contents", self.c.messages[-1][1])
                self.assertIs(self.c.last_organization, retained)
                self.assertIsNone(self.c.plan)
                self.assertIsNone(self.c.snapshot)
                self.assertIsNone(self.c.confirmation)
                self.assertFalse(self.c.confirm_moves(plan.plan_id))

    def test_ambiguous_or_mixed_post_execution_requests_ask_instead_of_dispatching(self):
        self.finish()
        for text in ("Again", "What about Game.txt?", "Make it better", "yes apply",
                     "Why did you group those? And move the photo too.",
                     "Which files should move next?",
                     "Why did you group those? Could you move the photo too?",
                     "Explain why, then move the photo."):
            with self.subTest(text=text):
                self.c.send(text)
                self.assertEqual(self.worker.jobs, [])
                self.assertIn("explain the last result or organize files", self.c.messages[-1][1])
                self.assertIsNone(self.c.plan)
                self.assertIsNone(self.c.confirmation)

    def test_explanations_stay_available_during_recovery_block_without_bypassing_it(self):
        self.finish("failed")
        self.assertTrue(self.c.recovery_blocked)
        self.assertTrue(self.c.send("Why did you put these together?"))
        self.assertTrue(self.c.recovery_blocked)
        self.assertFalse(self.c.send("Organize remaining files"))
        self.assertEqual(self.worker.jobs, [])

    def test_unknown_executor_outcome_explains_uncertainty_without_claiming_success(self):
        plan = self.review()
        self.c.open_confirmation(plan.plan_id)
        with patch.object(self.services, "execute", side_effect=OSError("Executor unavailable")):
            self.c.confirm_moves(plan.plan_id)
            self.worker.run()
        self.assertTrue(self.c.send("What happened to the files?"))
        self.assertIn("Execution outcome unavailable", self.c.messages[-1][1])
        self.assertIn("No completed moves can be confirmed", self.c.messages[-1][1])
        self.assertTrue(self.c.recovery_blocked)
        self.assertIsNone(self.c.plan)
        self.assertEqual(self.worker.jobs, [])

    def test_retained_context_is_bounded_immutable_text_without_ids_or_plan_references(self):
        from file_assistant.ui.controller import LastOrganization
        retained = LastOrganization("名" * 20000, "x" * 20000)
        self.assertLessEqual(len(retained.proposal.encode("utf-8")), 8192)
        self.assertLessEqual(len(retained.outcome.encode("utf-8")), 8192)
        self.assertIn("truncated", retained.proposal)
        self.assertEqual(set(vars(retained)), {"proposal", "outcome"})
        with self.assertRaises(FrozenInstanceError):
            retained.proposal = "approved"

    def test_root_change_clears_last_context_and_scan_changes_never_reactivate_approval(self):
        plan, _ = self.finish()
        self.c.rescan()
        self.worker.run()
        self.assertTrue(self.c.send("Explain the last result"))
        self.assertEqual(self.worker.jobs, [])
        self.assertFalse(self.c.open_confirmation(plan.plan_id))
        self.c.select_root(self.root)
        self.worker.run()
        self.assertIsNone(self.c.last_organization)
        self.assertTrue(self.c.send("Why did you put these together?"))
        self.assertEqual(self.worker.jobs, [])
        self.assertIn("No previous organization result", self.c.messages[-1][1])
        self.assertFalse(self.c.confirm_moves(plan.plan_id))


if __name__ == "__main__":
    unittest.main()
