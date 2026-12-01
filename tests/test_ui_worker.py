"""UI regression guarantees grouped by worker."""

import threading
import time
import unittest
from unittest.mock import patch

from file_assistant.ui import ConversationController, SingleWorker
from ui_fixtures import ManualWorker


class WorkerTests(unittest.TestCase):
    def test_work_runs_off_thread_and_completion_only_on_poll(self):
        """Tk-facing callbacks execute only on the caller's polling thread."""
        worker = SingleWorker()
        main = threading.get_ident()
        started, release = threading.Event(), threading.Event()
        seen = []

        def work():
            started.set()
            release.wait(2)
            return threading.get_ident()

        worker.submit(work, lambda value, error: seen.append((value, error, threading.get_ident())))
        self.assertTrue(started.wait(2))
        with self.assertRaises(RuntimeError):
            worker.submit(work, lambda *args: None)
        release.set()
        deadline = time.monotonic() + 3
        while not seen and time.monotonic() < deadline:
            worker.poll()
            time.sleep(.005)
        self.assertEqual(len(seen), 1)
        self.assertNotEqual(seen[0][0], main)
        self.assertEqual(seen[0][1:], (None, main))


class ProcessingStateTests(unittest.TestCase):
    """Processing means the work callable is running, not queued UI state."""

    def test_activity_query_tracks_work_and_clears_before_success_or_error_delivery(self):
        for fail in (False, True):
            with self.subTest(fail=fail):
                worker = ManualWorker()
                controller = ConversationController(None, worker)
                controller.state = "thinking"
                self.assertFalse(controller.is_processing())

                def work():
                    self.assertTrue(controller.is_processing())
                    if fail:
                        raise OSError("Synthetic work failure")
                    return "done"

                controller._start(work, lambda value: None)
                self.assertTrue(controller.busy)
                self.assertFalse(controller.is_processing())  # Queued, not started.
                worker.compute()
                self.assertTrue(controller.busy)
                self.assertFalse(controller.is_processing())  # Result awaits GUI delivery.
                worker.deliver()
                self.assertFalse(controller.busy)
                self.assertFalse(controller.is_processing())

    def test_cancellation_keeps_activity_until_work_exits_and_discards_late_result(self):
        worker = ManualWorker()
        controller = ConversationController(None, worker)
        accepted = []

        def work():
            controller.cancel()
            self.assertTrue(controller.is_processing())  # Cancel cannot interrupt blocked I/O.
            return "stale"

        controller._start(work, accepted.append)
        worker.compute()
        self.assertFalse(controller.is_processing())
        worker.deliver()
        self.assertEqual(accepted, [])
        self.assertFalse(controller.busy)

    # Status is one app-owned label, never model prose or a persistent log.
    def test_processing_stage_is_active_only_bounded_and_reset_between_jobs(self):
        worker = ManualWorker()
        controller = ConversationController(None, worker)
        self.assertEqual(controller.processing_status(), "")
        controller._set_processing_stage("scan")
        self.assertEqual(controller.processing_status(), "")
        observed = []

        def work():
            observed.append(controller.processing_status())
            controller._set_processing_stage("scan")
            observed.append(controller.processing_status())
            controller._set_processing_stage("private reasoning " * 10000)
            observed.append(controller.processing_status())
            raise OSError("Synthetic failure")

        controller._start(work, lambda value: None)
        worker.run()
        self.assertEqual(observed, ["Processing...", "Scanning filenames...", "Scanning filenames..."])
        self.assertEqual(controller.processing_status(), "")
        returned = []
        controller._start(controller.processing_status, returned.append)
        worker.run()
        self.assertEqual(returned, ["Processing..."])
        self.assertEqual(controller.processing_status(), "")

    def test_status_reporting_failure_does_not_change_the_job_outcome(self):
        worker = ManualWorker()
        controller = ConversationController(None, worker)
        accepted = []

        def work():
            controller._set_processing_stage("scan")
            return "original outcome"

        with patch.object(controller._processing, "set_stage", side_effect=RuntimeError("Display unavailable")):
            controller._start(work, accepted.append)
            worker.run()
        self.assertEqual(accepted, ["original outcome"])
        self.assertFalse(controller.is_processing())


if __name__ == "__main__":
    unittest.main()
