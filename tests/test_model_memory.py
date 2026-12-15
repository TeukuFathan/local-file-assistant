"""Local inference only, with simulated hardware and HTTP responses."""
import json
import sys
import unittest
from unittest.mock import Mock, patch

from file_assistant import memory, ollama_client as client
from file_assistant.diagnostics import DiagnosticStore
from file_assistant.ui.developer_details import diagnostic_summary
from file_assistant.ui.formatting import request_feedback
from test_ollama_client import FakeResponse, connections, conversation_reply, manifest
from tools import full_app


class MemoryProbeTests(unittest.TestCase):
    def test_unknown_gpu_is_not_zero_or_extra_ram(self):
        # A machine without graphics counters can still attempt local CPU inference.
        with patch.object(memory, "_gpu_budget", side_effect=OSError), \
             patch.object(memory, "_system_memory", return_value=(2 << 30, 3 << 30)):
            sample = memory.available_memory()
        self.assertIn("2.0 GiB", sample.summary())
        self.assertIn("unknown", sample.summary())
        self.assertTrue(sample.prefer_lightweight)

    def test_limited_commit_despite_gpu_budget(self):
        # A CPU allocation can fail even with a large local GPU budget.
        self.assertTrue(memory.Memory(8 << 30, 512 << 20, 12 << 30).prefer_lightweight)
        self.assertFalse(memory.Memory(12 << 30, 14 << 30, None).prefer_lightweight)


class RequestMemoryTests(unittest.TestCase):
    def test_packaged_chat_probes_before_load_and_keeps_context_on_retry(self):
        # Neither the local resource estimate nor an invalid JSON retry changes models.
        order = []
        fake = connections("{") + connections(json.dumps(conversation_reply()))
        store = DiagnosticStore()
        capture = store.begin("Group", "qwen3.5:9b")

        def probe():
            order.append("probe")
            return memory.Memory(2 << 30, 3 << 30, None)

        def observe(event, **fields):
            if event == "sent":
                order.append(fields["path"])
            capture(event, **fields)

        with patch.object(sys, "frozen", True, create=True), \
             patch.object(memory, "available_memory", side_effect=probe), \
             patch.object(client, "HTTPConnection", side_effect=fake):
            client.request_conversation(manifest(), "Group", model="qwen3.5:9b", diagnostic=observe)
        self.assertLess(order.index("probe"), order.index("/api/chat"))
        for exchange in fake[1::2]:
            body = exchange.requests[0][2]
            self.assertEqual(body["model"], "qwen3.5:9b")
            self.assertEqual(body["options"]["num_ctx"], 4096)
            self.assertNotIn("GiB", json.dumps(body))
        self.assertIn("2.0 GiB", diagnostic_summary(store.snapshot()[0]))

    def test_http500_cpu_oom_keeps_cleanup_details_local_without_retry(self):
        # Reproduce the second PC even when no diagnostic observer was supplied.
        msg = ("llama-server startup failed before projector CPU offload retry: "
               "llama-server reported out-of-memory during startup: GGML_ASSERT(buffer) failed\n"
               "ggml_backend_cpu_buffer_type_alloc_buffer: failed to allocate buffer of size 921684928; "
               "error stopping failed process: TerminateProcess: Access is denied.")
        for observe in (True, False):
            fake = connections()
            fake[-1].response = FakeResponse({"error": msg}, status=500)
            store = DiagnosticStore()
            capture = store.begin("Group", "qwen3.5:9b") if observe else None
            with patch.object(client, "HTTPConnection", side_effect=fake) as http, \
                 self.assertRaises(client.ModelMemoryError) as failed:
                client.request_conversation(manifest(), "Group", model="qwen3.5:9b", diagnostic=capture)
            self.assertEqual(http.call_count, 2)
            feedback = request_feedback(failed.exception)
            for part in ("memory", "No files were moved", "qwen3.5:4b"):
                self.assertIn(part, feedback)
            for part in ("TerminateProcess", "rescan", "921684928"):
                self.assertNotIn(part, feedback)
            if observe:
                record, = store.snapshot()
                self.assertIn("HTTP 500", record.error)
                self.assertIn("Access is denied", record.exchanges[-1].response_text)
                self.assertIsNone(record.proposal_json)

    def test_cleanup_error_alone_or_untrusted_content_is_not_oom(self):
        # Only the bounded Ollama error field can select the memory guidance.
        for payload in ({"error": "TerminateProcess: Access is denied."},
                        {"message": {"content": "out of memory"}}, b'{"error":"out of memory"'):
            fake = connections()
            fake[-1].response = FakeResponse(payload, status=500)
            with patch.object(client, "HTTPConnection", side_effect=fake), \
                 self.assertRaises(client.ProposalError) as caught:
                client.request_conversation(manifest(), "Group", model="qwen3.5:9b")
            self.assertNotIsInstance(caught.exception, client.ModelMemoryError)


class ShutdownTests(unittest.TestCase):
    def test_job_shutdown_waits_without_a_second_termination(self):
        # Closing our own kill-on-close job already requests process termination.
        process = Mock()
        with patch.object(full_app, "close_job") as close:
            full_app.stop_server(process, 123)
        close.assert_called_once_with(123)
        process.wait.assert_called_once_with(timeout=5)
        process.terminate.assert_not_called()

    def test_access_denied_requires_confirmed_exit(self):
        # A failed job assignment leaves just our direct child to stop.
        process = Mock()
        process.poll.return_value = None
        process.terminate.side_effect = PermissionError()
        full_app.stop_server(process, None)
        process.wait.assert_called_once_with(timeout=5)
        process.wait.side_effect = full_app.subprocess.TimeoutExpired("serve", 5)
        with self.assertRaises(full_app.subprocess.TimeoutExpired):
            full_app.stop_server(process, None)
