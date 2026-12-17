"""Compact skill loading, examples and request selection. No live model calls."""
from contextlib import chdir
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from file_assistant import ollama_client as client, prompts
from test_ollama_client import connections
from tools import benchmark_ollama as bench


def fingerprint(text):
    return len(text), sha256(text.encode("utf-8")).hexdigest()


class CompactPromptTests(unittest.TestCase):
    def setUp(self):
        prompts.compact_prompts.cache_clear()
        self.addCleanup(prompts.compact_prompts.cache_clear)

    def test_packaged_prompts_from_unrelated_working_directory(self):
        # A same-named file in the working directory must never supply instructions.
        with TemporaryDirectory() as directory, chdir(directory):
            Path("skills").mkdir()
            Path("skills/file_organization.md").write_text("untrusted", encoding="utf-8")
            initial, refinement = prompts.compact_prompts()
        self.assertEqual(fingerprint(initial), (
            1873, "bd2f8e2efc3ffc8bcace9a09a1e35c49696774b843760e89e9f8ab8705953d6f"))
        self.assertEqual(fingerprint(refinement), (
            2198, "4079fc453d1ac0a12082238edef8dcd4627110a51fd9080c9ba16d280dd1f0eb"))

    def test_assemble_once_and_keep_headings_out_of_model_text(self):
        # Reuse the packaged UTF-8 text across requests, sharing the Python edit rule.
        with patch.object(prompts, "files") as files:
            read = files.return_value.joinpath.return_value.read_text
            read.return_value = ("## Shared rules\n\nCommon\n\n## Initial organization\nStart\n"
                                 "## Proposal refinement\nEdit\n")
            pair = prompts.compact_prompts()
            self.assertEqual(pair, ("Common\nStart", "Common\nEdit " + prompts.FOLLOW_UP_DEFAULT))
            self.assertIs(prompts.compact_prompts(), pair)
            read.assert_called_once_with(encoding="utf-8")

    def test_missing_or_unreadable_resource(self):
        # A broken package must identify the resource rather than substituting a prompt.
        with patch.object(prompts, "files") as files:
            for error in (FileNotFoundError(), UnicodeError()):
                files.return_value.joinpath.return_value.read_text.side_effect = error
                with self.subTest(error=error), self.assertRaisesRegex(RuntimeError, "file_organization.md"):
                    prompts.compact_prompts()

    def test_invalid_sections_fail_before_inference(self):
        # Reject missing, empty, repeated and malformed headings, including extra sections.
        valid = "## Shared rules\nOne\n## Initial organization\nTwo\n## Proposal refinement\nThree"
        with patch.object(prompts, "files") as files:
            for text in (valid.split("## Proposal")[0], valid.replace("Two", "  "),
                         valid + "\n## Shared rules\nAgain", valid.replace("## Initial", "# Initial"),
                         valid + "\n## Other\nUnexpected", "Unexpected\n" + valid):
                files.return_value.joinpath.return_value.read_text.return_value = text
                with self.subTest(text=text), self.assertRaisesRegex(ValueError, "file_organization.md"):
                    prompts.compact_prompts()


class SkillExampleTests(unittest.TestCase):
    def test_initial_examples_respect_catch_all_and_omission(self):
        # Both examples use folder-only paths. An uncertain file needs an explicit catch-all.
        initial, _ = prompts.compact_prompts()
        examples = [json.loads(line) for line in initial.splitlines() if line.startswith('{"kind":')]
        cases = (
            bench.Case("example", ("lease.pdf", "unknown.tmp"),
                       "Put the lease in Records and uncertain files in Inbox.",
                       ("Records", "Inbox"), ("Inbox",)),
            bench.Case("example", ("lease.pdf", "unknown.tmp"),
                       "Put the lease in Records. Leave uncertain files alone.",
                       ("Records", None), ("Inbox",)),
        )
        self.assertEqual(len(examples), len(cases))
        for case, reply in zip(cases, examples):
            with self.subTest(request=case.request), \
                 patch.object(client, "HTTPConnection", side_effect=connections(json.dumps(reply))):
                self.assertTrue(bench.run_case(case, "fixture")["passed"])

    def test_refinement_examples_preserve_untouched_moves(self):
        # A mixed edit preserves the third draft move. A keep-all edit preserves every move.
        _, refinement = prompts.compact_prompts()
        skill_text = refinement.removesuffix(" " + prompts.FOLLOW_UP_DEFAULT)
        examples = [json.loads(line) for line in skill_text.splitlines() if line.startswith('{"kind":')]
        self.assertEqual(len(examples), 2)
        draft = ("Home", "Photos", "Travel")
        for reply, request, expected in zip(examples,
                ("Move budget.csv to Accounts and leave garden.png in place.", "Keep all suggestions."),
                (("Accounts", None, "Travel"), draft)):
            case = bench.Case("example", ("budget.csv", "garden.png", "train.eml"), request,
                              expected, draft=draft)
            with self.subTest(request=request), \
                 patch.object(client, "HTTPConnection", side_effect=connections(json.dumps(reply))):
                self.assertTrue(bench.run_case(case, "fixture")["passed"])


class BenchmarkPromptTests(unittest.TestCase):
    def test_standard_control_skips_compact_resource(self):
        # The default client must still work even if the experimental resource is absent.
        prompts.compact_prompts.cache_clear()
        with patch.object(prompts, "files", side_effect=AssertionError), bench.prompts(False):
            self.assertEqual(fingerprint(client._SYSTEM), (
                1262, "287dc7333be8f994a620eb2395b5c79aa4a5d396f0b5a534748c195e0b0a7393"))
            self.assertEqual(fingerprint(client._CONVERSATION_SYSTEM), (
                5228, "5dae71b37ed1179b3a697ce9404718f208534df26619571415b4d5fd90e52317"))
            self.assertEqual(fingerprint(client.REFINEMENT_SYSTEM), (
                3573, "3e882921c6a1bbf83ed0d23d03052f8d3569bf04e3e60711a433513c22bb4aa6"))

    def test_wire_prompt_selected_by_draft(self):
        # Verify the actual chat request for both initial grouping and a draft amendment.
        for case, expected in zip((bench.CASES[0], bench.CASES[-1]), prompts.compact_prompts()):
            reply = {"kind": "proposal", "moves": [], "message": "I suggest no changes."}
            if case.draft:
                reply.update(mode="modify", excluded_file_ids=[])
            fake = connections(json.dumps(reply))
            with self.subTest(case=case.name), bench.prompts(True), \
                 patch.object(client, "HTTPConnection", side_effect=fake):
                row = bench.run_case(case, "fixture", context_tokens=4096)
                self.assertIsNone(row["error"])
                body = fake[1].requests[0][2]
                self.assertEqual(body["messages"][0], {"role": "system", "content": expected})
                self.assertEqual(body["options"]["num_ctx"], 4096)
