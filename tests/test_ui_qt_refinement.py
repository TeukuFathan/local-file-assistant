"""Read-only retained draft presentation after an unsuccessful follow-up."""
from qt_fixtures import QtFixtures
from PySide6.QtWidgets import QPushButton, QLabel


class RetainedDraftViewTests(QtFixtures):
    def test_failed_followup_keeps_folders_visible_without_actionable_controls(self):
        plan = self.review()
        self.services.failure = OSError("Model unavailable")
        self.c.send("Change notes to Finance")
        self.worker.run()
        view = self.view()  # Also works without cached labels from an earlier render.
        text = "\n".join(label.text() for label in view.findChildren(QLabel))
        self.assertIn("Previous draft", text)
        self.assertIn("Docs", text)
        self.assertIn("Pictures", text)
        apply_buttons = [b for b in view.findChildren(QPushButton) if b.text() == "Review and apply"]
        self.assertTrue(apply_buttons)
        self.assertTrue(all(not button.isEnabled() for button in apply_buttons))
        self.assertFalse(self.c.confirm_moves(plan.plan_id))
