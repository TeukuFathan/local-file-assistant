"""Local icon selection, caching, rendering and review disclosure controls."""
from pathlib import Path
from unittest.mock import patch
from qt_fixtures import QtFixtures
from PySide6.QtWidgets import QPushButton, QLabel


class ReviewIconTests(QtFixtures):
    def test_extensions_choose_categories_without_inspecting_paths(self):
        from file_assistant.ui.icons import file_icon_spec
        for name, category in (("art.PNG", "image"), ("clip.mp4", "video"),
                ("paper.pdf", "pdf"), ("notes.docx", "document"),
                ("backup.tar.gz", "archive"), ("sound.flac", "audio"),
                ("script.ps1", "script"), ("budget.xlsx", "spreadsheet"),
                ("unknown.xyz", "file"), ("README", "file")):
            with self.subTest(name=name):
                with patch("pathlib.Path.stat", side_effect=AssertionError("user-file stat")):
                    self.assertEqual(file_icon_spec(name)[0], category)

    def test_bundled_svg_renders_and_repeated_icons_use_cache(self):
        from file_assistant.ui.icons import icon, file_icon_spec
        icon.cache_clear()
        for name in ("file", "image", "video", "pdf", "document", "archive", "audio", "script", "spreadsheet", "folder", "folder-open", "chevron-down", "chevron-right"):
            self.assertFalse(icon(name).pixmap(22, 22).isNull(), name)
        first = icon("folder")
        with patch("file_assistant.ui.icons.files", side_effect=AssertionError("reread asset")):
            self.assertIs(first, icon("folder"))
        self.assertGreater(icon.cache_info().hits, 0)

    def test_folder_and_chevron_icons_follow_expansion_with_large_hit_area(self):
        self.review()
        view = self.view()
        toggle = next(w for w in view.findChildren(QPushButton) if w.property("folderHeader"))
        self.assertGreaterEqual(toggle.width(), 32)
        self.assertGreaterEqual(toggle.height(), 32)
        self.assertEqual(toggle.iconSize().width(), 22)
        closed = toggle.icon().cacheKey()
        folder = next(w for w in view.findChildren(QLabel) if w.property("folderIcon"))
        folder_closed = folder.pixmap().cacheKey()
        toggle.click()
        self.assertNotEqual(toggle.icon().cacheKey(), closed)
        self.assertNotEqual(folder.pixmap().cacheKey(), folder_closed)
        self.assertEqual(self.worker.jobs, [])
        self.assertIsNone(self.c.confirmation)

    def test_assets_and_licences_are_included_in_package_data(self):
        import fnmatch
        import tomllib
        from importlib.resources import files
        from xml.etree import ElementTree
        root = Path(__file__).resolve().parents[1]
        config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        patterns = config["tool"]["setuptools"]["package-data"]["file_assistant.ui"]
        assets = files("file_assistant.ui").joinpath("assets", "lucide")
        for asset in assets.iterdir():
            relative = "assets/lucide/" + asset.name
            self.assertTrue(any(fnmatch.fnmatch(relative, pattern) for pattern in patterns), asset.name)
            if asset.name.endswith(".svg"):
                svg = ElementTree.fromstring(asset.read_bytes())
                self.assertEqual(svg.attrib["fill"], "none")
                self.assertFalse(any(node.tag.endswith(("image", "script")) for node in svg.iter()))
        licence = assets.joinpath("LICENSE").read_text(encoding="utf-8")
        self.assertIn("ISC License", licence)
        self.assertIn("Cole Bemis", licence)
