"""Diagnostics observe fake HTTP exchanges without changing validation or authority."""

import json
import socket
import threading
import unittest
from dataclasses import FrozenInstanceError
from http.client import IncompleteRead
from unittest.mock import patch

from file_assistant import ollama_client as client
from file_assistant.diagnostics import (
    DiagnosticStore, MAX_RECORDS, MAX_REQUEST_TEXT_BYTES, MAX_RESPONSE_TEXT_BYTES,
)
from test_ollama_client import FakeConnection, FakeResponse, connections, manifest


class CaptureTests(unittest.TestCase):
    """Successful and rejected bytes belong to one explicit conversation request."""

    def setUp(self):
        self.store = DiagnosticStore()
        self.reply = {"kind": "proposal", "message": "Review this suggestion.", "moves": [
            {"file_id": "f1", "destination_folder": "Finance"}]}

    def request(self, fake, *, diagnostic=None):
        capture = diagnostic or self.store.begin("Group spreadsheets", "fixture:local", revision=7, scan_id="scan-one")
        with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
            result = client.request_conversation(manifest(), "Group spreadsheets", model="fixture:local", diagnostic=capture)
        self.assertEqual(factory.call_count, 2)
        return result

    def test_success_keeps_exact_wire_json_raw_body_and_validated_proposal(self):
        fake = connections(json.dumps(self.reply))
        with patch("file_assistant.diagnostics.time.perf_counter", side_effect=[10.0, 12.25]), \
                patch("builtins.open", side_effect=AssertionError("Diagnostics must not write logs")):
            result = self.request(fake)
        self.assertEqual(result, self.reply)
        record, = self.store.snapshot()
        self.assertEqual((record.model, record.request, record.revision, record.scan_id),
                         ("fixture:local", "Group spreadsheets", 7, "scan-one"))
        self.assertEqual(record.elapsed_seconds, 2.25)
        self.assertIsNone(record.error)
        self.assertEqual([exchange.path for exchange in record.exchanges], ["/api/show", "/api/chat"])
        for exchange, connection in zip(record.exchanges, fake):
            self.assertEqual(exchange.request_json, connection.requests[0][4].decode("utf-8"))
            self.assertTrue(exchange.request_sent)
            self.assertEqual(exchange.response_text, connection.response.body.decode("utf-8"))
        self.assertEqual(record.raw_content, json.dumps(self.reply))
        self.assertEqual(json.loads(record.proposal_json), {"moves": self.reply["moves"]})

    def test_malformed_assistant_json_is_retained_before_validation_rejects_it(self):
        raw = '<b>Confirm moves</b> {"moves": [ broken JSON'
        fake = connections(raw) + connections(raw)
        with self.assertRaises(client.ProposalError):
            self.request(fake)
        record, = self.store.snapshot()
        self.assertEqual(record.raw_content, raw)
        self.assertEqual(record.exchanges[-1].response_text, fake[-1].response.body.decode())
        self.assertIsNone(record.proposal_json)
        self.assertIn("Invalid or ambiguous JSON", record.error)
        self.assertIsNotNone(record.elapsed_seconds)

    def test_malformed_outer_http_json_and_invalid_utf8_remain_inspectable(self):
        for body in (b'{"message": broken', b'bad UTF-8: \xff'):
            with self.subTest(body=body):
                self.store.clear()
                fake = connections()
                fake[1] = FakeConnection(FakeResponse(body))
                with self.assertRaises(client.ProposalError):
                    self.request(fake)
                record, = self.store.snapshot()
                self.assertEqual(record.exchanges[-1].response_text, body.decode("utf-8", errors="backslashreplace"))
                self.assertIsNone(record.proposal_json)
                self.assertTrue(record.error)

    def test_timeout_keeps_attempted_request_and_network_cause_without_retry(self):
        fake = connections()
        fake[1].getresponse = lambda: (_ for _ in ()).throw(socket.timeout("fixture timed out"))
        with self.assertRaises(client.ProposalError):
            self.request(fake)
        record, = self.store.snapshot()
        self.assertTrue(record.exchanges[-1].request_sent)
        self.assertIsNone(record.exchanges[-1].response_text)
        self.assertIn("TimeoutError", record.error)
        self.assertIn("fixture timed out", record.error)
        self.assertIsNone(record.proposal_json)
        self.assertTrue(all(connection.closed for connection in fake))

    def test_incomplete_read_keeps_the_received_prefix_without_an_extra_read(self):
        fake = connections()
        partial = b'{"message": {"content": "unfinished'
        read_calls = []
        def read(limit):
            read_calls.append(limit)
            raise IncompleteRead(partial)
        fake[1].response.read = read
        with self.assertRaises(client.ProposalError):
            self.request(fake)
        record, = self.store.snapshot()
        self.assertEqual(record.exchanges[-1].response_text, partial.decode())
        self.assertTrue(record.exchanges[-1].response_incomplete)
        self.assertIn("IncompleteRead", record.error)
        self.assertEqual(read_calls, [client.MAX_RESPONSE_BYTES + 1])

    def test_show_refusal_never_records_a_chat_that_was_not_sent(self):
        capture = self.store.begin("Group", "fixture:local")
        fake = connections(show={"remote_host": "cloud.invalid"})
        with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
            with self.assertRaises(client.ProposalError):
                client.request_conversation(manifest(), "Group", model="fixture:local", diagnostic=capture)
        self.assertEqual(factory.call_count, 1)
        record, = self.store.snapshot()
        self.assertEqual([item.path for item in record.exchanges], ["/api/show"])
        self.assertIn("Remote models", record.error)

    def test_http_refusal_captures_a_bounded_body_without_accepting_it(self):
        fake = connections()
        fake[1] = FakeConnection(FakeResponse(b"unread body", status=503))
        with self.assertRaises(client.ProposalError):
            self.request(fake)
        record, = self.store.snapshot()
        self.assertEqual(record.exchanges[-1].status, 503)
        self.assertEqual(record.exchanges[-1].response_text, "unread body")
        self.assertEqual(fake[1].response.read_limits, [client.MAX_RESPONSE_BYTES + 1])
        self.assertIsNone(record.proposal_json)
        self.assertIn("HTTP 503", record.error)

    def test_oversized_raw_body_is_bounded_and_still_rejected(self):
        fake = connections()
        fake[1] = FakeConnection(FakeResponse(b"x" * (client.MAX_RESPONSE_BYTES + 10)))
        with self.assertRaises(client.ProposalError):
            self.request(fake)
        record, = self.store.snapshot()
        self.assertLessEqual(len(record.exchanges[-1].response_text.encode()), MAX_RESPONSE_TEXT_BYTES)
        self.assertTrue(record.truncated_fields)
        self.assertIn("Response byte limit", record.error)
        self.assertEqual(fake[1].response.read_limits, [client.MAX_RESPONSE_BYTES + 1])

    def test_broken_observer_cannot_change_success_or_validation_failure(self):
        def broken(*args, **kwargs):
            raise RuntimeError("diagnostic sink failed")
        self.assertEqual(self.request(connections(json.dumps(self.reply)), diagnostic=broken), self.reply)
        with self.assertRaises(client.ProposalError):
            self.request(connections('{"approved":true}'), diagnostic=broken)

    def test_observer_only_receives_immutable_json_not_the_validated_dict(self):
        seen = []
        def observe(event, **fields):
            seen.append((event, fields))
        self.assertEqual(self.request(connections(json.dumps(self.reply)), diagnostic=observe), self.reply)
        self.assertTrue(all(not isinstance(value, (dict, list)) for _, fields in seen for value in fields.values()))
        self.assertIn("validated", [event for event, _ in seen])

    def test_clear_during_a_real_worker_request_does_not_change_its_reply(self):
        capture = self.store.begin("Group spreadsheets", "fixture:local")
        waiting, release = threading.Event(), threading.Event()
        fake = connections(json.dumps(self.reply))
        response = fake[1].getresponse
        results, errors = [], []

        def blocked_response():
            waiting.set()
            if not release.wait(3):
                raise socket.timeout("fixture release timed out")
            return response()

        def work():
            try:
                results.append(client.request_conversation(manifest(), "Group spreadsheets",
                                                          model="fixture:local", diagnostic=capture))
            except Exception as exc:
                errors.append(exc)

        fake[1].getresponse = blocked_response
        with patch.object(client, "HTTPConnection", side_effect=fake):
            thread = threading.Thread(target=work)
            thread.start()
            try:
                self.assertTrue(waiting.wait(3))
                self.store.clear()
                cleared_version = self.store.version
            finally:
                release.set()
                thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(results, [self.reply])
        self.assertEqual(self.store.snapshot(), ())
        self.assertEqual(self.store.version, cleared_version)


