"""T19 benchmark checks. No live model or disk-based file fixtures."""
import json
import unittest
from unittest.mock import patch

from file_assistant import ollama_client as client
from tools import benchmark_ollama as bench
from test_ollama_client import connections


class ScenarioTests(unittest.TestCase):
    def test_fixed_suite_uses_valid_manifests_and_drafts(self):
        # All three configurations must receive the same 30 valid inputs.
        self.assertEqual(len(bench.CASES), 30)
        self.assertEqual(len({case.name for case in bench.CASES}), 30)
        for case in bench.CASES:
            with self.subTest(case=case.name):
                manifest = client._manifest(case.manifest())
                self.assertEqual(len(case.expected), len(manifest["files"]))
                if case.draft:
                    self.assertEqual(len(case.draft), len(case.expected))
                    client._conversation_reply(case.history()[0]["reply"], manifest)


class ScoreTests(unittest.TestCase):
    def test_group_labels_allow_new_names_but_require_distinct_complete_groups(self):
        # Unspecified names may vary. Splitting, merging or omitting groups fails.
        expected = ("@a", "@b", "@a", "@b")
        self.assertTrue(bench.matches(expected, ("Work", "Home", "Work", "Home")))
        self.assertFalse(bench.matches(expected, ("Work", "Home", "Art", "Home")))
        self.assertFalse(bench.matches(expected, ("Work", "work", "Work", "work")))
        self.assertFalse(bench.matches(expected, (None, "Home", None, "Home")))

    def test_literal_paths_and_exclusions_are_exact(self):
        # A redundant move or a changed nested path fails the entire case.
        expected = ("Math/Week1", None)
        self.assertTrue(bench.matches(expected, expected))
        self.assertFalse(bench.matches(expected, ("Math", None)))
        self.assertFalse(bench.matches(expected, ("Math/Week1", "Other")))
        self.assertFalse(bench.matches(expected, ("Math/Week1",)))


class RunCaseTests(unittest.TestCase):
    def test_failed_retry_counts_as_rejected_and_never_as_a_correct_noop(self):
        # Preserve evidence even when the last parse fails.
        case = next(c for c in bench.CASES if not any(c.expected))
        fake = connections('{"kind":') + connections('{}{}')
        with patch.object(client, "HTTPConnection", side_effect=fake):
            row = bench.run_case(case, "fixture")
        self.assertFalse(row["passed"])
        self.assertTrue(row["retry"])
        self.assertIn("JSONRetryError", row["error"])

    def test_clarification_cannot_pass_as_a_reset(self):
        # No proposed moves is insufficient when the request calls for a reset.
        case = next(c for c in bench.CASES if c.name == "reset")
        with patch.object(client, "request_conversation", return_value={"kind": "clarification", "moves": []}):
            self.assertFalse(bench.run_case(case, "fixture")["passed"])

    def test_recovered_retry_preserves_correct_draft_and_history(self):
        # Evaluate the normalized proposal and record the first malformed reply too.
        case = next(c for c in bench.CASES if c.name == "reset")

        reset = {"kind": "proposal", "mode": "reset", "moves": [],
                 "excluded_file_ids": [], "message": "I suggest clearing this plan."}
        fake = connections('{"kind":') + connections(json.dumps(reset))
        with patch.object(client, "HTTPConnection", side_effect=fake):
            row = bench.run_case(case, "fixture")
        context = json.loads(fake[-1].requests[0][2]["messages"][1]["content"])
        self.assertEqual(context["current_proposal"]["moves"], context["history"][0]["reply"]["moves"])
        self.assertTrue(context["current_proposal"]["moves"])
        self.assertTrue(row["passed"])
        self.assertTrue(row["retry"])
        self.assertIsNone(row["error"])


class PromptTests(unittest.TestCase):
    def test_short_prompts_are_scoped_to_the_benchmark_even_on_failure(self):
        # Never leave the application client patched after the comparison.
        original = (client._CONVERSATION_SYSTEM, client.REFINEMENT_SYSTEM)
        with self.assertRaises(RuntimeError):
            with bench.prompts(True):
                self.assertLess(len(client._CONVERSATION_SYSTEM), len(original[0]))
                self.assertLess(len(client.REFINEMENT_SYSTEM), len(original[1]))
                raise RuntimeError
        self.assertEqual(original, (client._CONVERSATION_SYSTEM, client.REFINEMENT_SYSTEM))

    def test_only_system_text_changes_and_unsafe_paths_still_fail(self):
        # Both prompt styles must send identical data/options and reject invalid destinations.
        reply = {"kind": "proposal", "message": "I suggest a group.",
                 "moves": [{"file_id": "f1", "destination_folder": "../Other"}]}
        requests = []
        for compact in (False, True):
            fake = connections(json.dumps(reply))
            with bench.prompts(compact), patch.object(client, "HTTPConnection", side_effect=fake):
                row = bench.run_case(bench.CASES[0], "fixture")
            self.assertIn("DestinationProposalError", row["error"])
            self.assertFalse(row["retry"])
            requests.append(fake[1].requests[0][2])
        self.assertNotEqual(requests[0]["messages"].pop(0), requests[1]["messages"].pop(0))
        self.assertEqual(*requests)
