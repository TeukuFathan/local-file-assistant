"""UI regression guarantees grouped by qt recovery."""

import json
import threading
import unittest
from unittest.mock import patch

# Configure the offscreen Qt platform before importing view widgets.
from qt_fixtures import QtFixtures

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from file_assistant import recovery
from file_assistant.ui import ConversationController, Services, SingleWorker


class QtRecoveryAndCloseTests(QtFixtures):
    """Qt closing stays responsive until outcome delivery; recovery uses separate evidence."""

    def test_recovery_uses_its_own_captured_confirmation(self):
        plan = self.review()
        with recovery.ExecutionLock(self.root, self.area / "state") as lock:
            journal = recovery.begin_batch(lock, plan)
            findings = recovery.inspect_recovery(lock)
        review = ((journal,), findings)
        self.services.recovery_review = review
        self.c.rescan()
        self.worker.run()
        view = self.view()
        self.assertFalse(view.send_button.isEnabled())
        view.recovery_button.click()
        with patch.object(self.services, "acknowledge") as acknowledge:
            self.button(view, "Confirm acknowledgement").click()
            self.services.recovery_review = ((), ())
            self.worker.run()
            acknowledge.assert_called_once_with(self.root.resolve(), review)
        self.assertEqual(self.c.state, "ready")
        self.assertFalse((self.root / "Docs").exists())

    def test_close_during_execution_waits_without_joining_worker(self):
        self.review()
        view = self.view()
        self.button(view, "Review and apply").click()
        self.button(view, "Confirm moves").click()
        self.assertFalse(view.close())
        self.assertTrue(view.isVisible())
        self.assertTrue(self.c.cancel_event.is_set())
        self.assertTrue(view._poll_timer.isActive())
        self.worker.run()
        view._poll()
        self.assertFalse(view.isVisible())
        self.assertFalse(view._poll_timer.isActive())
        self.assertFalse(view._scroll_timer.isActive())
        self.assertEqual(self.c.report.status, "cancelled")

    def test_close_during_inference_discards_already_computed_late_cards(self):
        self.ready()
        view = self.view()
        self.c.send("Organize")
        self.worker.compute()
        self.assertFalse(view.close())
        self.worker.deliver()
        view._poll()
        self.assertIsNone(self.c.plan)
        self.assertFalse(view.isVisible())
        self.assertFalse(view._scroll_timer.isActive())

    def test_worker_callback_renders_on_the_qt_thread(self):
        self.ready()
        self.c.worker = SingleWorker()
        view = self.view()
        threads = []
        render = self.c.on_change
        self.c.on_change = lambda: (threads.append(threading.get_ident()), render())
        with patch.object(self.services, "converse", wraps=self.services.converse) as converse:
            view.input.setPlainText("Organize")
            view.send_button.click()
            self.wait_idle()
            self.assertTrue(converse.called)
        self.assertEqual(self.c.state, "reviewable")
        self.assertEqual(set(threads), {threading.get_ident()})

    def test_real_services_execute_only_after_qt_confirmation(self):
        self.c = ConversationController(Services(self.area / "state"), SingleWorker())
        view = self.view()
        self.c.select_root(self.root)
        self.wait_idle()
        view.model_action.trigger()
        view.model.setText("fixture:local")
        view.model_button.click()

        def transport(host, port, path, payload, timeout, *, diagnostic=None):
            if path == "/api/show":
                return {"details": {"format": "gguf"}, "model_info": {"architecture": "fixture"}}
            return {"done": True, "done_reason": "stop", "message": {
                "role": "assistant", "content": json.dumps(self.services.reply)}}

        with patch("file_assistant.ollama_client._post_json", side_effect=transport):
            view.input.setPlainText("Organize by type")
            QTest.keyClick(view.input, Qt.Key.Key_Return)
            self.wait_idle()
        self.assertEqual(self.c.state, "reviewable")
        self.assertFalse((self.root / "Docs").exists())
        self.button(view, "Review and apply").click()
        self.assertFalse((self.root / "Docs").exists())
        self.button(view, "Confirm moves").click()
        self.wait_idle()
        self.assertEqual(self.c.report.status, "success")
        self.assertEqual((self.root / "Docs/a.txt").read_bytes(), b"alpha")
        self.assertEqual((self.root / "Pictures/b.jpg").read_bytes(), b"beta")


if __name__ == "__main__":
    unittest.main()
