"""One malformed-assistant JSON retry; no filesystem or live model requests."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from file_assistant import ollama_client as client
from file_assistant.diagnostics import DiagnosticStore
from test_ollama_client import connections, manifest

VALID = {"kind": "proposal", "message": "I suggest Documents.", "moves": [{"file_id": "f1", "destination_folder": "Documents"}]}
MALFORMED = '{"kind":"proposal","message":"I suggest Documents.","moves":[{"file_id":"f1","destination_folder":"Documents"},]}'


class JSONRetryTests(unittest.TestCase):
    # request_conversation: retry only syntax/duplicate-key parsing of assistant text.
    def request(self, contents):
        fake = [connection for text in contents for connection in connections(text)]
        store = DiagnosticStore()
        capture = store.begin("Organize", "qwen3.5:9b")
        with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
            reply = client.request_conversation(manifest(), "Organize", model="qwen3.5:9b", diagnostic=capture)
        return reply, fake, store.snapshot()[0], factory.call_count

    def test_trailing_comma_is_rejected_then_fresh_valid_reply_is_strictly_parsed(self):
        reply, fake, record, calls = self.request([MALFORMED, json.dumps(VALID)])
        self.assertEqual(reply, VALID)
        self.assertEqual(calls, 4)
        self.assertEqual(len(record.exchanges), 4)
        self.assertIn(MALFORMED, record.exchanges[1].response_text.replace('\\"', '"'))
        self.assertTrue(record.retry_reason)
        self.assertIsNone(record.error)
        self.assertNotIn(MALFORMED, fake[3].requests[0][4].decode())
        self.assertEqual(json.loads(fake[1].requests[0][2]["messages"][1]["content"]),
                         json.loads(fake[3].requests[0][2]["messages"][1]["content"]))

    def test_second_malformed_reply_stops_after_one_retry(self):
        fake = connections(MALFORMED) + connections(MALFORMED)
        with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
            with self.assertRaisesRegex(client.ProposalError, "after one automatic retry"):
                client.request_conversation(manifest(), "Organize", model="qwen3.5:9b")
        self.assertEqual(factory.call_count, 4)

    def test_retried_unknown_ids_and_unsafe_destinations_are_never_accepted(self):
        for move in ({"file_id":"unknown","destination_folder":"Documents"},
                     {"file_id":"f1","destination_folder":"../escape"}):
            bad = {**VALID, "moves":[move]}
            fake = connections(MALFORMED) + connections(json.dumps(bad))
            with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
                with self.assertRaises(client.ProposalError):
                    client.request_conversation(manifest(), "Organize", model="qwen3.5:9b")
            self.assertEqual(factory.call_count, 4)

    def test_structural_validation_and_http_failures_do_not_trigger_retry(self):
        for content in (json.dumps({**VALID, "moves":[{"file_id":"bad","destination_folder":"Documents"}]}),):
            fake=connections(content)
            with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
                with self.assertRaises(client.ProposalError):
                    client.request_conversation(manifest(), "Organize", model="qwen3.5:9b")
            self.assertEqual(factory.call_count, 2)
        fake=connections()
        fake[1].response.body=b'{"message":broken'
        with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
            with self.assertRaises(client.ProposalError):
                client.request_conversation(manifest(), "Organize", model="qwen3.5:9b")
        self.assertEqual(factory.call_count,2)

    def test_actual_qwen_extra_data_regression_is_never_repaired(self):
        raw = (Path(__file__).parent / "fixtures/qwen35-extra-json.txt").read_text(encoding="utf-8")
        with self.assertRaisesRegex(client.ProposalError, "Invalid or ambiguous JSON"):
            client._load_json(raw)
        result, fake, record, count = self.request([raw, json.dumps(VALID)])
        self.assertEqual(result, VALID)
        self.assertEqual(count, 4)
        self.assertIn("Extra data", record.retry_reason)

    def test_retry_timeout_and_duplicate_keys_stop_without_a_third_attempt(self):
        import socket
        duplicate = '{"kind":"proposal","message":"A","message":"B","moves":[]}'
        for timeout in (False, True):
            fake = connections(MALFORMED) + connections(duplicate)
            if timeout:
                fake[-1].getresponse = lambda: (_ for _ in ()).throw(socket.timeout("fixture"))
            with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
                with self.assertRaises(client.ProposalError):
                    client.request_conversation(manifest(), "Organize", model="qwen3.5:9b")
            self.assertEqual(factory.call_count, 4)

    def test_legacy_proposal_entry_point_has_same_single_retry_limit(self):
        fake = connections('{"moves":[}') + connections('{"moves":[]}')
        with patch.object(client, "HTTPConnection", side_effect=fake) as factory:
            result = client.request_proposal(manifest(), model="qwen3.5:9b")
        self.assertEqual(result, {"moves": []})
        self.assertEqual(factory.call_count, 4)


from ui_fixtures import ControllerFixtures


class JSONRetryPlanBoundaryTests(ControllerFixtures):
    # A parsed retry is still only a proposal; fresh planning checks remain mandatory.
    def test_source_change_during_retry_blocks_before_review_or_execution(self):
        from file_assistant.ui import ConversationController, Services
        self.c = ConversationController(Services(self.area / "state"), self.worker)
        self.ready()
        fake = connections(MALFORMED) + connections(json.dumps(VALID))
        calls = []
        def connection(*args, **kwargs):
            if len(calls) == 2:
                (self.root / "a.txt").write_bytes(b"changed disposable source")
            value = fake[len(calls)]
            calls.append(value)
            return value
        with patch.object(client, "HTTPConnection", side_effect=connection):
            self.c.send("Organize")
            self.worker.run()
        self.assertEqual(len(calls), 4)
        self.assertEqual(self.c.state, "blocked")
        self.assertIsNone(self.c.plan)
        self.assertIsNone(self.c.confirmation)
        self.assertFalse((self.root / "Documents").exists())
