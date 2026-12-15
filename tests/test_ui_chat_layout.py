"""Chat-first presentation keeps settings and suggestions outside authorization."""
from qt_fixtures import QtFixtures
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QTextEdit


class ChatLayoutTests(QtFixtures):
    # Welcome screen: useful starting points, no automatic requests or actions.
    def test_welcome_is_visible_and_advanced_controls_are_in_settings(self):
        view = self.view()
        self.assertTrue(view.welcome.isVisible())
        self.assertFalse(view.scroll.isVisible())
        self.assertFalse(view.model.isVisible())
        self.assertFalse(view.stop.isVisible())
        self.assertTrue(view.settings_button.isVisible())
        labels = [a.text() for a in view.settings_menu.actions()]
        for label in ("Local model...", "Protected folders...", "Developer details"):
            self.assertIn(label, labels)
        self.assertEqual(self.worker.jobs, [])
        self.assertEqual(self.services.calls, [])

    def test_starter_only_fills_a_draft_then_conversation_replaces_welcome(self):
        self.ready()
        view = self.view()
        view.welcome.suggestions[0].click()
        self.assertTrue(view.input.toPlainText())
        self.assertEqual(self.worker.jobs, [])
        self.assertIsNone(self.c.confirmation)
        view.send_button.click()
        self.assertFalse(view.welcome.isVisible())
        self.assertTrue(view.scroll.isVisible())
        self.worker.run()
        self.assertEqual(self.c.state, "reviewable")
        self.assertIsNone(self.c.confirmation)
        self.assertFalse((self.root / "Docs").exists())

    def test_context_hint_invites_description_without_sending_or_reading_files(self):
        """Welcome/composer explain filename-only context; only Send submits it."""
        self.ready()
        view = self.view()
        self.assertNotIn("For example", view.welcome.hint.text())
        self.assertIn("never file contents", view.welcome.hint.text())
        self.assertLess(len(view.input.placeholderText()), 65)
        starter = next(button for button in view.welcome.suggestions if "theme or subject" in button.text())
        starter.click()
        for example in ("game documents", "finances", "maths", "physics"):
            self.assertIn(example, view.input.toPlainText())
        self.assertEqual(self.worker.jobs, [])
        self.assertEqual(self.services.calls, [])
        request = "These are game assets and schoolwork. Group them by project."
        view.input.setPlainText(request)
        view.send_button.click()
        self.worker.run()
        self.assertEqual(self.services.calls[-1][1], request)
        self.assertIsNone(self.c.confirmation)
        self.assertFalse((self.root / "Docs").exists())

    # Settings menu: merely opening it cannot invalidate/approve a review.
    def test_local_presets_require_explicit_change(self):
        # The recommendation and preset buttons never switch a model by themselves.
        view = self.view()
        view.model_action.trigger()
        view.model_settings.lightweight.click()
        self.assertEqual(view.model.text(), "qwen3.5:4b")
        self.assertEqual(self.c.model, "qwen3.5:9b")
        view.model_settings.quality.click()
        self.assertEqual(view.model.text(), "qwen3.5:9b")
        view.model_settings.lightweight.click()
        view.model_button.click()
        self.assertEqual(self.c.model, "qwen3.5:4b")
        self.assertEqual(self.worker.jobs, [])

    def test_model_settings_cancel_preserves_review_but_change_invalidates_it(self):
        plan = self.review()
        view = self.view()
        view.model_action.trigger()
        self.assertTrue(view.model_settings.isVisible())
        self.assertEqual(view.model.text(), self.c.model)
        view.model_settings.reject()
        self.assertIs(self.c.plan, plan)
        view.model_action.trigger()
        view.model.setText("another:local")
        view.model_button.click()
        self.assertEqual(self.c.model, "another:local")
        self.assertIsNone(self.c.plan)
        self.assertIsNone(self.c.confirmation)
        self.assertFalse(view.model_settings.isVisible())

    def test_settings_menu_does_not_expose_execution_or_approval(self):
        self.review()
        view = self.view()
        view.settings_button.click()
        self.application.processEvents()
        self.assertTrue(view.settings_menu.isVisible())
        self.assertIsNone(self.c.confirmation)
        self.assertFalse(any("Confirm" in a.text() or "Apply" in a.text()
                             for a in view.settings_menu.actions()))
        view.settings_menu.hide()

    def test_small_window_keeps_composer_accessible_when_welcome_needs_scrolling(self):
        """The welcome content cannot force a taller minimum window."""
        view = self.view()
        view.resize(820, 650)
        self.application.processEvents()
        self.assertEqual(view.height(), 650)
        self.assertTrue(view.rect().contains(view.input.mapTo(view, view.input.rect().center())))
        self.assertTrue(view.welcome_scroll.isVisible())


class UserMessageLayoutTests(QtFixtures):
    """Sent messages must remain readable without a nested scrolling editor."""

    def test_sent_message_is_wide_readable_and_grows_when_window_narrows(self):
        """Reproduce the clipped starter message while the model is still waiting."""
        self.ready()
        message = "Group files that appear to belong to the same project. Leave uncertain files unchanged."
        self.c.send(message)
        view = self.view()
        QTest.qWait(20)
        label = view.findChild(QTextEdit, "userMessage")
        self.assertIsNotNone(label)
        self.assertEqual(label.toPlainText(), message)
        self.assertGreaterEqual(label.font().pointSizeF(), 12)
        bubble = label.parentWidget()
        self.assertGreaterEqual(bubble.width(), view.scroll.viewport().width() * .7)
        self.assertLessEqual(bubble.width(), view.scroll.viewport().width())
        self.assertGreaterEqual(label.viewport().height(), label.document().documentLayout().documentSize().height())
        view.resize(820, 650)
        QTest.qWait(30)
        self.assertGreaterEqual(label.viewport().height(), label.document().documentLayout().documentSize().height())
        self.assertLessEqual(bubble.width(), view.scroll.viewport().width())
        self.assertEqual(self.services.calls, [])

    def test_long_multiline_user_text_is_selectable_plain_text_and_uses_outer_scroll(self):
        """Long requests and markup remain complete text, never clipped inner boxes or links."""
        self.ready()
        message = "Organize my projects.\n" + ("Keep uncertain files unchanged. " * 35) + "\n<b>Do not run this</b>\n" + "x" * 180
        self.c.send(message)
        view = self.view()
        view.resize(820, 650)
        QTest.qWait(30)
        label = view.findChild(QTextEdit, "userMessage")
        self.assertIsNotNone(label)
        self.assertEqual(label.toPlainText(), message)
        self.assertTrue(label.isReadOnly())
        self.assertFalse(label.acceptRichText())
        self.assertEqual(label.verticalScrollBar().maximum(), 0)
        self.assertEqual(view.scroll.horizontalScrollBar().maximum(), 0)
        self.assertTrue(label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
        self.assertGreaterEqual(label.viewport().height(), label.document().documentLayout().documentSize().height())
        self.assertGreater(view.scroll.verticalScrollBar().maximum(), 0)
        self.assertIsNone(self.c.confirmation)