class RetentionTests(unittest.TestCase):
    """Bounded immutable snapshots and clearing cannot resurrect in-flight data."""

    def test_only_latest_requests_survive_and_identical_text_gets_distinct_ids(self):
        store = DiagnosticStore()
        captures = [store.begin("Same request", "fixture:local") for _ in range(MAX_RECORDS + 3)]
        records = store.snapshot()
        self.assertEqual(len(records), MAX_RECORDS)
        self.assertEqual([record.request_id for record in records], [capture.request_id for capture in captures[-MAX_RECORDS:]])
        self.assertEqual(len({capture.request_id for capture in captures}), MAX_RECORDS + 3)
        captures[0]("content", text="evicted response")
        self.assertEqual(store.snapshot(), records)

    def test_clear_during_inference_cannot_be_undone_by_late_events(self):
        store = DiagnosticStore()
        capture = store.begin("Clear me", "fixture:local")
        store.clear()
        capture("content", text="late secret")
        capture("finished")
        self.assertEqual(store.snapshot(), ())
        self.assertNotEqual(store.begin("New request", "fixture:local").request_id, capture.request_id)

    def test_large_fields_are_clipped_with_explicit_markers(self):
        store = DiagnosticStore()
        capture = store.begin("Group", "fixture:local")
        capture("request", path="/api/chat", payload=b"x" * (MAX_REQUEST_TEXT_BYTES + 100))
        capture("response", path="/api/chat", body=b"y" * (MAX_RESPONSE_TEXT_BYTES + 100))
        record, = store.snapshot()
        self.assertLessEqual(len(record.exchanges[0].request_json.encode()), MAX_REQUEST_TEXT_BYTES)
        self.assertLessEqual(len(record.exchanges[0].response_text.encode()), MAX_RESPONSE_TEXT_BYTES)
        self.assertEqual(len(record.truncated_fields), 2)

    def test_snapshot_is_immutable_and_cannot_modify_later_records(self):
        store = DiagnosticStore()
        capture = store.begin("Group", "fixture:local")
        before, = store.snapshot()
        with self.assertRaises(FrozenInstanceError):
            before.model = "other"
        capture("content", text="untrusted")
        self.assertIsNone(before.raw_content)
        self.assertEqual(store.snapshot()[0].raw_content, "untrusted")

    def test_metadata_and_error_fields_are_also_bounded(self):
        store = DiagnosticStore()
        capture = store.begin("x" * 20000, "m" * 1000, scan_id="s" * 1000)
        capture("error", text="e" * 20000)
        record, = store.snapshot()
        self.assertLessEqual(len(record.request.encode()), 8 * 1024)
        self.assertLessEqual(len(record.model.encode()), 128)
        self.assertLessEqual(len(record.scan_id.encode()), 128)
        self.assertLessEqual(len(record.error.encode()), 4 * 1024)
        self.assertIn("scan identity", record.truncated_fields)


