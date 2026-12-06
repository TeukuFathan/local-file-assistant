"""Grouped review presentation and local selection; no model or file execution."""
from qt_fixtures import QtFixtures
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton


class GroupedReviewTests(QtFixtures):
    def setup_review(self):
        self.ready()
        self.services.reply["moves"][1]["destination_folder"] = "Docs"
        self.c.send("Organize")
        self.worker.run()
        return self.view()

    def test_explanation_starts_collapsed_and_header_toggles_full_plain_text(self):
        view = self.setup_review()
        header = next(b for b in view.findChildren(QPushButton) if b.objectName() == "proposalExplanation")
        self.assertFalse(header.isChecked())
        header.click()
        self.assertTrue(header.isChecked())
        labels = [w for w in view.findChildren(QLabel) if w.isVisible()]
        self.assertTrue(any(w.text() == self.services.reply["message"] for w in labels))
        header.click()
        self.assertFalse(header.isChecked())
        self.assertEqual(self.worker.jobs, [])

    def test_group_partial_all_none_counts_and_expansion_persist(self):
        view = self.setup_review()
        def parent():
            self.application.processEvents()
            return next(w for w in view.findChildren(QCheckBox) if w.isVisible() and w.property("groupSelection"))
        def files():
            self.application.processEvents()
            return [w for w in view.findChildren(QCheckBox) if w.isVisible() and not w.property("groupSelection")]
        self.assertEqual(parent().checkState(), Qt.CheckState.Checked)
        self.assertEqual(files(), [])
        next(b for b in view.findChildren(QPushButton) if b.isVisible() and b.property("folderHeader")).click()
        self.application.processEvents()
        files()[0].click()
        self.assertEqual(parent().checkState(), Qt.CheckState.PartiallyChecked)
        self.assertEqual(self.c.cards[-1].selected, ("f2",))
        self.assertTrue(any(w.text() == "1 file selected \u00b7 1 destination folder" for w in view.findChildren(QLabel)))
        parent().click()
        self.assertEqual(len(self.c.cards[-1].selected), 2)
        parent().click()
        self.assertEqual(self.c.cards[-1].selected, ())
        self.application.processEvents()
        apply = next(b for b in view.findChildren(QPushButton) if b.isVisible() and b.text() == "Review and apply")
        self.assertFalse(apply.isEnabled())
        header = next(b for b in view.findChildren(QPushButton) if b.isVisible() and b.property("folderHeader"))
        header.click()
        self.assertEqual(files(), [])
        parent().click()
        self.assertEqual(files(), [])
        self.assertEqual(len(self.c.cards[-1].selected), 2)
        self.assertEqual(self.worker.jobs, [])
        self.assertFalse(self.c.busy)
        self.assertIsNone(self.c.confirmation)

    def test_collapsed_group_action_and_full_row_click_are_local(self):
        view = self.setup_review()
        rows = [w for w in view.findChildren(QCheckBox) if w.property("fileSelection")]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(not w.isVisible() for w in rows))
        self.button(view, "Exclude all").click()
        self.application.processEvents()
        self.assertEqual(self.c.cards[-1].selected, ())
        self.button(view, "Include all").click()
        self.application.processEvents()
        self.assertEqual(len(self.c.cards[-1].selected), 2)
        toggle = next(w for w in view.findChildren(QPushButton) if w.isVisible() and w.property("folderHeader"))
        toggle.click()
        self.application.processEvents()
        row = next(w for w in view.findChildren(QCheckBox) if w.isVisible() and w.property("fileSelection"))
        QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=row.rect().center())
        self.application.processEvents()
        excluded = next(w for w in view.findChildren(QCheckBox) if w.isVisible() and w.property("fileSelection") and not w.isChecked())
        self.assertEqual(excluded.property("included"), "false")
        self.assertTrue(excluded.isEnabled())
        QTest.keyClick(excluded, Qt.Key.Key_Space)
        self.application.processEvents()
        self.assertEqual(len(self.c.cards[-1].selected), 2)
        self.assertEqual(self.worker.jobs, [])
        self.assertIsNone(self.c.confirmation)

    def test_long_nested_paths_and_filenames_remain_exact_plain_text(self):
        name = "long_" + "x" * 140 + "_<tag>.txt"
        # Angle brackets are invalid Windows names; use markup-like ampersands.
        name = name.replace("<tag>", "&tag&")
        (self.root / name).write_bytes(b"fixture")
        self.ready()
        scan = self.services.scan(self.root)
        identifier = next(f.file_id for f in scan.files if f.filename == name)
        folder = "Projects/" + "Theme" * 20 + "/Assets"
        self.services.reply["moves"] = [{"file_id": identifier, "destination_folder": folder}]
        self.c.send("Organize")
        self.worker.run()
        view = self.view()
        view.resize(820, 650)
        self.application.processEvents()
        for value in (name, folder):
            label = next(w for w in view.findChildren(QLabel) if w.text() == value)
            self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)
            self.assertTrue(label.wordWrap())
        self.assertIsNone(self.c.confirmation)
        self.assertEqual(self.worker.jobs, [])

    def test_group_change_cannot_use_retired_controls_or_skip_confirmation(self):
        view = self.setup_review()
        old = self.c.plan
        retired = next(w for w in view.findChildren(QCheckBox) if w.property("groupSelection"))
        retired.click()
        self.application.processEvents()
        retired.clicked[bool].emit(True)
        self.assertEqual(self.c.cards[-1].selected, ())
        self.assertFalse(self.c.confirm_moves(old.plan_id))
        current = next(w for w in view.findChildren(QCheckBox) if w.isVisible() and w.property("groupSelection"))
        current.click()
        self.application.processEvents()
        self.button(view, "Review and apply").click()
        self.assertIsNone(self.c.confirmation)
        self.worker.run()
        self.assertIs(self.c.confirmation, self.c.plan)
        self.assertNotEqual(self.c.plan.plan_id, old.plan_id)
        self.assertFalse(self.c.confirm_moves(old.plan_id))
        self.assertFalse((self.root / "Docs").exists())
