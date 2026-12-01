"""UI regression guarantees grouped by conversation."""

import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from file_assistant.models import ScanResult
from file_assistant.operations import scan_files
from ui_fixtures import ControllerFixtures


class ConversationTests(ControllerFixtures):
    """Only complete current-scan replies can produce actionable reviews."""

    def test_folder_is_required_but_the_requested_default_model_is_already_active(self):
        """Choosing a folder enables requests without a separate model-selection step."""
        self.assertEqual(self.c.model, "qwen3.5:9b")
        self.assertFalse(self.c.send("Organize"))
        self.assertEqual(self.c.draft, "Organize")
        self.assertEqual(self.worker.jobs, [])
        self.c.select_root(self.root)
        self.worker.run()
        self.assertEqual(self.services.calls, [])
        self.assertTrue(self.c.send("Organize"))
        self.worker.run()
        self.assertEqual(self.services.calls[-1][2], "qwen3.5:9b")
        self.assertFalse((self.root / "Docs").exists())

    def test_an_empty_optional_model_override_still_cannot_start_inference(self):
        self.ready()
        self.c.select_model("")
        self.assertFalse(self.c.send("Organize"))
        self.assertEqual(self.worker.jobs, [])
        self.assertEqual(self.services.calls, [])

    def test_invalid_or_state_overlapping_folder_grants_no_root(self):
        """Picker errors never expand scope or authorize an unsafe root."""
        for root in (self.area / "missing", self.area):
            self.c.select_root(root)
            self.worker.run()
            self.assertEqual(self.c.state, "blocked")
            self.assertIsNone(self.c.root)
            self.assertIsNone(self.c.plan)

    def test_clarification_followup_uses_exact_scan_history_and_model(self):
        self.ready()
        question = {"kind": "clarification", "message": "Which grouping?", "moves": []}
        self.services.reply = question
        self.c.send("Organize")
        self.worker.run()
        self.assertEqual(self.c.state, "clarification")
        self.assertIsNone(self.c.plan)
        scan = self.c.snapshot
        self.services.reply = {"kind": "proposal", "message": "Use Docs", "moves": [
            {"file_id": "f1", "destination_folder": "Docs"}]}
        self.c.send("By type")
        self.worker.run()
        self.assertIs(self.c.snapshot, scan)
        self.assertEqual(self.c.plan.scan_id, scan.scan_id)
        manifest, request, model, history = self.services.calls[-1]
        self.assertEqual((manifest, request, model), (scan.manifest(), "By type", "fixture:local"))
        self.assertEqual(history, ({"request": "Organize", "reply": question},))

    def test_followup_invalidates_confirmation_even_on_model_failure(self):
        plan = self.review()
        self.c.open_confirmation(plan.plan_id)
        self.services.failure = OSError("Ollama unavailable")
        self.c.send("Use Finance instead")
        self.assertIsNone(self.c.plan)
        self.assertIsNone(self.c.confirmation)
        self.worker.run()
        self.assertEqual(self.c.state, "blocked")
        self.assertFalse(self.c.confirm_moves(plan.plan_id))
        self.assertEqual(self.c.cards[0].status, "Superseded")

    def test_invalid_and_empty_replies_enable_no_execution(self):
        self.ready()
        for reply in ({"kind": "proposal", "message": "Nothing", "moves": []},
                      {"kind": "clarification", "message": "Bad", "moves": [
                          {"file_id": "f1", "destination_folder": "Docs"}]},
                      {"kind": "proposal", "message": "Bad", "moves": [], "approved": True}):
            self.services.reply = reply
            self.c.send("Organize")
            self.worker.run()
            self.assertIsNone(self.c.plan)
            self.assertFalse(self.c.open_confirmation("old"))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["a.txt", "b.jpg"])

    def test_context_is_bounded_without_truncating_prior_preferences(self):
        self.ready()
        self.services.reply = {"kind": "clarification", "message": "How?", "moves": []}
        for _ in range(8):
            self.assertTrue(self.c.send("Keep original preferences"))
            self.worker.run()
        before = tuple(self.c.history)
        self.assertFalse(self.c.send("Another request"))
        self.assertEqual(tuple(self.c.history), before)
        self.assertFalse(self.c.send("x" * 2001))
        self.assertEqual(len(self.services.calls), 8)

    def test_context_byte_budget_rejects_without_dispatch(self):
        self.ready()
        self.services.reply = {"kind": "clarification", "message": "q" * 4000, "moves": []}
        for _ in range(3):
            self.c.send("x" * 1000)
            self.worker.run()
        before = tuple(self.c.history)
        self.assertFalse(self.c.send("x" * 2000))
        self.assertEqual(tuple(self.c.history), before)

    def test_oversize_completed_exchange_is_rejected_without_losing_history(self):
        """Receiving a reply cannot grow stored context past the same byte bound."""
        self.ready()
        self.services.reply = {"kind": "clarification", "message": "q" * 4000, "moves": []}
        for _ in range(3):
            self.c.send("x" * 1000)
            self.worker.run()
        before = json.loads(json.dumps(self.c.history))
        self.assertTrue(self.c.send("Short follow-up"))
        self.worker.run()
        self.assertEqual(self.c.state, "blocked")
        self.assertEqual(self.c.history, before)
        self.assertIsNone(self.c.plan)
        self.assertEqual(len(before), 3)

    def test_cancel_late_reply_keeps_sole_worker_occupied(self):
        self.ready()
        self.c.send("Organize")
        self.worker.compute()  # A valid old plan exists but has not reached the UI.
        self.c.cancel()
        self.assertTrue(self.c.busy)
        self.assertFalse(self.c.send("Replace"))
        self.worker.deliver()
        self.assertFalse(self.c.busy)
        self.assertIsNone(self.c.plan)
        self.assertEqual(self.c.history, [])

    def test_late_error_after_replacement_does_not_override_new_state(self):
        """Stale failures are discarded just like stale successful proposals."""
        self.ready()
        self.c.send("Old")
        self.services.failure = OSError("Late failure")
        self.worker.compute()
        self.c.rescan()
        self.worker.deliver()
        self.worker.run()
        self.assertEqual(self.c.state, "ready")
        self.assertFalse(any("Late failure" in text for _, text in self.c.messages))

    def test_root_or_scan_change_discards_late_reply_and_old_history(self):
        for action in ("root", "scan"):
            with self.subTest(action=action):
                self.ready()
                self.c.send("Old request")
                self.worker.compute()
                if action == "root":
                    other = self.area / "other"
                    other.mkdir(exist_ok=True)
                    self.c.select_root(other)
                else:
                    self.c.rescan()
                self.worker.deliver()  # old plan cannot reappear before replacement work
                self.assertIsNone(self.c.plan)
                self.assertEqual(self.c.history, [])
                self.worker.run()
                self.assertIsNone(self.c.plan)


