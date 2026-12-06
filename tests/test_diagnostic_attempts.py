"""Per-attempt diagnostics preserve rejected evidence without changing inference."""
import json
import unittest
from unittest.mock import patch
from file_assistant import ollama_client as client
from file_assistant.diagnostics import DiagnosticStore
from file_assistant.ui.developer_details import diagnostic_summary
from test_ollama_client import connections, manifest


class AttemptDiagnosticsTests(unittest.TestCase):
    def run_request(self, fake):
        store=DiagnosticStore()
        capture=store.begin("Organize", "qwen3.5:9b")
        with patch.object(client,"HTTPConnection",side_effect=fake):
            try:
                result=client.request_conversation(manifest(),"Organize",model="qwen3.5:9b",diagnostic=capture)
            except client.ProposalError:
                result=None
        return store.snapshot()[0],result

    def test_incomplete_completion_keeps_raw_content_usage_settings_and_traceback(self):
        raw='{"kind":"proposal","message":"unfinished","moves":['
        envelope={"message":{"role":"assistant","content":raw},"done":True,"done_reason":"length",
                  "prompt_eval_count":123,"eval_count":2048,"total_duration":5000000000}
        fake=connections(envelope=envelope)
        record,result=self.run_request(fake)
        item=record.exchanges[-1]
        self.assertIsNone(result)
        self.assertEqual(item.raw_content,raw)
        settings=json.loads(item.request_details)
        self.assertEqual(settings["model"],"qwen3.5:9b")
        self.assertEqual(settings["options"]["temperature"],0)
        self.assertEqual(settings["generation_limit"],2048)
        self.assertIs(settings["thinking_configuration"],False)
        self.assertGreater(settings["request_bytes"],0)
        self.assertGreater(settings["context_bytes"],0)
        self.assertIn("not specified",settings["context_window"])
        usage=json.loads(item.response_details)
        self.assertEqual(usage["done_reason"],"length")
        self.assertEqual(usage["prompt_eval_count"],123)
        self.assertEqual(usage["eval_count"],2048)
        self.assertGreaterEqual(item.elapsed_seconds,0)
        self.assertIn("Incomplete or remote completion rejected",item.error)
        self.assertIn("done_reason",item.validation_condition)
        self.assertIn("Traceback",item.traceback_text)
        full=diagnostic_summary(record,include_raw=True)
        self.assertIn(item.request_json,full)
        self.assertIn(item.response_text,full)
        self.assertIn("Traceback",full)
        self.assertIn("generation_limit",full)

    def test_malformed_retry_results_remain_distinct(self):
        first=connections('{"moves":broken')
        reply={"kind":"proposal","message":"I suggest no moves.","moves":[]}
        second=connections(json.dumps(reply))
        record,result=self.run_request(first+second)
        one,two=record.exchanges[1],record.exchanges[3]
        self.assertEqual(one.raw_content,'{"moves":broken')
        self.assertEqual(two.raw_content,json.dumps(reply))
        self.assertIn("MalformedJSONError",one.error)
        self.assertIn("Traceback",one.traceback_text)
        self.assertIsNone(two.error)
        self.assertEqual(two.result,"Validated proposal")
        self.assertEqual(result,reply)
        self.assertIn("attempt 1",diagnostic_summary(record))
        self.assertIn("attempt 2",diagnostic_summary(record))

    def test_rejected_http_body_is_observed_before_status_validation(self):
        fake=connections()
        fake[-1].response.status=400
        fake[-1].response.body=json.dumps({"message":{"content":"rejected content"},"eval_count":7}).encode()
        record,result=self.run_request(fake)
        self.assertIsNone(result)
        self.assertEqual(record.exchanges[-1].raw_content,"rejected content")
        self.assertEqual(json.loads(record.exchanges[-1].response_details)["eval_count"],7)
        self.assertIn("HTTP",record.exchanges[-1].validation_condition)

    def test_clear_and_eviction_cannot_be_undone_by_attempt_telemetry(self):
        store=DiagnosticStore();capture=store.begin("Old", "fixture:local")
        capture("request",path="/api/chat",payload=b'{}')
        store.clear()
        capture("http_finished",path="/api/chat",elapsed_seconds=1)
        capture("error",text="late",traceback_text="late")
        self.assertEqual(store.snapshot(),())

    def test_tracebacks_and_check_text_are_bounded_and_marked(self):
        from file_assistant.diagnostics import MAX_ERROR_BYTES, report_error
        store=DiagnosticStore();capture=store.begin("Organize","fixture:local")
        capture("request",path="/api/chat",payload=b'{}')
        capture("check",path="/api/chat",text="x"*(MAX_ERROR_BYTES+1))
        try:
            raise ValueError("bad "*(MAX_ERROR_BYTES+1))
        except ValueError as exc:
            report_error(capture,exc)
        record=store.snapshot()[0];item=record.exchanges[-1]
        for value in (record.error,record.traceback_text,item.validation_condition):
            self.assertLessEqual(len(value.encode()),MAX_ERROR_BYTES)
        self.assertTrue(record.truncated_fields)
        self.assertIn("TRUNCATED",diagnostic_summary(record,include_raw=True))

    def test_capture_does_not_change_the_exact_inference_request(self):
        reply={"kind":"proposal","message":"Review only.","moves":[]}
        requests=[]
        for capture in (None, DiagnosticStore().begin("Organize","fixture:local")):
            fake=connections(json.dumps(reply))
            with patch.object(client,"HTTPConnection",side_effect=fake):
                result=client.request_conversation(manifest(),"Organize",model="fixture:local",diagnostic=capture)
            requests.append(fake[-1].requests[0][4])
            self.assertEqual(result,reply)
        self.assertEqual(requests[0],requests[1])
