"""UI regression guarantees grouped by qt explanations."""

import unittest
from unittest.mock import patch

# Configure the offscreen Qt platform before importing view widgets.
from qt_fixtures import QtFixtures

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFrame, QLabel, QPlainTextEdit, QPushButton


class QtExplanationTests(QtFixtures):
    """Explanation text stays selectable/inert beside Python's exact review."""

    # Review sections and the composer remain visually distinct without rich text.
    def test_conversation_is_borderless_and_keeps_a_scrollable_message_body(self):
        self.review()
        view = self.view()
        QTest.qWait(20)
        self.assertEqual(view.scroll.frameWidth(), 0)
        viewport = view.scroll.viewport().geometry()
        self.assertEqual(viewport.left(), 0)
        self.assertEqual(viewport.top(), 0)
        self.assertIs(view.scroll.widget(), view.body)
        self.assertEqual(self.worker.jobs, [])

    def test_explanation_and_exact_actions_have_separate_labelled_surfaces(self):
        self.review()
        view = self.view()
        sections = [frame for frame in view.findChildren(QFrame) if frame.property("role") == "reviewSection"]
        self.assertEqual(len(sections), 2)
        explanation, actions = sections
        self.assertIn("Explanation", [label.text() for label in explanation.findChildren(QLabel)])
        self.assertIn("Action plan", [label.text() for label in actions.findChildren(QLabel)])
        self.assertIn("Proposed group Docs: a.txt", explanation.findChild(QPlainTextEdit).toPlainText())
        text = actions.findChild(QPlainTextEdit)
        self.assertIn("a.txt  ->  Docs/a.txt", text.toPlainText())
        self.assertTrue(text.isReadOnly())
        self.assertLess(explanation.geometry().bottom(), actions.geometry().top())
        self.assertIsNone(self.c.confirmation)

    def test_composer_has_one_boundary_and_keeps_focused_text_local(self):
        """One composer surface replaces the old nested borders."""
        view = self.view()
        image = view.composer_shell.grab().toImage()
        self.assertEqual(image.pixelColor(image.width() // 2, 0).name(), "#bbcbc1")
        view.input.setFocus()
        QTest.keyClicks(view.input, "Organize my projects")
        self.assertEqual(view.input.toPlainText(), "Organize my projects")
        self.assertEqual(self.worker.jobs, [])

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
