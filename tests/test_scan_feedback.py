"""Scan failure explanations; fixtures only, no Ollama or file mutations."""

from dataclasses import replace
from unittest.mock import patch

from ui_fixtures import ControllerFixtures
from file_assistant.models import ScanResult
from file_assistant.scanning import scan_files
from file_assistant.ui.developer_details import diagnostic_summary


class ManifestFailureTests(ControllerFixtures):
    # manifest(): reject partial evidence and preserve the recorded cause.
    def test_manifest_reports_path_and_reason(self):
        snapshot = scan_files(self.root)
        snapshot = replace(snapshot, result=ScanResult((), ("linked-folder: Junctions are not allowed.",), False))
        with self.assertRaises(ValueError) as caught:
            snapshot.manifest()
        self.assertIn("linked-folder: Junctions are not allowed.", str(caught.exception))

    def test_cancelled_scan_explains_cancellation(self):
        snapshot = replace(scan_files(self.root), result=ScanResult((), (), True))
        with self.assertRaises(ValueError) as caught:
            snapshot.manifest()
        self.assertIn("cancelled", str(caught.exception).lower())

    def test_many_errors_are_bounded_and_omissions_are_visible(self):
        errors = tuple(f"file-{i}: Permission denied" for i in range(25))
        snapshot = replace(scan_files(self.root), result=ScanResult((), errors, False))
        with self.assertRaises(ValueError) as caught:
            snapshot.manifest()
        text = str(caught.exception)
        self.assertIn(errors[0], text)
        self.assertIn("15 additional scan errors", text)
        self.assertNotIn(errors[-1], text)


class ScanFeedbackTests(ControllerFixtures):
    # send()/rescan(): explain the failure without model contact or approval.
    def test_request_and_rescan_show_actual_error_and_reject_old_approval(self):
        for action in ("send", "rescan"):
            with self.subTest(action=action):
                plan = self.review()
                self.c.open_confirmation(plan.plan_id)
                snapshot = replace(scan_files(self.root), result=ScanResult(
                    (), ("example.txt: Access is denied.",), False))
                with (
                    patch.object(self.services, "scan", return_value=snapshot),
                    patch.object(self.services, "converse") as model,
                    patch.object(self.services, "execute") as execute,
                ):
                    if action == "send":
                        self.c.send("Organize files")
                    else:
                        self.c.rescan()
                    self.worker.run()
                model.assert_not_called()
                execute.assert_not_called()
                text = self.c.messages[-1][1]
                self.assertIn("example.txt: Access is denied.", text)
                self.assertIn("Choose a smaller folder", text)
                self.assertIn("No files were moved", text)
                self.assertNotIn("three destination", text)
                self.assertNotIn("installed model", text)
                self.assertEqual(self.c.state, "blocked")
                self.assertIsNone(self.c.plan)
                self.assertIsNone(self.c.confirmation)
                self.assertFalse(self.c.confirm_moves(plan.plan_id))

    def test_diagnostics_preserve_scan_reason_and_explain_http(self):
        self.ready()
        # A real bounded scan fails before any model call.
        with patch.object(self.services, "scan", side_effect=lambda root: scan_files(root, max_entries=1)):
            self.c.send("Organize files")
            self.worker.run()
        record = self.services.diagnostics.snapshot()[-1]
        text = diagnostic_summary(record)
        self.assertIn("Directory entry limit exceeded (1)", text)
        self.assertIn("communicates with local Ollama", text)
        self.assertEqual(record.exchanges, ())
        self.assertEqual(self.services.calls, [])
