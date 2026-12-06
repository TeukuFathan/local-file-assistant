"""UI regression guarantees grouped by integration."""

import json
import unittest
from unittest.mock import patch

from file_assistant import recovery
from file_assistant.operations import build_organization_plan, scan_files
from file_assistant.ui import ConversationController, Services
from ui_fixtures import ControllerFixtures
from test_ollama_client import connections


class ServiceIntegrationTests(ControllerFixtures):
    def test_nested_fake_http_review_subset_fresh_confirmation_and_execution(self):
        self.c = ConversationController(Services(self.area / "state"), self.worker)
        self.ready()
        reply = {"kind": "proposal", "message": "I suggest these project folders.", "moves": [
            {"file_id": "f1", "destination_folder": "Projects/Samurai/Sources"},
            {"file_id": "f2", "destination_folder": "Projects/Samurai/Exports"}]}
        with patch("file_assistant.ollama_client.HTTPConnection", side_effect=connections(json.dumps(reply))):
            self.c.send("Organize the project")
            self.worker.run()
        plan = self.c.plan
        self.assertIsNotNone(plan)
        self.c.open_confirmation(plan.plan_id)
        self.c.select_moves(plan.plan_id, ("f1",))
        self.assertIsNone(self.c.confirmation)
        self.c.open_confirmation(plan.plan_id)
        self.worker.run()
        subset = self.c.plan
        self.c.cancel_confirmation()
        self.assertFalse(self.c.confirm_moves(plan.plan_id))
        self.assertFalse(self.c.confirm_moves(subset.plan_id))
        self.assertFalse((self.root / "Projects").exists())
        self.assertEqual([op.request.destination for op in subset.operations], [
            "Projects", "Projects/Samurai", "Projects/Samurai/Sources", "Projects/Samurai/Sources/a.txt"])
        self.c.open_confirmation(subset.plan_id)
        self.c.confirm_moves(subset.plan_id)
        self.assertFalse(self.c.confirm_moves(subset.plan_id))
        self.worker.run()
        self.assertEqual(self.c.report.status, "success", self.c.report.message)
        self.assertEqual((self.root / "Projects/Samurai/Sources/a.txt").read_bytes(), b"alpha")
        self.assertEqual((self.root / "b.jpg").read_bytes(), b"beta")
        self.assertFalse((self.root / "Projects/Samurai/Exports").exists())

    # Fake HTTP responses traverse the real client/parser/planner/UI boundary.
    def test_false_completion_prose_and_rejected_destination_never_establish_execution(self):
        for folder in ("Docs", "../escape"):
            with self.subTest(folder=folder):
                self.c = ConversationController(Services(self.area / "state"), self.worker)
                self.ready()
                reply = {"kind": "proposal", "message": "I moved a.txt. Done.", "moves": [
                    {"file_id": "f1", "destination_folder": folder}]}
                with patch("file_assistant.ollama_client.HTTPConnection", side_effect=connections(json.dumps(reply))):
                    self.c.send("Organize")
                    self.worker.run()
                self.assertIsNone(self.c.report)
                self.assertIsNone(self.c.confirmation)
                self.assertFalse(any(role == "Application result" for role, _ in self.c.messages))
                if folder == "Docs":
                    self.assertIsNotNone(self.c.plan)
                    self.assertTrue(any("unverified" in role and text == reply["message"]
                                        for role, text in self.c.messages))
                else:
                    self.assertIsNone(self.c.plan)
                    self.assertIn("Rejected moves", self.c.messages[-1][1])
                    self.assertIn("a.txt", self.c.messages[-1][1])
                    self.assertIn("../escape", self.c.messages[-1][1])
                self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["a.txt", "b.jpg"])

    def test_real_scan_transport_plan_confirmation_execution_preserves_files(self):
        """Only explicit confirmation mutates disposable files; no real model is used."""
        self.c = ConversationController(Services(self.area / "state"), self.worker)
        self.ready()
        payloads = []

        def transport(host, port, path, payload, timeout, *, diagnostic=None):
            payloads.append((path, json.loads(payload)))
            if path == "/api/show":
                return {"details": {"format": "gguf"}, "model_info": {"architecture": "fixture"}}
            return {"done": True, "done_reason": "stop", "message": {
                "role": "assistant", "content": json.dumps(self.services.reply)}}

        with patch("file_assistant.ollama_client._post_json", side_effect=transport):
            self.c.send("Group by type")
            self.worker.run()
        plan = self.c.plan
        self.assertIsNotNone(plan)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["a.txt", "b.jpg"])
        data = json.loads(payloads[-1][1]["messages"][1]["content"])
        self.assertEqual(set(data), {"manifest", "request", "history"})
        self.assertNotIn(str(self.root), json.dumps(data))
        self.c.open_confirmation(plan.plan_id)
        self.assertFalse((self.root / "Docs").exists())
        self.c.confirm_moves(plan.plan_id)
        self.worker.run()
        self.assertEqual(self.c.report.status, "success")
        self.assertEqual((self.root / "Docs/a.txt").read_bytes(), b"alpha")
        self.assertEqual((self.root / "Pictures/b.jpg").read_bytes(), b"beta")
        self.assertEqual(set(self.c.report.created_folders), {"Docs", "Pictures"})
        with recovery.ExecutionLock(self.root, self.area / "state") as lock:
            self.assertTrue(all(recovery.is_complete(j) for j in recovery.load_journals(lock)))

    def test_real_recovery_requires_exact_acknowledgement_and_keeps_journal(self):
        """Interrupted disposable batches are inspected, retained, never resumed."""
        snapshot = scan_files(self.root)
        plan = build_organization_plan(self.root, snapshot, {"moves": self.services.reply["moves"]},
                                       proposal_scan_id=snapshot.scan_id)
        with recovery.ExecutionLock(self.root, self.area / "state") as lock:
            recovery.begin_batch(lock, plan)
        self.c = ConversationController(Services(self.area / "state"), self.worker)
        self.c.select_root(self.root)
        self.worker.run()
        captured = self.c.recovery_review
        self.assertEqual(self.c.state, "blocked")
        self.assertFalse(self.c.confirm_recovery(captured))
        self.c.open_recovery_confirmation()
        self.c.confirm_recovery(captured)
        self.worker.run()
        self.assertEqual(self.c.state, "ready")
        with recovery.ExecutionLock(self.root, self.area / "state") as lock:
            journals = recovery.load_journals(lock)
        self.assertEqual(len(journals), 1)
        self.assertIsNotNone(journals[0].resolution)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["a.txt", "b.jpg"])

    def test_real_executor_cancellation_reports_partial_effects_without_rollback(self):
        """UI passes its Event to T9 and displays completed versus untouched work."""
        self.c = ConversationController(Services(self.area / "state"), self.worker)
        self.ready()
        with patch.object(self.c.services, "converse", return_value=self.services.reply):
            self.c.send("Group by type")
            self.worker.run()
        plan = self.c.plan
        self.c.open_confirmation(plan.plan_id)
        self.c.confirm_moves(plan.plan_id)
        from file_assistant import operations
        move = operations._move_no_replace

        def first_move_then_stop(source, destination):
            move(source, destination)
            self.c.cancel_event.set()

        with patch.object(operations, "_move_no_replace", side_effect=first_move_then_stop):
            self.worker.run()
        self.assertEqual(self.c.report.status, "cancelled")
        self.assertEqual(len(self.c.report.completed), 3)  # two mkdirs plus one move
        self.assertEqual(self.c.report.not_started, (plan.operations[-1].plan_id,))
        self.assertEqual((self.root / "Docs/a.txt").read_bytes(), b"alpha")
        self.assertEqual((self.root / "b.jpg").read_bytes(), b"beta")
        self.assertTrue((self.root / "Pictures").is_dir())
        self.assertIsNone(self.c.snapshot)
        self.assertIn("Moved into Docs: a.txt", self.c.messages[-1][1])
        self.assertNotIn("Moved into Pictures: b.jpg", self.c.messages[-1][1])
        self.assertIn("Not started: b.jpg -> Pictures/b.jpg", self.c.messages[-1][1])

    def test_real_recovery_changed_findings_refuse_acknowledgement(self):
        """The service must pass the displayed evidence rather than reapprove fresh findings."""
        snapshot = scan_files(self.root)
        plan = build_organization_plan(self.root, snapshot, {"moves": self.services.reply["moves"]},
                                       proposal_scan_id=snapshot.scan_id)
        with recovery.ExecutionLock(self.root, self.area / "state") as lock:
            recovery.begin_batch(lock, plan)
            recovery.record_intent(lock, plan.plan_id, plan.operations[0].plan_id)
        services = Services(self.area / "state")
        review = services.inspect(self.root)
        (self.root / "Docs").mkdir()
        with self.assertRaises(recovery.RecoveryRequired):
            services.acknowledge(self.root, review)
        with recovery.ExecutionLock(self.root, self.area / "state") as lock:
            self.assertIsNone(recovery.load_journals(lock)[0].resolution)


