"""UI regression guarantees grouped by qt processing."""

import threading
import unittest
from unittest.mock import patch

# Configure the offscreen Qt platform before importing view widgets.
from qt_fixtures import QtFixtures

from file_assistant.ui import SingleWorker
from file_assistant import ollama_client
from file_assistant.diagnostics import emit


class QtProcessingTests(QtFixtures):
    """The busy animation observes actual work; it neither starts nor approves it."""

    def test_idle_queued_review_confirmation_and_local_explanations_have_no_loading_indicator(self):
        self.ready()
        view = self.view()
        self.assertFalse(view.processing.isVisible())
        self.c.send("Explain the last result")
        self.assertEqual(self.worker.jobs, [])
        self.assertFalse(view.processing.isVisible())
        self.c.send("Organize files")
        self.assertTrue(self.c.busy)
        self.assertFalse(view.processing.isVisible())  # Fake worker has not started yet.
        self.worker.run()
        self.assertFalse(view.processing.isVisible())
        self.c.open_confirmation(self.c.plan.plan_id)
        self.assertFalse(view.processing.isVisible())
        self.assertFalse((self.root / "Docs").exists())

    def test_animation_appears_during_real_worker_activity_and_hides_on_success_or_failure(self):
        self.ready()
        self.c.worker = SingleWorker()
        view = self.view()
        for fail in (False, True):
            with self.subTest(fail=fail):
                started, release = threading.Event(), threading.Event()

                def converse(*args, **kwargs):
                    started.set()
                    if not release.wait(5):
                        raise TimeoutError("Test did not release work")
                    if fail:
                        raise OSError("Synthetic model failure")
                    return self.services.reply

                with patch.object(self.services, "converse", side_effect=converse):
                    try:
                        self.c.send("Organize files")
                        self.assertTrue(started.wait(2))
                        view._poll()  # Refresh even when no completion was delivered.
                        self.assertTrue(self.c.is_processing())
                        self.assertTrue(view.processing.isVisible())
                        self.assertEqual((view.processing_bar.minimum(), view.processing_bar.maximum()), (0, 0))
                        self.assertEqual(view.processing_text.text(), "Waiting for local Ollama...")
                        self.assertIsNone(self.c.confirmation)
                    finally:
                        release.set()
                    self.wait_idle()
                    self.assertFalse(self.c.is_processing())
                    self.assertFalse(view.processing.isVisible())
                    self.assertEqual(self.c.state, "blocked" if fail else "reviewable")

    def test_cancelled_work_keeps_waiting_indicator_until_actual_completion(self):
        self.ready()
        self.c.worker = SingleWorker()
        view = self.view()
        started, release = threading.Event(), threading.Event()

        def converse(*args, **kwargs):
            started.set()
            release.wait(5)
            return self.services.reply

        with patch.object(self.services, "converse", side_effect=converse):
            try:
                self.c.send("Organize files")
                self.assertTrue(started.wait(2))
                self.c.cancel()
                view._poll()
                self.assertTrue(view.processing.isVisible())
                self.assertIn("Stopping", view.processing_text.text())
                self.assertIsNone(self.c.plan)
            finally:
                release.set()
            self.wait_idle()
        self.assertFalse(view.processing.isVisible())
        self.assertIsNone(self.c.plan)  # Late cancelled reply cannot restore cards/approval.
        self.assertIsNone(self.c.confirmation)

    # The assistant-style activity panel sits after chat and before the composer.
    def test_processing_panel_is_below_chat_and_before_input(self):
        view = self.view()
        layout = view.stage.parentWidget().layout()
        self.assertLess(layout.indexOf(view.stage), layout.indexOf(view.processing))
        self.assertLess(layout.indexOf(view.processing), layout.indexOf(view.input.parentWidget()))
        self.assertIsNone(view.processing.property("role"))
        self.assertEqual(view.processing_heading.text(), "Assistant")

    # Actual client events advance the display; raw content is never copied into it.
    def test_live_status_uses_transport_stages_and_preserves_diagnostics(self):
        self.ready()
        self.c.worker = SingleWorker()
        view = self.view()
        phases = [
            ("request", "/api/show", "Checking local model..."),
            ("sent", "/api/chat", "Waiting for Ollama's reply..."),
            ("response", "/api/chat", "Checking Ollama's response..."),
        ]
        started = [threading.Event() for _ in phases]
        release = [threading.Event() for _ in phases]
        observed = []

        def converse(*args, diagnostic=None, **kwargs):
            for index, (event, path, _) in enumerate(phases):
                emit(diagnostic, event, path=path, payload=b"{}", timeout=120,
                     body=b'{"thinking":"untrusted internal text"}')
                emit(diagnostic, "content", text="untrusted internal text")
                started[index].set()
                if not release[index].wait(5):
                    raise TimeoutError("Test did not release stage")
            return self.services.reply

        def capture(event, **fields):
            observed.append((event, fields))

        with patch.object(self.services, "begin_diagnostic", return_value=capture), \
                patch.object(self.services, "converse", side_effect=converse):
            try:
                self.c.send("Organize files")
                for index, (_, _, expected) in enumerate(phases):
                    self.assertTrue(started[index].wait(2))
                    view._poll()
                    self.assertTrue(view.processing.isVisible())
                    self.assertEqual(view.processing_text.text(), expected)
                    self.assertNotIn("untrusted", view.processing_text.text())
                    release[index].set()
            finally:
                for event in release:
                    event.set()
            self.wait_idle()
        self.assertTrue(any(event == "response" and fields["body"] == b'{"thinking":"untrusted internal text"}'
                            for event, fields in observed))
        self.assertFalse(view.processing.isVisible())
        self.assertIsNone(self.c.confirmation)

    def test_disabled_diagnostics_stays_none_and_keeps_generic_model_wait_status(self):
        self.ready()
        seen = []

        def converse(*args, diagnostic=None, **kwargs):
            self.assertIsNone(diagnostic)  # Do not enable extra HTTP error-body reads.
            seen.append(self.c.processing_status())
            return self.services.reply

        with patch.object(self.services, "begin_diagnostic", return_value=None), \
                patch.object(self.services, "converse", side_effect=converse):
            self.c.send("Organize files")
            self.worker.run()
        self.assertEqual(seen, ["Waiting for local Ollama..."])
        self.assertEqual(self.c.state, "reviewable")

    def test_scan_validation_and_planning_report_the_stage_actually_running(self):
        self.ready()
        stages = []
        scan, planner, validate = self.services.scan, self.services.plan, ollama_client.parse_candidate_proposal

        def scan_with_status(root):
            stages.append(self.c.processing_status())
            return scan(root)

        def plan_with_status(*args, **kwargs):
            stages.append(self.c.processing_status())
            return planner(*args, **kwargs)

        def validate_with_status(*args, **kwargs):
            if self.c.processing_status() == "Validating suggestion...":
                stages.append(self.c.processing_status())
            return validate(*args, **kwargs)

        with patch.object(self.services, "scan", side_effect=scan_with_status), \
                patch.object(ollama_client, "parse_candidate_proposal", side_effect=validate_with_status), \
                patch.object(self.services, "plan", side_effect=plan_with_status):
            self.c.send("Organize files")
            self.worker.run()
        self.assertEqual(stages, ["Scanning filenames...", "Validating suggestion...", "Preparing move review..."])
        self.assertEqual(self.c.processing_status(), "")


if __name__ == "__main__":
    unittest.main()
