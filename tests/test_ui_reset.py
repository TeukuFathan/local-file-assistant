"""Chat deletion never revives proposals or clears durable recovery requirements."""
from ui_fixtures import ControllerFixtures
from qt_fixtures import QtFixtures


class ChatResetTests(ControllerFixtures):
    def test_reset_keeps_folder_and_model_but_deletes_chat_and_review(self):
        plan = self.review()
        self.c.open_confirmation(plan.plan_id)
        self.c.draft = "old draft"
        root, model = self.c.root, self.c.model
        self.assertTrue(self.c.reset_chat())
        self.assertEqual((self.c.root, self.c.model), (root, model))
        self.assertEqual(len(self.c.timeline), 1)
        self.assertEqual(self.c.cards, [])
        self.assertEqual(self.c.history, [])
        self.assertEqual(self.c.draft, "")
        self.assertEqual(self.c.session_log.entries, ())
        self.assertEqual(self.services.diagnostics.snapshot(), ())
        self.assertFalse(self.c.confirm_moves(plan.plan_id))
        self.assertIsNone(self.c.snapshot)
        self.assertEqual(self.c.state, "ready")
        self.assertEqual(self.worker.jobs, [])

    def test_reset_during_inference_discards_late_result(self):
        self.ready()
        self.c.send("Organize")
        self.worker.compute()
        self.c.reset_chat()
        self.worker.deliver()
        self.assertEqual(len(self.c.timeline), 1)
        self.assertIsNone(self.c.plan)
        self.assertEqual(self.services.diagnostics.snapshot(), ())
        self.assertEqual(self.c.session_log.entries, ())

    def test_reset_before_worker_starts_does_not_recreate_old_diagnostics(self):
        self.ready()
        self.c.send("Delete this old request")
        self.c.reset_chat()
        self.worker.run()
        self.assertEqual(self.services.diagnostics.snapshot(), ())
        self.assertEqual(self.services.calls, [])
        self.assertEqual(len(self.c.timeline), 1)

    def test_folder_change_deletes_previous_chat_without_archiving(self):
        self.review()
        other = self.area / "other"
        other.mkdir()
        self.c.select_root(other)
        self.worker.run()
        self.assertEqual(len(self.c.timeline), 1)
        self.assertEqual(self.c.session_log.entries, ())
        self.assertEqual(self.services.diagnostics.snapshot(), ())
        self.assertEqual(self.c.cards, [])

    def test_reset_preserves_recovery_block_and_refuses_during_execution(self):
        self.ready()
        self.c.recovery_blocked = True
        review = (("fixture evidence",), ())
        self.c.recovery_review = review
        self.c.reset_chat()
        self.assertTrue(self.c.recovery_blocked)
        self.assertIs(self.c.recovery_review, review)
        self.assertEqual(self.c.state, "blocked")
        self.c.state = "applying"
        self.assertFalse(self.c.reset_chat())


class ResetButtonTests(QtFixtures):
    def test_reset_button_clears_composer_and_returns_welcome(self):
        self.review()
        view = self.view()
        view.input.setPlainText("old draft")
        view.reset_chat_button.click()
        self.application.processEvents()
        self.assertEqual(view.input.toPlainText(), "")
        self.assertTrue(view.welcome.isVisible())
        self.assertEqual(len(self.c.timeline), 1)
        self.assertFalse(any(action.text() == "Session chat log" for action in view.settings_menu.actions()))