class ExplanationIntegrationTests(ControllerFixtures):
    """Real executor smoke is confined to disposable roots and separate app state."""

    def test_organize_review_confirm_summary_why_then_empty_new_organization(self):
        self.c = ConversationController(Services(self.area / "state"), self.worker)
        self.ready()
        with patch.object(self.c.services, "converse", return_value=self.services.reply) as converse:
            self.c.send("Organize files")
            self.worker.run()
            plan = self.c.plan
            self.assertFalse((self.root / "Docs").exists())
            self.c.open_confirmation(plan.plan_id)
            self.c.confirm_moves(plan.plan_id)
            self.worker.run()
            self.assertIn("Moved into Docs: a.txt", self.c.messages[-1][1])
            self.c.send("Why did you put these together?")
            self.assertEqual(self.worker.jobs, [])
            self.assertIn("Earlier proposal explanation", self.c.messages[-1][1])
            self.c.send("Organize remaining files")
            self.worker.run()
            self.assertEqual(self.c.messages[-1][1], "No files available to organize.")
            self.assertEqual(converse.call_count, 1)
        self.assertEqual((self.root / "Docs/a.txt").read_bytes(), b"alpha")
        self.assertEqual((self.root / "Pictures/b.jpg").read_bytes(), b"beta")
        self.assertIsNone(self.c.plan)
        self.assertTrue(self.c.send("Which files actually moved?"))
        self.assertEqual(self.worker.jobs, [])

    def test_real_partial_failure_summary_and_why_do_not_claim_unmoved_file_completed(self):
        from file_assistant import operations
        self.c = ConversationController(Services(self.area / "state"), self.worker)
        self.ready()
        with patch.object(self.c.services, "converse", return_value=self.services.reply):
            self.c.send("Organize files")
            self.worker.run()
        plan = self.c.plan
        native_move = operations._move_no_replace

        def move_or_fail(source, destination):
            if source.name == "b.jpg":
                raise PermissionError("Synthetic locked second file")
            native_move(source, destination)

        self.c.open_confirmation(plan.plan_id)
        self.c.confirm_moves(plan.plan_id)
        with patch.object(operations, "_move_no_replace", side_effect=move_or_fail):
            self.worker.run()
        text = self.c.messages[-1][1]
        self.assertIn("Moved into Docs: a.txt", text)
        self.assertNotIn("Moved into Pictures: b.jpg", text)
        self.assertIn("Stopped: b.jpg -> Pictures/b.jpg", text)
        self.assertIn("Created folders: Docs, Pictures", text)
        self.assertEqual((self.root / "Docs/a.txt").read_bytes(), b"alpha")
        self.assertEqual((self.root / "b.jpg").read_bytes(), b"beta")
        self.assertTrue(self.c.send("What happened to the remaining files?"))
        self.assertEqual(self.worker.jobs, [])
        self.assertTrue(self.c.recovery_blocked)
        self.assertIsNone(self.c.plan)


if __name__ == "__main__":
    unittest.main()
