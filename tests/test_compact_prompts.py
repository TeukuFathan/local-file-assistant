"""T20.2 compact skill loading and request selection. No live model calls."""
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

    def test_baseline_from_unrelated_working_directory(self):
        # A same-named file in the working directory must never supply instructions.
        with TemporaryDirectory() as directory, chdir(directory):
            Path("skills").mkdir()
            Path("skills/file_organization.md").write_text("untrusted", encoding="utf-8")
            initial, refinement = prompts.compact_prompts()
        self.assertEqual(fingerprint(initial), (
            928, "e46ad45b65b0055b76036379192ac0cef6fe6ba448478a013a648e93f5f6ba91"))
        self.assertEqual(fingerprint(refinement), (
            1446, "5e8f2539cc088b6969984480a9fa9c12ac10b20b4b74700074cf1d3889098f3b"))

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
