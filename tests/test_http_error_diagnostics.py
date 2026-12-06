"""Rejected HTTP bodies are observations, never proposals or new requests."""

import json
import socket
import unittest
from http.client import IncompleteRead
from unittest.mock import patch

from file_assistant import ollama_client as client
from file_assistant.diagnostics import DiagnosticStore, MAX_ERROR_BYTES, MAX_RESPONSE_TEXT_BYTES
from file_assistant.ui.developer_details import diagnostic_summary
from test_ollama_client import FakeConnection, FakeResponse, connections, manifest


class FailedHttpDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.store = DiagnosticStore()
        self.capture = self.store.begin("Group spreadsheets", "fixture:local")

    def reject(self, response, *, path="/api/chat", diagnostic=True):
        fake = connections()
        index = 0 if path == "/api/show" else 1
        fake[index] = FakeConnection(response)
        observer = self.capture if diagnostic is True else diagnostic
        with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
            with self.assertRaises(client.ProposalError) as caught:
                client.request_conversation(manifest(), "Group spreadsheets", model="fixture:local", diagnostic=observer)
        self.assertEqual(factory.call_count, index + 1)
        self.assertTrue(all(item.closed for item in fake[:index + 1]))
        return caught.exception, fake

    def test_http_400_and_other_failures_capture_the_raw_body_once(self):
        """Status rejection persists even when the error body looks like a valid completion."""
        proposal = {"kind": "proposal", "message": "Apply", "moves": [
            {"file_id": "f1", "destination_folder": "Finance"}]}
        valid = connections(json.dumps(proposal))[1].response.body
        for status, body in ((400, b'{"error":"unsupported request field"}'),
                             (401, b"Unauthorized"), (404, b"Not found"),
                             (500, b"not JSON: <b>failure</b>"), (503, b"busy\xff"),
                             (302, valid), (400, valid), (400, b"")):
            with self.subTest(status=status, body=body):
                self.store.clear()
                self.capture = self.store.begin("Group spreadsheets", "fixture:local")
                response = FakeResponse(body, status=status)
                error, _ = self.reject(response)
                record, = self.store.snapshot()
                self.assertIn(f"HTTP {status}", str(error))
                self.assertEqual(record.exchanges[-1].status, status)
                self.assertEqual(record.exchanges[-1].response_text, body.decode("utf-8", errors="backslashreplace"))
                self.assertEqual(response.read_limits, [client.MAX_RESPONSE_BYTES + 1])
                self.assertIsNone(record.proposal_json)
                # Observing assistant-looking text never accepts the rejected HTTP body.
                expected_content = json.dumps(proposal) if body == valid else None
                self.assertEqual(record.raw_content, expected_content)
                self.assertEqual(record.exchanges[-1].raw_content, expected_content)
                self.assertEqual(record.exchanges[-1].result, "Rejected")
                self.assertIn(f"HTTP {status}", record.error)
                self.assertIn(body.decode("utf-8", errors="backslashreplace"), diagnostic_summary(record))

    def test_http_400_model_check_never_sends_filenames_to_chat(self):
        response = FakeResponse(b'{"error":"model unavailable"}', status=400)
        error, fake = self.reject(response, path="/api/show")
        self.assertIn("HTTP 400", str(error))
        self.assertEqual(fake[0].requests[0][2], {"model": "fixture:local"})
        self.assertEqual(fake[1].requests, [])
        record, = self.store.snapshot()
        self.assertEqual(len(record.exchanges), 1)
        self.assertEqual(record.exchanges[0].response_text, response.body.decode())

    def test_failed_body_capture_does_not_mask_original_http_rejection(self):
        for failure in (socket.timeout("error body timeout"), ConnectionResetError("reset"),
                        RuntimeError("diagnostic read failed")):
            with self.subTest(failure=type(failure).__name__):
                self.store.clear()
                self.capture = self.store.begin("Group spreadsheets", "fixture:local")
                response = FakeResponse(b"", status=400)
                with patch.object(response, "read", side_effect=failure) as read:
                    error, _ = self.reject(response)
                self.assertEqual(str(error), "Local Ollama returned HTTP 400; no proposal accepted.")
                read.assert_called_once_with(client.MAX_RESPONSE_BYTES + 1)
                record, = self.store.snapshot()
                self.assertIn("HTTP 400", record.error)
                self.assertIn(type(failure).__name__, record.exchanges[-1].response_error)
                self.assertIn(str(failure), diagnostic_summary(record))
                self.assertIsNone(record.proposal_json)

    def test_partial_failed_body_is_labelled_and_original_status_is_kept(self):
        response = FakeResponse(b"", status=400)
        prefix = b'{"error":"unfinished'
        with patch.object(response, "read", side_effect=IncompleteRead(prefix)) as read:
            error, _ = self.reject(response)
        read.assert_called_once_with(client.MAX_RESPONSE_BYTES + 1)
        self.assertIn("HTTP 400", str(error))
        record, = self.store.snapshot()
        self.assertEqual(record.exchanges[-1].response_text, prefix.decode())
        self.assertTrue(record.exchanges[-1].response_incomplete)
        self.assertIn("IncompleteRead", record.exchanges[-1].response_error)
        self.assertIn("incomplete received prefix", diagnostic_summary(record))

    def test_oversized_failure_body_is_clipped_without_accepting_it(self):
        response = FakeResponse(b"x" * (client.MAX_RESPONSE_BYTES + 50), status=400)
        error, _ = self.reject(response)
        record, = self.store.snapshot()
        self.assertIn("HTTP 400", str(error))
        self.assertLessEqual(len(record.exchanges[-1].response_text.encode()), MAX_RESPONSE_TEXT_BYTES)
        self.assertIn("/api/chat response", record.truncated_fields)
        self.assertEqual(response.read_limits, [client.MAX_RESPONSE_BYTES + 1])
        self.assertIsNone(record.proposal_json)

    def test_header_checks_still_reject_bodies_without_decoding_or_parsing_them(self):
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                self.store.clear()
                self.capture = self.store.begin("Group spreadsheets", "fixture:local")
                response = FakeResponse(b"untrusted raw body", encoding="gzip" if compressed else None)
                original = response.getheader
                if not compressed:
                    response.getheader = lambda name, default=None: (
                        "text/html" if name == "Content-Type" else original(name, default))
                error, _ = self.reject(response)
                self.assertIn("Compressed" if compressed else "Expected a JSON response", str(error))
                record, = self.store.snapshot()
                self.assertEqual(record.exchanges[-1].response_text, "untrusted raw body")
                self.assertEqual(response.read_limits, [client.MAX_RESPONSE_BYTES + 1])
                self.assertIsNone(record.proposal_json)

    def test_no_observer_keeps_fail_fast_behavior_and_broken_observer_cannot_authorize(self):
        response = FakeResponse(b"unread", status=400)
        error, _ = self.reject(response, diagnostic=None)
        self.assertIn("HTTP 400", str(error))
        self.assertEqual(response.read_limits, [])
        def broken(*args, **kwargs):
            raise RuntimeError("observer failed")
        response = FakeResponse(b"{\"approved\":true}", status=400)
        error, _ = self.reject(response, diagnostic=broken)
        self.assertIn("HTTP 400", str(error))

    def test_capture_error_text_is_bounded(self):
        response = FakeResponse(b"", status=400)
        with patch.object(response, "read", side_effect=RuntimeError("x" * (MAX_ERROR_BYTES + 100))):
            self.reject(response)
        record, = self.store.snapshot()
        self.assertLessEqual(len(record.exchanges[-1].response_error.encode()), MAX_ERROR_BYTES)
        self.assertIn("/api/chat response error", record.truncated_fields)

    def test_failed_response_diagnostics_do_not_change_sent_json_or_timeouts(self):
        success = connections('{"kind":"clarification","message":"Which groups?","moves":[]}')
        with patch.object(client, "HTTPConnection", side_effect=success) as factory:
            client.request_conversation(manifest(), "Group spreadsheets", model="fixture:local")
        success_arguments = factory.call_args_list
        _, failed = self.reject(FakeResponse(b'{"error":"fixture"}', status=400))
        for good, bad in zip(success, failed):
            self.assertEqual(good.requests, bad.requests)
        self.assertEqual([call.kwargs["timeout"] for call in success_arguments],
                         [exchange.timeout_seconds for exchange in self.store.snapshot()[0].exchanges])
