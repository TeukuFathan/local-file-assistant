"""Fresh scans, folder conversation boundaries and temporary chat retention."""
import unittest
from unittest.mock import patch
from ui_fixtures import ControllerFixtures
from qt_fixtures import QtFixtures
from PySide6.QtCore import QEvent
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QToolTip


class AutomaticScanTests(ControllerFixtures):
    # send: every AI request gets new evidence; old file IDs cannot change meaning.
    def test_followup_rescans_but_preserves_context_when_files_are_unchanged(self):
        self.review()
        previous = self.c.snapshot
        history = tuple(self.c.history)
        with patch.object(self.services, "scan", wraps=self.services.scan) as scan:
            self.c.send("Keep the same groups")
            self.worker.run()
        scan.assert_called_once_with(self.root)
        self.assertNotEqual(self.c.snapshot.scan_id, previous.scan_id)
        self.assertEqual(self.services.calls[-1][3], history)
        self.assertEqual(self.c.plan.scan_id, self.c.snapshot.scan_id)

    def test_added_file_refreshes_manifest_and_discards_old_id_context(self):
        self.review()
        (self.root / "0-new.txt").write_bytes(b"disposable fixture")
        self.c.send("Organize the files")
        self.worker.run()
        manifest, request, model, history = self.services.calls[-1]
        self.assertEqual([item["filename"] for item in manifest["files"]], ["0-new.txt", "a.txt", "b.jpg"])
        self.assertEqual(history, ())
        self.assertEqual(len(self.c.history), 1)
        self.assertTrue(any("changed" in text and "context" in text for _, text in self.c.messages))

    def test_deleted_files_do_not_make_the_old_scan_block_a_fresh_request(self):
        self.review()
        (self.root / "a.txt").unlink()  # Disposable fixture only.
        self.services.reply = {"kind": "proposal", "message": "Review", "moves": []}
        self.c.send("Organize again")
        self.worker.run()
        self.assertEqual([x["filename"] for x in self.services.calls[-1][0]["files"]], ["b.jpg"])
        self.assertEqual(self.services.calls[-1][3], ())

    def test_new_recovery_evidence_blocks_a_request_before_model_contact(self):
        self.review()
        calls = len(self.services.calls)
        self.services.recovery_review = (("unfinished fixture",), ())
        self.c.send("Organize again")
        self.worker.run()
        self.assertEqual(len(self.services.calls), calls)
        self.assertTrue(self.c.recovery_blocked)
        self.assertIsNone(self.c.plan)


class FolderChatResetTests(ControllerFixtures):
    # select_root: archive only text, clear the visible chat on an actual change.
    def other(self):
        root = self.area / "other"
        root.mkdir(exist_ok=True)
        return root

    def test_switch_archives_conversation_and_retires_all_old_controls(self):
        plan = self.review()
        self.c.open_confirmation(plan.plan_id)
        self.c.select_root(self.other())
        self.worker.run()
        self.assertEqual(len(self.c.timeline), 1)
        self.assertEqual(self.c.cards, [])
        self.assertEqual(self.c.history, [])
        self.assertIsNone(self.c.report)
        self.assertIsNone(self.c.result_plan)
        self.assertFalse(self.c.confirm_moves(plan.plan_id))
        entry = self.c.session_log.entries[0]
        self.assertEqual(entry.folder, str(self.root))
        self.assertIn("Group by type", entry.text)
        self.assertIn("Docs/a.txt", entry.text)
        self.assertFalse(hasattr(entry, "plan"))

    def test_same_or_invalid_folder_does_not_discard_visible_chat(self):
        self.review()
        for path in (self.root, self.area / "missing"):
            self.c.select_root(path)
            self.worker.run()
            self.assertTrue(any("Group by type" in text for _, text in self.c.messages))
            self.assertEqual(self.c.session_log.entries, ())

    def test_switch_during_request_discards_late_reply_and_logs_original_request(self):
        self.ready()
        self.c.send("Organize old folder")
        self.worker.compute()
        self.c.select_root(self.other())
        self.worker.deliver()
        self.worker.run()
        self.assertEqual(len(self.c.timeline), 1)
        self.assertIn("Organize old folder", self.c.session_log.entries[0].text)
        self.assertNotIn("Review these moves", self.c.session_log.entries[0].text)

    def test_close_clears_archive_even_with_a_pending_worker(self):
        self.review()
        self.c.select_root(self.other())
        self.worker.run()
        self.assertTrue(self.c.session_log.entries)
        self.c.send("Organize")
        self.c.close()
        self.assertEqual(self.c.session_log.entries, ())
        self.worker.run()
        self.assertEqual(self.c.session_log.entries, ())


class RefreshControlsTests(QtFixtures):
    # Hover help and read-only log are discoverable without restoring approvals.
    def test_rescan_has_hover_help_describing_its_effects(self):
        view = self.view()
        self.assertTrue(view.settings_menu.toolTipsVisible())
        self.assertIn("filenames", view.scan.toolTip())
        self.assertIn("context", view.scan.toolTip())
        self.assertIn("automatically", view.scan.toolTip())

    def test_rescan_hover_event_shows_help_without_dispatching_work(self):
        """The menu renders a real tooltip; hover never starts a scan."""
        self.ready()
        view = self.view()
        view.settings_button.click()
        point = view.settings_menu.actionGeometry(view.scan).center()
        event = QHelpEvent(QEvent.Type.ToolTip, point, view.settings_menu.mapToGlobal(point))
        try:
            self.application.sendEvent(view.settings_menu, event)
            self.assertTrue(QToolTip.isVisible())
            self.assertIn("filenames", QToolTip.text())
            self.assertEqual(self.worker.jobs, [])
        finally:
            QToolTip.hideText()
            view.settings_menu.hide()

    def test_switch_clears_draft_and_log_dialog_is_read_only(self):
        self.review()
        view = self.view()
        view.input.setPlainText("Unsent old-folder request")
        other = self.area / "other"
        other.mkdir()
        self.c.select_root(other)
        self.worker.run()
        self.assertEqual(view.input.toPlainText(), "")
        self.assertTrue(view.welcome.isVisible())
        view.session_log_action.trigger()
        dialog = view.session_log_dialog
        self.assertTrue(dialog.text.isReadOnly())
        self.assertIn("Group by type", dialog.text.toPlainText())
        self.assertIsNone(self.c.plan)
        self.assertIsNone(self.c.confirmation)
        view.close()
        self.assertEqual(dialog.text.toPlainText(), "")


class SessionLogBoundsTests(unittest.TestCase):
    # Session log: bounded plain text, no disk persistence or restorable plan.
    def test_retains_only_recent_chats_and_bounded_utf8_text(self):
        from file_assistant.ui.session_log import SessionChatLog, MAX_SAVED_CHATS, MAX_CHAT_BYTES
        log = SessionChatLog()
        for index in range(MAX_SAVED_CHATS + 2):
            log.capture(f"folder-{index}", [("message", ("You", "x" * (MAX_CHAT_BYTES + 100))),
                                         ("message", ("Application", "Newest result"))])
        self.assertEqual(len(log.entries), MAX_SAVED_CHATS)
        self.assertEqual(log.entries[0].folder, "folder-2")
        self.assertTrue(all(len(item.text.encode("utf-8")) <= MAX_CHAT_BYTES for item in log.entries))
        self.assertIn("omitted", log.entries[-1].text)
        self.assertIn("Newest result", log.entries[-1].text)
        log.clear()
        self.assertEqual(log.entries, ())
        self.assertEqual(SessionChatLog().entries, ())