class EmptyScanTests(ControllerFixtures):
    """Successful empty scans skip inference; incomplete evidence always blocks."""

    def test_complete_empty_scan_makes_no_model_or_plan_call(self):
        self.ready()
        snapshot = replace(scan_files(self.root), files=())
        with patch.object(self.services, "scan", return_value=snapshot), \
                patch.object(self.services, "converse") as converse, \
                patch.object(self.services, "plan") as planner:
            self.assertTrue(self.c.send("Organize remaining files"))
            self.worker.run()
        converse.assert_not_called()
        planner.assert_not_called()
        self.assertEqual(self.c.messages[-1], ("Application", "No files available to organize."))
        self.assertEqual(self.c.state, "ready")
        self.assertEqual(self.c.history, [])
        self.assertIsNone(self.c.plan)

    def test_failed_or_cancelled_empty_scan_is_never_reported_as_empty_success(self):
        self.ready()
        scanned = scan_files(self.root)
        for result in (ScanResult((), ("Unreadable directory",), False), ScanResult((), (), True)):
            snapshot = replace(scanned, files=(), result=result)
            with self.subTest(result=result), patch.object(self.services, "scan", return_value=snapshot), \
                    patch.object(self.services, "converse") as converse:
                self.c.send("Organize")
                self.worker.run()
                self.assertEqual(self.c.state, "blocked")
                self.assertNotIn("No files available to organize.", self.c.messages[-1][1])
                converse.assert_not_called()
                self.assertIsNone(self.c.plan)

    def test_scan_exception_blocks_without_inferring_empty_success(self):
        self.ready()
        with patch.object(self.services, "scan", side_effect=OSError("Cannot enumerate")), \
                patch.object(self.services, "converse") as converse:
            self.c.send("Organize files")
            self.worker.run()
        converse.assert_not_called()
        self.assertEqual(self.c.state, "blocked")
        self.assertIn("Cannot enumerate", self.c.messages[-1][1])
        self.assertIsNone(self.c.plan)


if __name__ == "__main__":
    unittest.main()
