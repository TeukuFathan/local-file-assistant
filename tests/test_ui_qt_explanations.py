"""UI regression guarantees grouped by qt explanations."""

import unittest
from unittest.mock import patch

# Configure the offscreen Qt platform before importing view widgets.
from qt_fixtures import QtFixtures

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPlainTextEdit, QPushButton


class QtExplanationTests(QtFixtures):
    """Explanation text stays selectable/inert beside Python's exact review."""

    def test_review_card_shows_model_rationale_and_plan_omissions_as_plain_text(self):
        self.services.reply["message"] = "I suggest <b>Docs</b> based on filenames, not file contents."
        self.services.reply["moves"] = self.services.reply["moves"][:1]
        self.review()
        view = self.view()
        texts = [widget.toPlainText() for widget in view.findChildren(QPlainTextEdit) if widget.isReadOnly()]
        self.assertTrue(any("Proposed group Docs: a.txt" in text and
                            "Unchanged by this selection: b.jpg" in text and
                            "<b>Docs</b>" in text for text in texts))
        self.assertIsNone(self.c.confirmation)

    def test_last_result_button_answers_locally_after_cancellation(self):
        plan = self.review()
        self.c.open_confirmation(plan.plan_id)
        self.c.confirm_moves(plan.plan_id)
        self.worker.run()  # Fake executor: cancellation, all operations not started.
        view = self.view()
        with patch.object(self.services, "converse") as converse, \
                patch.object(self.services, "scan") as scan:
            QTest.mouseClick(self.button(view, "Explain last result"), Qt.MouseButton.LeftButton)
            self.application.processEvents()
            self.assertEqual(self.worker.jobs, [])
            converse.assert_not_called()
            scan.assert_not_called()
        self.assertIn("Application-confirmed outcome", self.c.messages[-1][1])
        self.assertIsNone(self.c.plan)
        self.assertFalse(any(button.text() == "Confirm moves" and button.isVisible()
                             for button in view.findChildren(QPushButton)))

    def test_empty_ui_path_displays_no_files_without_http_or_review(self):
        self.ready()
        (self.root / "a.txt").unlink()
        (self.root / "b.jpg").unlink()  # Disposable fixtures only.
        view = self.view()
        with patch.object(self.services, "converse") as converse:
            view.input.setPlainText("Organize remaining files")
            QTest.mouseClick(view.send_button, Qt.MouseButton.LeftButton)
            self.worker.run()
            converse.assert_not_called()
        self.assertEqual(self.c.messages[-1][1], "No files available to organize.")
        self.assertIsNone(self.c.plan)


if __name__ == "__main__":
    unittest.main()
