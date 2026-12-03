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
    def test_conversation_has_a_subtle_padded_boundary_around_the_messages(self):
        view = self.view()
        QTest.qWait(20)
        image = view.scroll.grab().toImage()
        self.assertEqual(image.pixelColor(image.width() // 2, 0).name(), "#d8dfe9")
        viewport = view.scroll.viewport().geometry()
        self.assertGreaterEqual(viewport.left(), 12)
        self.assertGreaterEqual(viewport.top(), 12)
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

    def test_message_input_has_a_subtle_border_and_a_gentle_focus_outline(self):
        view = self.view()
        view.send_button.setFocus()
        QTest.qWait(20)
        image = view.input.grab().toImage()
        self.assertEqual(image.pixelColor(image.width() // 2, 0).name(), "#d8dfe9")
        view.input.setFocus()
        QTest.qWait(20)
        image = view.input.grab().toImage()
        self.assertEqual(image.pixelColor(image.width() // 2, 0).name(), "#bbb4eb")
        self.assertEqual(view.input.toPlainText(), "")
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
