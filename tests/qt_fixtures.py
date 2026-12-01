"""Offscreen Qt setup and disposable controller fixtures; no model calls."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QPushButton

from file_assistant.ui import DesktopApp
from ui_fixtures import ControllerFixtures, ManualWorker


class QtFixtures(ControllerFixtures):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        cls.application.setQuitOnLastWindowClosed(False)

    def setUp(self):
        super().setUp()
        self.views = []

    def view(self):
        view = DesktopApp(self.c)
        self.views.append(view)
        view.show()
        self.application.processEvents()
        return view

    def tearDown(self):
        for view in self.views:
            view.close()
            if isinstance(view.c.worker, ManualWorker):
                while view.c.worker.jobs or view.c.worker.results:
                    if view.c.worker.results:
                        view.c.worker.deliver()
                    else:
                        view.c.worker.run()
            self.wait_idle(view.c)
            view._poll()
            view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def wait_idle(self, controller=None):
        controller = controller or self.c
        deadline = time.monotonic() + 5
        while controller.busy and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(.005)  # Yield Python's GIL during metadata-heavy worker I/O.
        self.assertFalse(controller.busy, "Qt did not deliver worker completion")
        self.application.processEvents()

    def button(self, view, text):
        self.application.processEvents()
        return next(button for button in view.findChildren(QPushButton)
                    if button.text() == text and button.isVisible() and button.isEnabled())
