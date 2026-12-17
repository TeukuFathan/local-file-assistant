"""Synthetic benchmark checks. No live model or disk-based file fixtures."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import sys
import unittest
from unittest.mock import patch

from file_assistant import ollama_client as client
from tools import benchmark_ollama as bench
from test_ollama_client import connections


class ScenarioTests(unittest.TestCase):
    def test_fixed_suite_uses_valid_manifests_and_drafts(self):
        # Both sets must have unique, valid inputs and expectations for every file.
        self.assertEqual(len(bench.BASELINE_CASES), 30)
        self.assertEqual(bench.CASES[:30], bench.BASELINE_CASES)
        self.assertEqual(len(bench.CASES), 60)
        self.assertEqual(len({case.name for case in bench.CASES}), 60)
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
    def test_context_override_is_used_on_both_attempts(self):
        # An explicit context reaches Ollama again on the existing JSON retry.
        reply = {"kind": "proposal", "message": "I suggest leaving these files.", "moves": []}
        fake = connections('{"kind":') + connections(json.dumps(reply))
        case = next(c for c in bench.CASES if c.name == "no-match")
        with patch.object(client, "HTTPConnection", side_effect=fake):
            row = bench.run_case(case, "fixture", context_tokens=4096)
        self.assertTrue(row["passed"])
        self.assertTrue(row["retry"])
        self.assertEqual([conn.requests[0][2]["options"]["num_ctx"] for conn in fake[1::2]],
                         [4096, 4096])

    def test_omitted_context_uses_source_default(self):
        # Omission preserves the source benchmark's 16,384-token request.
        fake = connections('{"kind":"proposal","message":"I suggest no moves.","moves":[]}')
        with patch.object(client, "HTTPConnection", side_effect=fake):
            bench.run_case(bench.CASES[0], "fixture")
        self.assertEqual(fake[1].requests[0][2]["options"]["num_ctx"], 16_384)

    def test_invalid_client_context_is_rejected_before_http(self):
        # Trusted caller settings still require a positive integer token count.
        for value in (0, -1, True, 4096.5):
            with self.subTest(value=value), patch.object(client, "HTTPConnection") as connect:
                row = bench.run_case(bench.CASES[0], "fixture", context_tokens=value)
                self.assertIn("positive integer", row["error"])
                connect.assert_not_called()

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


class MainTests(unittest.TestCase):
    def test_expanded_summary_distinguishes_baseline_and_added_cases(self):
        # A miss in the added set must not lower the original set's score.
        output = StringIO()

        def result(case, model, **options):
            return dict(passed=case != bench.CASES[-1], retry=False, error=None, seconds=1)

        with patch.object(sys, "argv", ["benchmark", "qwen3.5:4b"]), \
             patch.object(bench, "run_case", side_effect=result), \
             patch.object(bench, "memory", return_value={}), redirect_stdout(output):
            bench.main()
        summary = json.loads(output.getvalue().splitlines()[-1])
        self.assertEqual((summary["passed"], summary["baseline_passed"], summary["additional_passed"]),
                         (59, 30, 29))

    def test_context_applies_to_warmup_and_all_scored_cases(self):
        # Verify the loaded context after warm-up and pass the override to every case.
        output = StringIO()
        row = dict(passed=True, retry=False, error=None, seconds=1)
        with patch.object(sys, "argv", ["benchmark", "qwen3.5:4b", "--context", "4096"]), \
             patch.object(bench, "run_case", return_value=row) as run_case, \
             patch.object(bench, "memory", return_value={"context_length": 4096}), \
             redirect_stdout(output):
            bench.main()
        self.assertEqual([call.kwargs for call in run_case.call_args_list],
                         [{"context_tokens": 4096}] * 61)
        self.assertEqual(json.loads(output.getvalue().splitlines()[0])["context_length"], 4096)

    def test_baseline_runs_only_original_cases_in_order(self):
        # Historical benchmark commands can still reproduce the 30-case measurement.
        row = dict(passed=True, retry=False, error=None, seconds=1)
        with patch.object(sys, "argv", ["benchmark", "qwen3.5:4b", "--baseline"]), \
             patch.object(bench, "run_case", return_value=row) as run_case, \
             patch.object(bench, "memory", return_value={}), redirect_stdout(StringIO()):
            bench.main()
        self.assertEqual([call.args[0] for call in run_case.call_args_list[1:]], list(bench.BASELINE_CASES))

    def test_unverified_loaded_context_stops_before_scoring(self):
        # A missing or mismatched /api/ps value cannot yield a labeled baseline.
        for actual in (None, 16_384):
            with self.subTest(actual=actual), \
                 patch.object(sys, "argv", ["benchmark", "qwen3.5:4b", "--context", "4096"]), \
                 patch.object(bench, "run_case", return_value={"error": None}) as run_case, \
                 patch.object(bench, "memory", return_value={"context_length": actual}), \
                 self.assertRaisesRegex(SystemExit, "/api/ps.*4096"):
                bench.main()
            run_case.assert_called_once()

    def test_invalid_cli_context_stops_before_inference(self):
        # Reject zero, negative and non-integer CLI values before warming up.
        for value in ("0", "-1", "4.5"):
            stderr = StringIO()
            with self.subTest(value=value), \
                 patch.object(sys, "argv", ["benchmark", "qwen3.5:4b", "--context", value]), \
                 patch.object(bench, "run_case") as run_case, \
                 redirect_stderr(stderr), self.assertRaises(SystemExit) as exc:
                bench.main()
            self.assertEqual(exc.exception.code, 2)
            self.assertIn("--context", stderr.getvalue())
            self.assertNotIn("unrecognized arguments", stderr.getvalue())
            run_case.assert_not_called()
