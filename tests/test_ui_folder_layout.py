"""Destination disclosure layout: local widgets, stable header and scroll."""
from unittest.mock import patch
from qt_fixtures import QtFixtures
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton, QFrame, QCheckBox


class FolderLayoutTests(QtFixtures):
    def grouped_review(self):
        self.ready()
        for i in range(60):
            (self.root / f"item{i:02}.txt").write_bytes(b"fixture")
        files = self.services.scan(self.root).files
        self.services.reply["moves"] = [{"file_id": f.file_id, "destination_folder": f"Group{i // 10}"}
                                       for i, f in enumerate(files)]
        self.c.send("Organize")
        self.worker.run()
        view = self.view()
        view.resize(820,650)
        QTest.qWait(40)
        toggles = [b for b in view.findChildren(QPushButton) if b.property("folderHeader")]
        return view, toggles

    def test_expansion_and_collapse_anchor_clicked_header_without_rebuilding(self):
        view, toggles = self.grouped_review()
        toggle = toggles[2]
        bar = view.scroll.verticalScrollBar()
        view.scroll.ensureWidgetVisible(toggle, 0, 60)
        QTest.qWait(20)
        bar.setValue(min(bar.maximum(), bar.value() + 30))
        QTest.qWait(20)
        viewport = view.scroll.viewport()
        before_y = toggle.mapTo(viewport, toggle.rect().center()).y()
        before_scroll = bar.value()
        groups = [w for w in view.findChildren(QFrame) if w.property("role") == "destinationGroup"]
        widths = [w.width() for w in groups]
        later_y = groups[3].mapTo(view.body, groups[3].rect().topLeft()).y()
        selected = self.c.cards[-1].selected
        revision = self.c.revision
        with patch.object(view, "render", wraps=view.render) as render:
            for expanded in (True, False, True, False):
                toggle.click()
                QTest.qWait(40)
                self.assertEqual(toggle.isChecked(), expanded)
                self.assertLessEqual(abs(toggle.mapTo(viewport, toggle.rect().center()).y() - before_y), 2)
                self.assertLessEqual(abs(bar.value() - before_scroll), 2)
                self.assertEqual([w.width() for w in groups], widths)
                current_later_y = groups[3].mapTo(view.body, groups[3].rect().topLeft()).y()
                self.assertGreater(current_later_y, later_y) if expanded else self.assertEqual(current_later_y, later_y)
            render.assert_not_called()
        self.assertEqual(self.c.cards[-1].selected, selected)
        self.assertEqual(self.c.revision, revision)
        self.assertEqual(self.worker.jobs, [])

    def test_other_disclosures_and_file_widgets_survive_folder_toggle(self):
        view, toggles = self.grouped_review()
        toggles[0].click()
        QTest.qWait(30)
        first_rows = [w for w in view.findChildren(QCheckBox) if w.property("fileSelection")]
        selected = self.c.cards[-1].selected
        view.scroll.ensureWidgetVisible(toggles[1], 0, 40)
        QTest.qWait(20)
        toggles[1].click()
        QTest.qWait(30)
        self.assertTrue(toggles[0].isChecked())
        self.assertFalse(toggles[2].isChecked())
        self.assertEqual([w for w in view.findChildren(QCheckBox) if w.property("fileSelection")], first_rows)
        self.assertEqual(self.c.cards[-1].selected, selected)
        self.assertIsNone(self.c.confirmation)

    def test_quick_toggles_keep_original_anchor_and_scrollbar_gutter(self):
        view, toggles = self.grouped_review()
        toggle = toggles[1]
        view.scroll.ensureWidgetVisible(toggle, 0, 60)
        QTest.qWait(20)
        before_y = toggle.mapTo(view.scroll.viewport(), toggle.rect().center()).y()
        before_width = view.scroll.viewport().width()
        for _ in range(5):
            toggle.click()
        QTest.qWait(50)
        self.assertTrue(toggle.isChecked())
        self.assertLessEqual(abs(toggle.mapTo(view.scroll.viewport(), toggle.rect().center()).y() - before_y), 2)
        self.assertEqual(view.scroll.viewport().width(), before_width)
        self.assertIsNone(view._folder_anchor)
        self.assertEqual(self.worker.jobs, [])
