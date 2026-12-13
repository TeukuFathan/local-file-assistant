"""Controller refinement regressions; real planning on disposable fixtures only."""
import copy
from unittest.mock import patch
from ui_fixtures import ControllerFixtures


class DraftRefinementTests(ControllerFixtures):
    """send: current accepted selection is context; failures never revive approval."""
    def test_selected_accepted_draft_is_passed_separately_from_raw_history(self):
        plan = self.review()
        self.c.select_moves(plan.plan_id, ("f1",))
        with patch.object(self.services, "converse", wraps=self.services.converse) as converse:
            self.c.send("Change notes to Finance")
            self.worker.run()
        self.assertEqual(converse.call_args.kwargs["current_proposal"],
                         {"moves": [{"file_id": "f1", "destination_folder": "Docs"}]})
        self.assertEqual(len(converse.call_args.kwargs["history"][0]["reply"]["moves"]), 2)

    def test_failed_followup_preserves_readonly_draft_and_next_refinement_context(self):
        plan = self.review()
        old = copy.deepcopy(self.c.proposal)
        self.c.open_confirmation(plan.plan_id)
        self.services.failure = OSError("Ollama unavailable")
        self.c.send("Change notes to Finance")
        self.assertIsNone(self.c.confirmation)
        self.worker.run()
        self.assertEqual(self.c.cards[-1].status, "Draft")
        self.assertEqual(self.c.proposal, old)
        self.assertIsNone(self.c.plan)
        self.assertFalse(self.c.confirm_moves(plan.plan_id))
        self.assertFalse(self.c.open_confirmation(plan.plan_id))
        self.assertIn("previous draft", self.c.messages[-1][1])
        self.services.failure = None
        with patch.object(self.services, "converse", wraps=self.services.converse) as converse:
            self.c.send("Keep the previous proposal")
            self.worker.run()
        self.assertEqual(converse.call_args.kwargs["current_proposal"], old)
        self.assertNotEqual(self.c.plan.plan_id, plan.plan_id)
        self.assertIsNone(self.c.confirmation)

    def test_changed_scan_never_receives_old_draft_or_history(self):
        self.review()
        (self.root / "a.txt").unlink()  # Disposable fixture only; f1 will be reassigned.
        with patch.object(self.services, "converse", return_value={"kind": "proposal", "message": "No moves", "moves": []}) as converse:
            self.c.send("Keep the previous proposal")
            self.worker.run()
        self.assertIsNone(converse.call_args.kwargs.get("current_proposal"))
        self.assertEqual(converse.call_args.kwargs["history"], ())
        self.assertIsNone(self.c.plan)

    def test_cancelled_failed_followup_cannot_restore_draft_after_reset(self):
        self.review()
        self.services.failure = OSError("Late error")
        self.c.send("Change notes")
        self.worker.compute()
        self.c.reset_chat()
        self.worker.deliver()
        self.assertIsNone(self.c.proposal)
        self.assertEqual(self.c.cards, [])
        self.assertIsNone(self.c.confirmation)


class RefinementIntegrationTests(ControllerFixtures):
    """Real client + planner: inspect wire data and never invoke the executor."""
    def test_edit_then_exclude_then_replace_build_fresh_complete_plans(self):
        import json
        from file_assistant.ui import Services
        from file_assistant import ollama_client as client
        from test_ollama_client import connections
        from test_proposal_refinement import edit
        old = self.review()
        replies = [edit(moves=[{"file_id": "f1", "destination_folder": "Finance"}]),
                   edit(excluded=["f2"]),
                   edit(mode="replace", moves=[{"file_id": "f2", "destination_folder": "Archive"}]),
                   edit(mode="reset")]
        expected = [[("f1", "Finance"), ("f2", "Pictures")], [("f1", "Finance")],
                    [("f2", "Archive")], []]
        for reply, wanted in zip(replies, expected):
            previous = copy.deepcopy(self.c.proposal)
            fake = connections(json.dumps(reply))
            with patch.object(self.services, "converse", side_effect=lambda *a, **k: Services.converse(self.services, *a, **k)), \
                    patch.object(client, "HTTPConnection", side_effect=fake):
                self.c.send("Edit the proposal")
                self.worker.run()
            self.assertEqual([(m["file_id"], m["destination_folder"]) for m in self.c.proposal["moves"]], wanted)
            wire = json.loads(fake[1].requests[0][2]["messages"][1]["content"])
            self.assertEqual(wire["current_proposal"], previous)
            self.assertIsNone(self.c.confirmation)
            self.assertFalse(self.c.confirm_moves(old.plan_id))
            if self.c.plan:
                self.assertEqual(self.c.plan.scan_id, self.c.snapshot.scan_id)
        self.assertIsNone(self.c.plan)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["a.txt", "b.jpg"])

    def test_rejected_candidates_are_not_part_of_the_current_draft(self):
        self.ready()
        self.services.reply["moves"][1]["destination_folder"] = "../escape"
        self.c.send("Organize")
        self.worker.run()
        with patch.object(self.services, "converse", wraps=self.services.converse) as converse:
            self.c.send("Use Finance for notes")
            self.worker.run()
        self.assertEqual(converse.call_args.kwargs["current_proposal"],
                         {"moves": [{"file_id": "f1", "destination_folder": "Docs"}]})

    def test_two_malformed_replies_keep_draft_and_both_wire_responses(self):
        import json
        from file_assistant.ui import Services
        from file_assistant import ollama_client as client
        from file_assistant.ui.developer_details import diagnostic_summary
        from test_ollama_client import connections
        old = self.review()
        previous = copy.deepcopy(self.c.proposal)
        fake = connections('{"mode":') + connections('{"moves":')
        with patch.object(self.services, "converse", side_effect=lambda *a, **k: Services.converse(self.services, *a, **k)), \
                patch.object(client, "HTTPConnection", side_effect=fake):
            self.c.send("Use Finance for notes")
            self.worker.run()
        self.assertEqual(self.c.proposal, previous)
        self.assertEqual(self.c.cards[-1].status, "Draft")
        self.assertIsNone(self.c.plan)
        self.assertFalse(self.c.confirm_moves(old.plan_id))
        record = self.services.diagnostics.snapshot()[-1]
        summary = diagnostic_summary(record, include_raw=True)
        self.assertEqual(len(record.exchanges), 4)
        for item in record.exchanges:
            self.assertIn(item.request_json, summary)
            self.assertIn(item.response_text, summary)
            if item.path == "/api/chat":
                context = json.loads(json.loads(item.request_json)["messages"][1]["content"])
                self.assertEqual(context["current_proposal"], previous)
