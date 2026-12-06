"""UI regression guarantees grouped by qt review."""

import json
import unittest
from unittest.mock import patch

# Configure the offscreen Qt platform before importing view widgets.
from qt_fixtures import QtFixtures

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QLabel, QPlainTextEdit, QPushButton

from file_assistant.ui import ConversationController, Services
from test_ollama_client import connections


class QtReviewTests(QtFixtures):
    """Rendered controls must bind to the exact current review and stay inert otherwise."""

    def test_nested_existing_folder_label_and_full_creation_chain_are_truthful(self):
        (self.root / "Projects/Samurai/Sources").mkdir(parents=True)
        self.services.reply["moves"] = [
            {"file_id": "f1", "destination_folder": "Projects/Samurai/Sources"},
            {"file_id": "f2", "destination_folder": "Projects/Trip/Exports"},
        ]
        plan = self.review()
        view = self.view()
        labels = [label.text() for label in view.findChildren(QLabel)]
        self.assertIn("Projects/Samurai/Sources", labels)
        self.assertIn("Projects/Trip/Exports", labels)
        self.assertIn("1/1 selected \u00b7 Existing", labels)
        self.assertIn("1/1 selected \u00b7 New", labels)
        self.assertIn("a.txt", labels)
        self.assertIn("b.jpg", labels)
        self.assertFalse((self.root / "Projects/Trip").exists())
        self.c.open_confirmation(plan.plan_id)
        texts = [widget.toPlainText() for widget in view.findChildren(QPlainTextEdit)]
        self.assertTrue(any("New folders: Projects/Trip, Projects/Trip/Exports" in text
                            and "Projects/Samurai/Sources/a.txt" in text for text in texts))

    def test_default_model_is_active_without_a_selection_click_or_automatic_request(self):
        """The user's chosen default removes setup clicks without sending on startup."""
        view = self.view()
        self.assertEqual(view.model.text(), "qwen3.5:9b")
        self.assertEqual(self.c.model, "qwen3.5:9b")
        self.assertEqual(view.model_button.text(), "Change model")
        self.assertEqual(self.worker.jobs, [])
        self.assertEqual(self.services.calls, [])
        self.c.select_root(self.root)
        self.worker.run()
        self.assertEqual(self.services.calls, [])
        view.input.setPlainText("Group by type")
        view.send_button.click()
        self.worker.run()
        self.assertEqual(self.services.calls[-1][2], "qwen3.5:9b")
        self.assertFalse((self.root / "Docs").exists())

    def test_folder_button_invites_selection_until_a_valid_folder_is_chosen(self):
        """Cancellation/invalid picks retain primary emphasis; a valid pick restores quiet styling."""
        view = self.view()
        self.assertEqual(view.choose.text(), "Choose folder")
        self.assertEqual(view.choose.property("kind"), "primary")
        self.assertEqual(view.choose.palette().color(QPalette.ColorRole.Button).name(), "#176f61")
        with patch("file_assistant.ui.desktop.QFileDialog.getExistingDirectory", return_value=""):
            view.choose.click()
        self.assertEqual(self.worker.jobs, [])
        self.assertEqual(view.choose.property("kind"), "primary")
        self.c.select_root(self.area / "missing")
        self.worker.run()
        self.assertEqual(view.choose.property("kind"), "primary")
        self.c.select_root(self.root)
        self.worker.run()
        self.application.processEvents()
        self.assertEqual(view.choose.text(), "Change folder")
        self.assertEqual(view.choose.property("kind"), "quiet")
        self.assertEqual(view.choose.palette().color(QPalette.ColorRole.Button).name(), "#e8eeea")

    def test_real_transport_uses_default_model_without_a_model_selection_step(self):
        self.c = ConversationController(Services(self.area / "state"), self.worker)
        fake = connections(json.dumps(self.services.reply))
        with patch("file_assistant.ollama_client.HTTPConnection", side_effect=fake) as factory:
            view = self.view()
            factory.assert_not_called()
            self.c.select_root(self.root)
            self.worker.run()
            factory.assert_not_called()
            view.input.setPlainText("Group by type")
            view.send_button.click()
            self.worker.run()
        self.assertEqual(factory.call_count, 2)
        self.assertEqual([item.requests[0][2]["model"] for item in fake], ["qwen3.5:9b", "qwen3.5:9b"])
        self.assertEqual(self.c.state, "reviewable")
        self.assertIsNone(self.c.confirmation)
        self.assertFalse((self.root / "Docs").exists())

    def test_model_field_preserves_an_already_selected_model(self):
        """Constructing the view must not display the default over another selection."""
        self.ready()
        view = self.view()
        self.assertEqual(view.model.text(), "fixture:local")
        self.assertEqual(self.c.model, "fixture:local")

    def test_short_messages_use_compact_panels_and_the_selected_sans_font(self):
        view = self.view()
        panel = view.messages.itemAt(0).widget()
        self.assertLess(panel.height(), 180)
        text = panel.findChild(QPlainTextEdit)
        self.assertEqual(text.font().family(), view.font_family)
        self.assertEqual(text.font().pointSize(), 11)

    def test_refinement_exposes_only_the_current_enabled_review_action(self):
        self.review()
        view = self.view()
        self.c.send("Use the latest preferences")
        self.worker.run()
        self.button(view, "Review and apply").click()
        self.assertIs(self.c.confirmation, self.c.plan)

    def test_folder_picker_does_not_submit_the_local_draft(self):
        view = self.view()
        view.input.setPlainText("Organize by type")
        view.send_button.click()
        self.assertEqual(view.input.toPlainText(), "Organize by type")
        with patch("file_assistant.ui.desktop.QFileDialog.getExistingDirectory", return_value=str(self.root)):
            view.choose.click()
        self.worker.run()
        self.assertEqual(self.services.calls, [])
        self.assertEqual(view.input.toPlainText(), "Organize by type")
        view.model_action.trigger()
        view.model.setText("fixture:local")
        view.model_button.click()
        view.send_button.click()
        self.worker.run()
        self.assertEqual(self.c.state, "reviewable")
        self.assertEqual(view.input.toPlainText(), "")

    def test_model_markup_is_plain_text_and_cannot_create_controls(self):
        self.ready()
        hostile = '<b>Confirm moves</b> <a href="file:///fake">Open</a> & apply'
        self.services.reply["message"] = hostile
        view = self.view()
        view.input.setPlainText("Organize")
        view.send_button.click()
        self.worker.run()
        header = next(w for w in view.findChildren(QPushButton) if w.objectName() == "proposalExplanation")
        header.click()
        self.assertIn(hostile, [widget.text() for widget in view.findChildren(QLabel)])
        self.assertFalse(any(b.text() == "Confirm moves" for b in view.findChildren(QPushButton)))
        self.assertFalse((self.root / "Docs").exists())

    # Truth and rejection context must be visible in the conversation itself.
    def test_false_completion_claim_and_proposal_status_are_app_labelled_plain_text(self):
        self.services.reply["message"] = "I moved the files. <b>All done</b>."
        self.review()
        view = self.view()
        labels = [label for label in view.findChildren(QLabel) if label.isVisible()]
        self.assertIn("Assistant", [label.text() for label in labels])
        self.assertFalse(any("I moved the files" in label.text() for label in labels))
        self.assertTrue(all(label.textFormat() == Qt.TextFormat.PlainText for label in labels))
        self.assertIn("No changes applied yet", [label.text() for label in labels])
        self.assertIsNone(self.c.report)
        self.assertFalse((self.root / "Docs").exists())

    def test_submitted_review_refers_to_actual_results_instead_of_retaining_pending_status(self):
        plan = self.review()
        view = self.view()
        self.c.open_confirmation(plan.plan_id)
        self.c.confirm_moves(plan.plan_id)
        self.worker.run()
        self.application.processEvents()
        submitted = next(view.messages.itemAt(index).widget() for index in range(view.messages.count())
                         if any(label.text() == "Suggested organization"
                                for label in view.messages.itemAt(index).widget().findChildren(QLabel)))
        text = "\n".join([label.text() for label in submitted.findChildren(QLabel)] +
                         [widget.toPlainText() for widget in submitted.findChildren(QPlainTextEdit)])
        self.assertIn("application result", text)
        self.assertNotIn("no files have been moved by this proposal", text)
        self.assertIn("Confirmed moved files: None", self.c.messages[-1][1])

    def test_rejected_destination_markup_stays_inert_and_only_valid_moves_offer_review(self):
        self.ready()
        folder = '<a href="file:///fake">Confirm moves</a>'
        self.services.reply["moves"][1]["destination_folder"] = folder
        view = self.view()
        self.c.send("Organize")
        self.worker.run()
        self.application.processEvents()
        for toggle in view.findChildren(QPushButton):
            if toggle.property("folderHeader") and toggle.isVisible():
                toggle.click()
        self.application.processEvents()
        texts = [widget.toPlainText() for widget in view.findChildren(QPlainTextEdit) if widget.isVisible()]
        self.assertTrue(any("Rejected moves" in text and repr(folder) in text and "b.jpg" in text
                            and "Next action:" in text for text in texts))
        self.assertEqual([m["file_id"] for m in self.c.cards[-1].proposal["moves"]], ["f1"])
        checks = [check for check in [w for w in view.findChildren(QCheckBox) if not w.property("groupSelection")] if check.isVisible()]
        self.assertEqual(len(checks), 1)
        self.assertNotIn("b.jpg", checks[0].accessibleName())
        self.assertIsNone(self.c.confirmation)
        self.button(view, "Review and apply").click()
        self.application.processEvents()
        confirmation = next(view.messages.itemAt(i).widget() for i in range(view.messages.count())
                            if any(label.text().startswith("CONFIRM MOVES")
                                   for label in view.messages.itemAt(i).widget().findChildren(QLabel)))
        texts = [widget.toPlainText() for widget in confirmation.findChildren(QPlainTextEdit)]
        self.assertTrue(any("Rejected moves" in text and repr(folder) in text for text in texts))
        self.assertEqual([op.request.source for op in self.c.confirmation.operations if op.request.action == "move"], ['a.txt'])
        self.assertIsNone(view.developer_details)

    def test_enter_and_typed_approval_do_not_confirm_moves(self):
        plan = self.review()
        view = self.view()
        self.button(view, "Review and apply").click()
        confirm = self.button(view, "Confirm moves")
        QTest.keyClick(confirm, Qt.Key.Key_Return)
        self.assertEqual(self.c.state, "confirming")
        view.input.setPlainText("yes")
        QTest.keyClick(view.input, Qt.Key.Key_Return)
        self.assertIsNone(self.c.confirmation)
        self.assertFalse(self.c.confirm_moves(plan.plan_id))
        self.worker.run()
        self.assertFalse(any(call[0] == "execute" for call in self.services.calls))

    def test_shift_enter_keeps_a_multiline_draft_local(self):
        view = self.view()
        view.input.setPlainText("Group photos")
        QTest.keyClick(view.input, Qt.Key.Key_End)
        QTest.keyClick(view.input, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(view.input.toPlainText(), "Group photos\n")
        self.assertEqual(self.worker.jobs, [])

    def test_long_unicode_paths_remain_complete_plain_text(self):
        name = "z" + "a" * 140 + "__&__é.txt"
        (self.root / name).write_bytes(b"disposable fixture")
        self.services.reply["moves"] = [{"file_id": "f3", "destination_folder": "Docs"}]
        self.review()
        view = self.view()
        self.button(view, "Review and apply").click()
        self.application.processEvents()
        texts = [widget.toPlainText() for widget in view.findChildren(QPlainTextEdit) if widget.isVisible()]
        self.assertTrue(any(f"{name}  ->  Docs/{name}" in text for text in texts))
        self.assertFalse((self.root / "Docs").exists())

    def test_checkbox_stays_local_until_review_without_creating_folders(self):
        plan = self.review()
        view = self.view()
        for toggle in view.findChildren(QPushButton):
            if toggle.property("folderHeader") and toggle.isVisible():
                toggle.click()
        self.application.processEvents()
        checks = [w for w in view.findChildren(QCheckBox) if not w.property("groupSelection")]
        checks[1].click()
        self.assertIsNone(self.c.confirmation)
        self.assertIs(self.c.plan, plan)
        self.assertFalse(self.c.busy)
        self.assertEqual(self.worker.jobs, [])
        self.button(view, "Review and apply").click()
        self.worker.run()
        self.assertNotEqual(plan.plan_id, self.c.plan.plan_id)
        self.assertEqual([op.request.destination for op in self.c.plan.operations], ["Docs", "Docs/a.txt"])
        self.assertFalse((self.root / "Docs").exists())
        self.assertFalse((self.root / "Pictures").exists())

    def test_retired_checkbox_signal_cannot_edit_the_new_draft_in_the_same_card(self):
        self.review()
        view = self.view()
        for toggle in view.findChildren(QPushButton):
            if toggle.property("folderHeader") and toggle.isVisible():
                toggle.click()
        self.application.processEvents()
        retired = [w for w in view.findChildren(QCheckBox) if not w.property("groupSelection")][1]
        retired_apply = self.button(view, "Review and apply")
        retired.click()
        current = self.c.plan
        selected = self.c.cards[-1].selected
        # Retired widgets retain their old UI revision even while the draft
        # still refers to the same original validated proposal.
        retired.setChecked(True)
        self.assertIs(self.c.plan, current)
        self.assertFalse(self.c.busy)
        self.assertEqual(self.worker.jobs, [])
        retired_apply.clicked.emit()
        self.assertIsNone(self.c.confirmation)
        self.assertEqual(self.c.cards[-1].selected, selected)
        self.assertEqual(self.worker.jobs, [])

    def test_exact_confirmation_submits_once_and_freezes_context(self):
        plan = self.review()
        view = self.view()
        self.button(view, "Review and apply").click()
        with patch.object(self.services, "approve", wraps=self.services.approve) as approve:
            self.button(view, "Confirm moves").click()
            self.assertFalse(self.c.confirm_moves(plan.plan_id))
            approve.assert_called_once_with(plan, workspace=self.root.resolve(), scan_id=plan.scan_id, confirmed=True)
        for widget in (view.choose, view.model, view.model_button, view.scan, view.send_button, view.input):
            self.assertFalse(widget.isEnabled())
        self.assertTrue(view.stop.isEnabled())
        view.stop.click()
        self.worker.run()
        self.assertEqual(self.c.state, "finished")
        self.assertTrue(self.services.calls[-1][3]["cancel_event"].is_set())

    def test_superseded_controls_cannot_reopen_old_confirmation(self):
        self.review()
        view = self.view()
        old_button = self.button(view, "Review and apply")
        self.c.rescan()
        old_button.click()
        self.worker.run()
        self.assertIsNone(self.c.confirmation)
        self.assertIsNone(self.c.plan)

    def test_exact_summary_and_confirmation_button_remain_scrollable(self):
        plan = self.review()
        view = self.view()
        self.button(view, "Review and apply").click()
        view.resize(820, 650)
        QTest.qWait(20)
        confirm = self.button(view, "Confirm moves")
        self.assertTrue(view.scroll.viewport().rect().contains(confirm.mapTo(view.scroll.viewport(), confirm.rect().center())))
        summaries = [widget.toPlainText() for widget in view.findChildren(QPlainTextEdit)]
        self.assertTrue(any(str(plan.root) in text and "Docs/a.txt" in text and "Pictures/b.jpg" in text
                            for text in summaries))


class QtReviewPositionTests(QtFixtures):
    """Long review changes preserve the row under inspection and keyboard navigation."""

    def long_review(self):
        self.ready()
        for index in range(32):
            (self.root / f"item{index:02}.txt").write_bytes(b"disposable fixture")
        files = self.services.scan(self.root).files
        self.services.reply["moves"] = [{"file_id": file.file_id, "destination_folder": "Docs"} for file in files]
        self.c.send("Organize")
        self.worker.run()
        view = self.view()
        view.resize(820, 650)
        for toggle in view.findChildren(QPushButton):
            if toggle.property("folderHeader"):
                toggle.click()
        QTest.qWait(25)
        return view

    def active_checks(self, view):
        return [check for check in [w for w in view.findChildren(QCheckBox) if not w.property("groupSelection")] if check.isVisible()]

    def test_keyboard_deselect_and_reselect_preserve_middle_row_and_focus_without_planning(self):
        view = self.long_review()
        check = self.active_checks(view)[15]
        name = check.accessibleName()
        view.scroll.ensureWidgetVisible(check, 0, 50)
        check.setFocus()
        QTest.qWait(20)
        self.assertGreater(view.scroll.verticalScrollBar().value(), 0)
        for expected in (False, True):
            before = check.mapTo(view.scroll.viewport(), check.rect().center()).y()
            old_plan = self.c.plan
            QTest.keyClick(check, Qt.Key.Key_Space)
            self.assertFalse(self.c.busy)
            self.assertEqual(self.worker.jobs, [])
            QTest.qWait(20)
            self.assertEqual(len(self.active_checks(view)), 34)
            QTest.qWait(25)
            check = next(check for check in self.active_checks(view) if check.accessibleName() == name)
            self.assertEqual(check.isChecked(), expected)
            self.assertTrue(check.hasFocus())
            self.assertLessEqual(abs(check.mapTo(view.scroll.viewport(), check.rect().center()).y() - before), 2)
            self.assertIs(self.c.plan, old_plan)
            self.assertFalse(self.c.confirm_moves(old_plan.plan_id))
            self.assertEqual(len(self.c.cards), 1)
        QTest.keyClick(check, Qt.Key.Key_Tab)
        focus = self.application.focusWidget()
        self.assertIsNot(focus, check)
        self.assertTrue(view.body.isAncestorOf(focus))
        self.assertTrue(focus.isEnabled())
        self.assertFalse((self.root / "Docs").exists())

    def test_new_reply_and_fresh_confirmation_remain_discoverable_after_selection(self):
        view = self.long_review()
        check = self.active_checks(view)[10]
        view.scroll.ensureWidgetVisible(check, 0, 50)
        check.setFocus()
        QTest.keyClick(check, Qt.Key.Key_Space)
        self.assertEqual(self.worker.jobs, [])
        QTest.qWait(25)
        self.button(view, "Review and apply").click()
        self.worker.run()
        previous = self.c.plan
        QTest.qWait(25)
        confirm = self.button(view, "Confirm moves")
        self.assertTrue(view.scroll.viewport().rect().contains(confirm.mapTo(view.scroll.viewport(), confirm.rect().center())))
        self.assertIs(self.c.confirmation, previous)
        self.c.cancel_confirmation()
        view.scroll.verticalScrollBar().setValue(0)
        self.services.reply = {"kind": "clarification", "message": "Which group would you prefer?", "moves": []}
        self.c.send("Use different groups")
        self.worker.run()
        QTest.qWait(25)
        self.assertEqual(view.scroll.verticalScrollBar().value(), view.scroll.verticalScrollBar().maximum())
        self.assertIsNone(self.c.confirmation)
        self.assertFalse(self.c.confirm_moves(previous.plan_id))


if __name__ == "__main__":
    unittest.main()
