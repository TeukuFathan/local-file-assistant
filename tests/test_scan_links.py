"""Skipped-link policy, grouped by scanner and conversation entry points."""

import os
import stat
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ui_fixtures import ControllerFixtures
from file_assistant.scanning import scan_files, search_names
from file_assistant.workspace import validate_path


class ScanLinkTests(ControllerFixtures):
    # scan_files(): classify entry metadata without resolving or inspecting targets.
    def test_known_links_are_visible_exclusions_and_not_model_input(self):
        link = self.root / "any-name"
        link.mkdir()
        original = Path.lstat
        for tag in (stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT):
            with self.subTest(tag=tag):
                def metadata(path, *args, **kwargs):
                    if path == link:
                        return SimpleNamespace(st_mode=stat.S_IFDIR,
                            st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_HIDDEN,
                            st_reparse_tag=tag)
                    return original(path, *args, **kwargs)

                with patch.object(Path, "lstat", new=metadata), \
                        patch("file_assistant.scanning.validate_path", wraps=validate_path) as validate:
                    scanned = scan_files(self.root)
                    searched = search_names(self.root, "a.txt")
                self.assertEqual(scanned.result.errors, ())
                self.assertEqual(scanned.result.skipped_links, ("any-name",))
                self.assertEqual(searched.skipped_links, ("any-name",))
                self.assertEqual([x["filename"] for x in scanned.manifest()["files"]], ["a.txt", "b.jpg"])
                self.assertEqual(scanned.manifest()["destination_folders"], [])
                self.assertNotIn("any-name", [x.relative_path for x in scanned.observations])
                self.assertFalse(any(call.args[1] == "any-name" for call in validate.call_args_list))

    def test_normal_my_music_folder_is_not_excluded_by_name(self):
        (self.root / "My Music").mkdir()
        scanned = scan_files(self.root)
        self.assertIn("My Music", scanned.manifest()["destination_folders"])
        self.assertEqual(scanned.result.skipped_links, ())

    def test_metadata_access_failure_still_blocks_even_when_text_mentions_links(self):
        original = Path.lstat
        def inaccessible(path, *args, **kwargs):
            if path == self.root / "a.txt":
                raise PermissionError("Junctions are not allowed: simulated access failure")
            return original(path, *args, **kwargs)
        with patch.object(Path, "lstat", new=inaccessible):
            scanned = scan_files(self.root)
        self.assertEqual(scanned.result.skipped_links, ())
        with self.assertRaises(ValueError):
            scanned.manifest()

    def test_skipped_links_still_count_toward_scan_limit(self):
        original = Path.lstat
        def links(path, *args, **kwargs):
            if path in (self.root / "a.txt", self.root / "b.jpg"):
                return SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=0)
            return original(path, *args, **kwargs)
        with patch.object(Path, "lstat", new=links):
            scanned = scan_files(self.root, max_entries=1)
        self.assertEqual(len(scanned.result.skipped_links), 1)
        with self.assertRaisesRegex(ValueError, "entry limit"):
            scanned.manifest()

    def test_link_appearing_after_initial_metadata_check_still_blocks(self):
        # Do not silently downgrade later validator failures into exclusions.
        from file_assistant.workspace import validate_path
        def changed(root, relative, **kwargs):
            if relative == "a.txt":
                raise ValueError("Symbolic links are not allowed.")
            return validate_path(root, relative, **kwargs)
        with patch("file_assistant.scanning.validate_path", side_effect=changed):
            scanned = scan_files(self.root)
        self.assertEqual(scanned.result.skipped_links, ())
        with self.assertRaises(ValueError):
            scanned.manifest()


class ScanLinkConversationTests(ControllerFixtures):
    # send()/rescan(): display exclusions without granting execution authority.
    def test_both_scan_routes_explain_skips_and_keep_review_required(self):
        for action in ("send", "rescan"):
            with self.subTest(action=action):
                self.ready()
                scanned = scan_files(self.root)
                scanned = replace(scanned, result=replace(scanned.result, skipped_links=("My Music",)))
                with patch.object(self.services, "scan", return_value=scanned):
                    if action == "send":
                        self.c.send("Organize files")
                    else:
                        self.c.rescan()
                    self.worker.run()
                notices = [text for _, text in self.c.messages if "Skipped 1 linked" in text]
                self.assertTrue(notices)
                self.assertIn("My Music", notices[-1])
                self.assertIn("select the actual folder separately", notices[-1])
                self.assertIsNone(self.c.confirmation)
                self.assertFalse(any(call[0] == "execute" for call in self.services.calls))
                if action == "send":
                    self.assertEqual(self.c.state, "reviewable")
                    self.assertNotIn("My Music", str(self.services.calls[-1][0]))
                else:
                    self.assertEqual(self.c.state, "ready")


class LinkedFolderExecutionTests(ControllerFixtures):
    # Real junction fixture: ordinary approved moves work, target/link stay intact.
    def test_approved_moves_preserve_junction_and_external_target(self):
        from file_assistant.ui import Services
        target = self.area / "outside"
        target.mkdir()
        sentinel = target / "untouched.txt"
        sentinel.write_bytes(b"outside fixture")
        junction = self.root / "My Music"
        environment = os.environ.copy()
        environment["FILE_ASSISTANT_TEST_JUNCTION"] = str(junction)
        environment["FILE_ASSISTANT_TEST_TARGET"] = str(target)
        try:
            subprocess.run([
                "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                "New-Item -ItemType Junction -Path $env:FILE_ASSISTANT_TEST_JUNCTION "
                "-Target $env:FILE_ASSISTANT_TEST_TARGET -ErrorAction Stop | Out-Null",
            ], env=environment, check=True, capture_output=True, text=True)
            before = junction.lstat()
            services = Services(self.area / "real-state")
            services.choose_root(self.root)
            snapshot = services.scan(self.root)
            self.assertEqual(snapshot.result.skipped_links, ("My Music",))
            # Even a guessed, omitted destination cannot bypass validation.
            with self.assertRaises((ValueError, OSError)):
                services.plan(self.root, snapshot,
                    {"moves": [{"file_id": "f1", "destination_folder": "My Music"}]},
                    proposal_scan_id=snapshot.scan_id)
            plan = services.plan(self.root, snapshot,
                {"moves": [{"file_id": "f1", "destination_folder": "Docs"}]},
                proposal_scan_id=snapshot.scan_id)
            approval = services.approve(plan, workspace=self.root, scan_id=snapshot.scan_id, confirmed=True)
            report = services.execute(self.root, plan, scan_id=snapshot.scan_id, approval=approval)
            self.assertEqual(report.status, "success", report.message)
            self.assertEqual((self.root / "Docs/a.txt").read_bytes(), b"alpha")
            self.assertEqual(sentinel.read_bytes(), b"outside fixture")
            self.assertEqual(list(target.iterdir()), [sentinel])
            self.assertTrue(junction.is_junction())
            after = junction.lstat()
            self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))
        finally:
            if os.path.lexists(junction):
                junction.rmdir()  # Remove only this disposable link, never its target.