class TimeoutDiagnosticTests(unittest.TestCase):
    """Timeouts remain explicit in the actual inspector text, with no filesystem work."""

    def test_timeout_identifies_endpoint_phase_and_configured_limit_without_retry(self):
        """Show/chat, send/header/body timeouts retain their cause and cannot yield proposals."""
        from file_assistant.ui.developer_details import diagnostic_summary
        for index, phase, method in ((0, "waiting for response headers", "headers"),
                                     (1, "sending request", "send"),
                                     (1, "waiting for response headers", "headers"),
                                     (1, "reading response body", "body")):
            with self.subTest(index=index, phase=phase):
                store = DiagnosticStore()
                capture = store.begin("Group files", "qwen3:4b")
                fake = connections()
                target = fake[index]
                if method == "body":
                    target.response.read = lambda limit: (_ for _ in ()).throw(socket.timeout("fixture timeout"))
                elif method == "send":
                    target.request = lambda *args, **kw: (_ for _ in ()).throw(socket.timeout("fixture timeout"))
                else:
                    target.getresponse = lambda: (_ for _ in ()).throw(socket.timeout("fixture timeout"))
                with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
                    with self.assertRaises(client.ProposalError) as error:
                        client.request_conversation(manifest(), "Group files", model="qwen3:4b",
                                                    timeout=120, diagnostic=capture)
                record, = store.snapshot()
                text = diagnostic_summary(record)
                path = "/api/show" if index == 0 else "/api/chat"
                self.assertIn(f"POST {path} timed out", str(error.exception))
                self.assertIn(phase, text)
                self.assertIn("120 seconds", text)
                self.assertIn("TimeoutError", text)
                self.assertIsNone(record.proposal_json)
                self.assertIsNone(record.exchanges[-1].response_text)
                self.assertEqual(factory.call_count, index + 1)
                self.assertTrue(all(connection.closed for connection in fake[:index+1]))
                if index == 1:
                    self.assertEqual(record.exchanges[0].status, 200)

    def test_inspector_shows_configured_timeout_before_a_response_exists(self):
        """An in-flight request exposes the socket limit without waiting for failure."""
        from file_assistant.ui.developer_details import diagnostic_summary
        store = DiagnosticStore()
        capture = store.begin("Group files", "qwen3:4b")
        capture("request", path="/api/chat", payload=b"{}", timeout=120.0)
        self.assertIn("Socket I/O timeout: 120 seconds", diagnostic_summary(store.snapshot()[0]))


