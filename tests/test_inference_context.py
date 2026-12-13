"""Context-limit regressions: fake HTTP and synthetic names, no file operations."""

import json
import unittest
from unittest.mock import patch

from file_assistant import ollama_client as client
from file_assistant.diagnostics import DiagnosticStore, report_error
from file_assistant.ui.formatting import request_feedback
from test_ollama_client import connections, conversation_reply, manifest


class CompletionSettingsTests(unittest.TestCase):
    """_completion: initial, follow-up and retry keep explicit bounded settings."""

    def test_followup_retry_keeps_context_thinking_and_exact_history(self):
        # A retry keeps the larger context and original history-aware thinking policy.
        history = [{"request": "Keep photos unchanged", "reply": conversation_reply()}]
        fake = connections('{"kind":') + connections(json.dumps(conversation_reply()))
        with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
            client.request_conversation(manifest(), "Use Notes", model="qwen3.5:9b", history=history)
        self.assertEqual(factory.call_count, 4)
        for exchange in (fake[1], fake[3]):
            body = exchange.requests[0][2]
            self.assertIsNone(body["think"])
            self.assertEqual(body["options"], {"num_ctx": 16384, "num_predict": 4096, "temperature": 0})
            self.assertEqual(json.loads(body["messages"][1]["content"])["history"], history)

    def test_proposal_api_uses_same_explicit_context(self):
        # The older proposal API shares the same settings, without adding tools.
        fake = connections()
        with patch.object(client, "HTTPConnection", side_effect=fake):
            client.request_proposal(manifest(), model="qwen3.5:9b")
        body = fake[1].requests[0][2]
        self.assertEqual(body["options"]["num_ctx"], 16384)
        self.assertIs(body["think"], False)
        self.assertNotIn("tools", body)


class CompletionLimitTests(unittest.TestCase):
    """_completion/request_feedback: explain exhaustion without accepting/retrying."""

    def test_empty_and_valid_looking_length_responses_fail_without_retry(self):
        # Reproduce the user's 1961+2135=4096 report; even valid JSON is unusable.
        for content in ("", json.dumps(conversation_reply())):
            with self.subTest(content=content):
                fake = connections(envelope={
                    "done": True, "done_reason": "length", "prompt_eval_count": 1961,
                    "eval_count": 2135, "message": {"role": "assistant", "content": content}})
                store = DiagnosticStore()
                capture = store.begin("Why did you change the other folders?", "qwen3.5:9b")
                with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
                    with self.assertRaises(client.ProposalError) as caught:
                        client.request_conversation(manifest(), "Why?", model="qwen3.5:9b", diagnostic=capture)
                self.assertIn("ran out of space", str(caught.exception))
                self.assertEqual(type(caught.exception).__name__, "CompletionLimitError")
                self.assertEqual(factory.call_count, 2)
                record = store.snapshot()[0]
                self.assertIsNone(record.proposal_json)
                self.assertEqual(record.exchanges[-1].raw_content, content)
                feedback = request_feedback(caught.exception)
                self.assertIn("No files were moved", feedback)
                self.assertIn("shorter", feedback)
                self.assertNotIn("Inspect / rescan", feedback)
                self.assertNotIn("remote", feedback)


class RejectionOriginTests(unittest.TestCase):
    """DiagnosticStore: exception propagation updates the trace, not origin copies."""

    def test_same_exception_reported_at_three_layers_keeps_one_origin(self):
        # Client attempt, public API and worker may all observe the same exception.
        store = DiagnosticStore()
        capture = store.begin("Organize", "qwen3.5:9b")
        capture("request", path="/api/chat", payload=b"{}")
        capture("check", path="/api/chat", text="done_reason must equal stop")
        try:
            raise client.ProposalError("Incomplete")
        except client.ProposalError as error:
            report_error(capture, error, event="attempt_error", path="current")
            report_error(capture, error)
            report_error(capture, error)
        item = store.snapshot()[0].exchanges[-1]
        self.assertEqual(item.validation_condition.count("Rejection origin:"), 1)
        self.assertTrue(item.validation_condition.startswith("done_reason must equal stop"))
        self.assertIn("test_same_exception", item.validation_condition)
        self.assertIn("Traceback", item.traceback_text)
