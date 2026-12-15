"""Refinement protocol: synthetic manifests and fake HTTP, no filesystem work."""
import copy
import json
import unittest
from unittest.mock import patch
from file_assistant import ollama_client as client
from file_assistant.diagnostics import DiagnosticStore
from file_assistant.ui.developer_details import diagnostic_summary
from test_ollama_client import connections

DATA = {"files": [{"file_id": "f1", "filename": "notes.txt", "extension": ".txt"},
                  {"file_id": "f2", "filename": "photo.jpg", "extension": ".jpg"}],
        "destination_folders": []}
BASE = {"moves": [{"file_id": "f1", "destination_folder": "Docs"},
                  {"file_id": "f2", "destination_folder": "Pictures"}]}


def edit(mode="modify", moves=None, excluded=None, kind="proposal"):
    return {"kind": kind, "message": "I suggest the requested changes.", "mode": mode,
            "moves": moves or [], "excluded_file_ids": excluded or []}


class RefinementProtocolTests(unittest.TestCase):
    """request_conversation: explicit draft, deterministic amendments and strict validation."""
    def request(self, reply, request="Change notes to Finance"):
        fake = connections(json.dumps(reply))
        store = DiagnosticStore()
        base = copy.deepcopy(BASE)
        with patch.object(client, "HTTPConnection", side_effect=fake):
            result = client.request_conversation(DATA, request, model="fixture:local",
                current_proposal=base, diagnostic=store.begin(request, "fixture:local"))
        self.assertEqual(base, BASE)  # Normalization must not mutate the caller's draft.
        return result, fake, store.snapshot()[0]

    def test_one_destination_change_preserves_unmentioned_moves_and_wire_evidence(self):
        reply = edit(moves=[{"file_id": "f1", "destination_folder": "Finance"}])
        result, fake, record = self.request(reply)
        self.assertEqual(result["moves"], [reply["moves"][0], BASE["moves"][1]])
        context = json.loads(fake[1].requests[0][2]["messages"][1]["content"])
        self.assertEqual(context["current_proposal"], BASE)
        summary = diagnostic_summary(record, include_raw=True)
        self.assertIn(record.exchanges[-1].request_json, summary)
        self.assertIn(record.exchanges[-1].response_text, summary)
        self.assertEqual(json.loads(record.proposal_json), {"moves": result["moves"]})

    def test_follow_up_defaults_to_modifying_the_selected_draft(self):
        # The user need not repeat "keep everything else" when adding a file.
        draft = {"moves": BASE["moves"][:1]}
        request = "Put photo.jpg in Pictures."
        fake = connections(json.dumps(edit(moves=BASE["moves"][1:])))
        with patch.object(client, "HTTPConnection", side_effect=fake):
            result = client.request_conversation(DATA, request, model="fixture:local",
                                                 current_proposal=draft)
        system, user = fake[1].requests[0][2]["messages"]
        self.assertIn("By default, treat each follow-up as a modification of current_proposal", system["content"])
        self.assertEqual(json.loads(user["content"])["request"], request)
        self.assertEqual(result["moves"], BASE["moves"])

    def test_keep_everything_means_empty_modification_preserving_draft(self):
        # An empty modification keeps all selections. A reset would discard them.
        result, fake, _ = self.request(edit(), "Keep everything as is.")
        system = fake[1].requests[0][2]["messages"][0]["content"]
        self.assertIn("modify with moves=[] and excluded_file_ids=[]", system)
        self.assertEqual(result["moves"], BASE["moves"])

    def test_latest_instruction_follows_historical_context_in_the_wire_request(self):
        # Present background first: old instructions must not look newer than the edit.
        _, fake, _ = self.request(edit(excluded=["f2"]), "Leave photos in the selected folder")
        context = json.loads(fake[1].requests[0][2]["messages"][1]["content"])
        self.assertEqual(list(context)[-1], "request")
        self.assertEqual(context["request"], "Leave photos in the selected folder")
        self.assertEqual(context["current_proposal"], BASE)

    def test_schema_places_edit_scope_and_cancellations_before_destinations(self):
        # Generation must choose replace/modify and cancellations before emitting moves.
        _, fake, _ = self.request(edit(excluded=["f2"]))
        schema = fake[1].requests[0][2]["format"]
        fields = list(schema["properties"])
        self.assertLess(fields.index("mode"), fields.index("moves"))
        self.assertLess(fields.index("excluded_file_ids"), fields.index("moves"))

    def test_exclusion_removes_only_named_files(self):
        result, _, _ = self.request(edit(excluded=["f2"]), "Leave photos unchanged")
        self.assertEqual(result["moves"], [BASE["moves"][0]])

    def test_explicit_replacement_and_reset_do_not_merge_old_moves(self):
        replacement = [{"file_id": "f2", "destination_folder": "Archive"}]
        for mode, moves in (("replace", replacement), ("reset", [])):
            with self.subTest(mode=mode):
                result, _, _ = self.request(edit(mode=mode, moves=moves), "Replace the whole plan")
                self.assertEqual(result["moves"], moves)

    def test_replacement_accepts_consistent_explicit_exclusions(self):
        # Whole-plan replacement already leaves unlisted files untouched; stating
        # those exclusions explicitly is valid, not a contradictory operation.
        changed = [{"file_id": "f2", "destination_folder": "Archive"}]
        result, _, _ = self.request(edit(mode="replace", moves=changed, excluded=["f1"]))
        self.assertEqual(result["moves"], changed)

    def test_structured_edits_disable_thinking_on_both_attempts(self):
        # Once Python preserves the baseline, the model only needs a small edit.
        # Legacy history-only conversations keep their separately tested policy.
        history = [{"request": "Organize", "reply": {"kind": "proposal", "message": "Review", **BASE}}]
        fake = connections('{"mode":') + connections(json.dumps(edit(excluded=["f2"])))
        with patch.object(client, "HTTPConnection", side_effect=fake):
            result = client.request_conversation(DATA, "Exclude photos", model="fixture:local",
                history=history, current_proposal=BASE)
        self.assertEqual(result["moves"], [BASE["moves"][0]])
        for exchange in (fake[1], fake[3]):
            body = exchange.requests[0][2]
            self.assertIs(body["think"], False)
            self.assertEqual(body["options"], {"num_ctx": 16384, "num_predict": 4096, "temperature": 0})
            self.assertEqual(json.loads(body["messages"][1]["content"])["current_proposal"], BASE)

    def test_ambiguous_request_clarification_has_no_changes(self):
        result, _, _ = self.request(edit(kind="clarification"), "Change that one")
        self.assertEqual(result["kind"], "clarification")
        self.assertEqual(result["moves"], [])

    def test_unknown_duplicate_conflicting_ids_and_invalid_modes_fail_closed(self):
        bad = [edit(excluded=["unknown"]), edit(excluded=["f1", "f1"]),
               edit(moves=[BASE["moves"][0]], excluded=["f1"]),
               edit(mode="replace", moves=[BASE["moves"][0]], excluded=["f1"]), edit(mode="reset", moves=BASE["moves"]),
               edit(mode="reset", excluded=["f1"]),
               edit(mode="guess"), edit(kind="clarification", excluded=["f1"]),
               edit(moves=[BASE["moves"][0], BASE["moves"][0]]),
               dict(edit(), approved=True),
               {"kind": "proposal", "message": "Old shape", "moves": []}]
        for reply in bad:
            with self.subTest(reply=reply), self.assertRaises(client.ProposalError):
                self.request(reply)

    def test_invalid_baseline_and_combined_context_budget_reject_before_network(self):
        for base in ({"moves": [{"file_id": "f1", "destination_folder": "../escape"}]},
                     {"moves": [{"file_id": "unknown", "destination_folder": "Docs"}]}):
            with patch.object(client, "HTTPConnection") as network:
                with self.assertRaises(client.ProposalError):
                    client.request_conversation(DATA, "Edit", model="fixture:local", current_proposal=base)
                network.assert_not_called()
        with patch.object(client, "MAX_CONTEXT_BYTES", 40), patch.object(client, "HTTPConnection") as network:
            with self.assertRaises(client.ProposalError):
                client.request_conversation(DATA, "Edit", model="fixture:local", current_proposal=BASE)
            network.assert_not_called()
