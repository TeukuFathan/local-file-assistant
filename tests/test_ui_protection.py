"""T18 settings lifecycle; only trusted UI actions change protection."""
from unittest.mock import patch
from ui_fixtures import ControllerFixtures
from qt_fixtures import QtFixtures


class ProtectionSettingsControllerTests(ControllerFixtures):
    # update_protected_folders: invalidate review, confirmation and AI history.
    def test_saving_settings_retires_review_and_requires_new_folder_selection(self):
        plan = self.review()
        self.assertTrue(self.c.open_confirmation(plan.plan_id))
        self.assertTrue(self.c.update_protected_folders((self.root / "Private",)))
        self.assertIsNone(self.c.plan)
        self.assertIsNone(self.c.confirmation)
        self.assertIsNone(self.c.snapshot)
        self.assertEqual(self.c.history, [])
        self.assertFalse(self.c.confirm_moves(plan.plan_id))
        self.worker.run()
        self.assertEqual(self.c.state, "no_folder")
        self.assertIsNone(self.c.root)
        self.assertEqual(self.services.get_protected_folders(), (self.root / "Private",))
        self.assertEqual(self.c.cards[-1].status, "Superseded")

    def test_settings_cannot_change_while_busy_or_applying(self):
        self.review()
        for busy, state in ((True, "thinking"), (False, "applying")):
            with self.subTest(state=state):
                self.c.busy, self.c.state = busy, state
                self.assertFalse(self.c.update_protected_folders((self.root,)))
        self.assertEqual(self.services.get_protected_folders(), ())

    def test_another_instance_policy_change_blocks_cached_names_before_ollama(self):
        self.review()
        calls = len(self.services.calls)
        self.services.set_protected_folders((self.root,))
        self.c.send("Organize again")
        self.worker.run()
        self.assertEqual(len(self.services.calls), calls)
        self.assertIsNone(self.c.plan)
        self.assertEqual(self.c.state, "blocked")

    def test_failed_save_does_not_restore_old_confirmation(self):
        self.review()
        self.c.open_confirmation(self.c.plan.plan_id)
        with patch.object(self.services, "set_protected_folders", side_effect=OSError("disk failure")):
            self.c.update_protected_folders((self.root,))
            self.worker.run()
        self.assertEqual(self.c.state, "blocked")
        self.assertIsNone(self.c.confirmation)
        self.assertEqual(self.c.history, [])


class ProtectionSettingsViewTests(QtFixtures):
    # Protected folders dialog: add/remove local paths, explicit save, inert text.
    def test_dialog_add_save_and_reopen_remove(self):
        view = self.view()
        view.protection_action.trigger()
        self.worker.run()
        self.application.processEvents()
        dialog = view.protected_dialog
        self.assertIsNotNone(dialog)
        with patch("file_assistant.ui.protected_folders.QFileDialog.getExistingDirectory", return_value=str(self.root)):
            dialog.add_button.click()
        self.assertEqual(dialog.folders.count(), 1)
        dialog.save_button.click()
        self.worker.run()
        self.application.processEvents()
        self.assertEqual(self.services.get_protected_folders(), (self.root,))
        view.protection_action.trigger()
        self.worker.run()
        self.application.processEvents()
        dialog = view.protected_dialog
        dialog.folders.setCurrentRow(0)
        dialog.remove_button.click()
        dialog.save_button.click()
        self.worker.run()
        self.assertEqual(self.services.get_protected_folders(), ())

    def test_cancel_does_not_invalidate_review_or_write_settings(self):
        plan = self.review()
        view = self.view()
        view.protection_action.trigger()
        self.worker.run()
        view.protected_dialog.reject()
        self.assertIs(self.c.plan, plan)
        self.assertEqual(self.services.get_protected_folders(), ())
