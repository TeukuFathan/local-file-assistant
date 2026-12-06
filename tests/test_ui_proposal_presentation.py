"""Conversational proposal summary uses Python facts and hides repeated rationale."""
from unittest.mock import patch
from qt_fixtures import QtFixtures
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton
from PySide6.QtTest import QTest


class ProposalPresentationTests(QtFixtures):
    def test_summary_uses_validated_counts_and_rationale_appears_only_in_disclosure(self):
        rationale = "I moved 999 files into 800 folders. " + "A long explanation. " * 20
        self.services.reply["message"] = rationale
        self.review()
        view = self.view()
        texts = [w.toPlainText() for w in view.findChildren(QPlainTextEdit) if w.isVisible()]
        self.assertNotIn(rationale, texts)
        self.assertTrue(any("2 files" in text and "2 folders" in text for text in texts))
        labels = [w.text() for w in view.findChildren(QLabel) if w.isVisible()]
        self.assertIn("Assistant", labels)
        self.assertIn("Suggested organization", labels)
        self.assertIn("No changes applied yet", labels)
        self.assertFalse(any("MOVE REVIEW" in label or "unverified" in label for label in labels))
        header = next(w for w in view.findChildren(QPushButton) if w.objectName() == "proposalExplanation")
        self.assertEqual(header.text(), "Why these changes?")
        self.assertFalse(header.isChecked())
        header.click()
        self.application.processEvents()
        self.assertEqual(sum(w.text() == rationale for w in view.findChildren(QLabel) if w.isVisible()), 1)
        self.assertIsNone(self.c.confirmation)
        self.assertEqual(self.worker.jobs, [])

    def test_summary_and_card_share_one_surface_and_stale_controls_remain_disabled(self):
        self.review()
        view = self.view()
        headers = [w for w in view.findChildren(QLabel) if w.text() == "Suggested organization"]
        card = headers[0].parentWidget()
        # Assistant summary is adjacent in the same surface, without another message gap.
        self.assertTrue(any("2 files" in w.toPlainText() for w in card.findChildren(QPlainTextEdit)))
        old = self.c.plan
        self.c.send("Different groups")
        self.worker.run()
        self.application.processEvents()
        self.assertFalse(self.c.confirm_moves(old.plan_id))
        view.developer_action.trigger()
        self.assertIn("Superseded", view.developer_details.review_states.text())

    def test_empty_proposal_hides_duplicate_explanation_without_creating_a_plan(self):
        self.ready()
        explanation = "I propose leaving these uncertain files unchanged."
        self.services.reply = {"kind": "proposal", "message": explanation, "moves": []}
        self.c.send("Organize")
        self.worker.run()
        view = self.view()
        texts = [w.toPlainText() for w in view.findChildren(QPlainTextEdit) if w.isVisible()]
        self.assertFalse(any(explanation in text for text in texts))
        self.assertEqual(self.c.state, "ready")
        self.assertIsNone(self.c.plan)
        header = next(w for w in view.findChildren(QPushButton) if w.objectName() == "proposalExplanation")
        header.click()
        self.application.processEvents()
        self.assertEqual(sum(w.text() == explanation for w in view.findChildren(QLabel) if w.isVisible()), 1)
        self.assertFalse(any(w.isEnabled() and w.text() == "Review and apply" for w in view.findChildren(QPushButton)))