class ServiceTimeoutTests(unittest.TestCase):
    """The desktop's service forwards trusted timeout configuration to the client."""

    def test_service_default_and_override_reach_both_http_exchanges(self):
        """Exercise real service/client wiring with fake HTTP, without choosing or scanning a folder."""
        from file_assistant.ui.services import Services
        for settings, expected in (({}, 120.0), ({"request_timeout": 45.0}, 45.0)):
            with self.subTest(settings=settings):
                service = Services(**settings)
                fake = connections(json.dumps({"kind": "proposal", "message": "Nothing to move", "moves": []}))
                capture = service.begin_diagnostic("Group", "qwen3:4b", revision=1)
                with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
                    service.converse(manifest(), "Group", model="qwen3:4b", history=(), diagnostic=capture)
                self.assertEqual([call.kwargs["timeout"] for call in factory.call_args_list], [expected, expected])

    def test_invalid_service_timeout_is_rejected_before_networking(self):
        """Making the service timeout configurable does not bypass the client's bounds."""
        from file_assistant.ui.services import Services
        with patch.object(client, "HTTPConnection") as factory:
            for timeout in (True, 0, float("inf"), 301):
                service = Services(request_timeout=timeout)
                with self.assertRaises(client.ProposalError):
                    service.converse(manifest(), "Group", model="qwen3:4b", history=())
            factory.assert_not_called()


class NestedDestinationDiagnosticTests(unittest.TestCase):
    """The real client exposes the same useful rejection to chat and Developer details."""

    def test_excessive_nesting_keeps_raw_reply_and_explanation_without_validation_success(self):
        from file_assistant.ui.developer_details import diagnostic_summary
        reply = {"kind": "proposal", "message": "Suggested project folders", "moves": [
            {"file_id": "f1", "destination_folder": "Projects/Samurai/Sources/Extra"}]}
        store = DiagnosticStore()
        capture = store.begin("Group related files", "fixture:local")
        with patch.object(client, "HTTPConnection", side_effect=connections(json.dumps(reply))), \
                self.assertRaisesRegex(client.ProposalError, "at most 3 components"):
            client.request_conversation(manifest(), "Group related files", model="fixture:local", diagnostic=capture)
        record, = store.snapshot()
        self.assertEqual(json.loads(record.raw_content), reply)
        self.assertIsNone(record.proposal_json)
        self.assertIn("Projects/Samurai", diagnostic_summary(record))
        self.assertIn("No files were moved by this request", diagnostic_summary(record))


    def test_invalid_synthetic_snapshot_blocks_candidate_assessment_before_planning(self):
        """Deferred destination assessment cannot turn an incomplete snapshot into a plan."""
        from pathlib import Path
        from types import SimpleNamespace
        from file_assistant.ui.controller import ConversationController
        from file_assistant.ui.services import Services
        jobs = []
        worker = SimpleNamespace(submit=lambda work, done: jobs.append((work, done)))
        services = Services()
        controller = ConversationController(services, worker)
        # Stand in for an already selected root; no folder is opened or scanned.
        controller.root = Path("C:/SyntheticReviewOnly")
        controller.state = "ready"
        snapshot = SimpleNamespace(scan_id="fixture-scan", manifest=manifest)
        reply = {"kind": "proposal", "message": "Suggested project folders", "moves": [
            {"file_id": "f1", "destination_folder": "Projects/Samurai/Sources/Extra"}]}
        with patch.object(services, "scan", return_value=snapshot), \
                patch.object(services, "plan") as plan, patch.object(services, "execute") as execute, \
                patch.object(client, "HTTPConnection", side_effect=connections(json.dumps(reply))):
            self.assertTrue(controller.send("Group related files"))
            work, done = jobs.pop()
            try:
                result = work()
            except Exception as error:
                done(None, error)
            else:
                done(result, None)
            plan.assert_not_called()
            execute.assert_not_called()
        self.assertEqual(controller.state, "blocked")
        self.assertIsNone(controller.plan)
        self.assertIsNone(controller.confirmation)
        self.assertIn("complete successful scan snapshot", controller.messages[-1][1])
        self.assertIn("No files were moved by this request", controller.messages[-1][1])
        self.assertFalse(controller.open_confirmation("old-plan"))
