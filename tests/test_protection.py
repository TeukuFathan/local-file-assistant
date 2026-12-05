"""T18: shared policy, scanning and stale authorization on disposable files."""
import ctypes
import json
import stat
import unittest
from pathlib import Path
from unittest.mock import patch

from temp_fixtures import TemporaryDirectory
from file_assistant import config, operations, protection, scanning, recovery
from file_assistant.workspace import validate_workspace, validate_path, validate_destination
from file_assistant.ui.services import Services


class ProtectionFixtures(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "managed"
        self.root.mkdir()
        (self.root / "a.txt").write_bytes(b"fixture")
        self.private = self.root / "Private"
        self.private.mkdir()
        self.policy = protection.ProtectionPolicy((self.private,))


class PolicyTests(ProtectionFixtures):
    # ProtectionPolicy: component-aware rules, never a basename blacklist.
    def test_system_roots_descendants_and_ancestors_are_blocked(self):
        with patch.object(protection, "system_protected_folders", return_value=(self.private,)):
            for path in (self.private, self.private / "child", self.root):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    protection.ProtectionPolicy().check_root(path)
            protection.ProtectionPolicy().check_root(self.root / "Private-copy")

    def test_drive_root_is_never_a_workspace(self):
        with self.assertRaises(ValueError):
            validate_workspace(Path(self.root.anchor))

    def test_user_exclusion_is_case_insensitive_and_does_not_block_parent(self):
        self.policy.check_root(self.root)
        with self.assertRaises(ValueError):
            self.policy.check_path(self.root / "pRIVATE" / "nested.txt")
        self.policy.check_path(self.root / "Private-copy")

    def test_missing_exclusion_and_recreated_path_remain_protected(self):
        missing = self.root / "Later"
        policy = protection.ProtectionPolicy((missing,))
        for create in (False, True):
            if create:
                missing.mkdir()
            with self.assertRaises(ValueError):
                validate_destination(self.root, "Later/a.txt", planned_folders=("Later",), policy=policy)

    def test_failed_system_discovery_does_not_allow_a_scan(self):
        with patch.object(protection, "system_protected_folders", side_effect=OSError("lookup failed")):
            snapshot = scanning.scan_files(self.root)
            with self.assertRaises(ValueError):
                snapshot.manifest()

    def test_native_known_folder_resolution_returns_absolute_paths(self):
        # Read-only Windows API query: never create or modify protected locations.
        paths = protection.system_protected_folders()
        self.assertGreaterEqual(len(paths), 6)
        self.assertTrue(all(path.is_absolute() for path in paths))

    def test_similarly_named_ordinary_folder_is_allowed(self):
        ordinary = self.root / "Program Files"
        ordinary.mkdir()
        self.assertEqual(validate_workspace(ordinary), ordinary)


class ScanProtectionTests(ProtectionFixtures):
    # scan_files / list_entries: excluded names never enter model manifests.
    def test_excluded_folder_is_omitted_and_cannot_be_scanned_directly(self):
        (self.private / "secret.txt").write_bytes(b"private fixture")
        snapshot = scanning.scan_files(self.root, policy=self.policy)
        self.assertFalse(snapshot.result.errors)
        self.assertNotIn("Private", json.dumps(snapshot.manifest()))
        self.assertTrue(scanning.list_entries(self.root, "Private", policy=self.policy).errors)

    def test_hidden_and_system_entries_are_omitted(self):
        # Set real Windows attributes only on disposable fixture entries.
        set_attributes = ctypes.windll.kernel32.SetFileAttributesW
        for flag in (stat.FILE_ATTRIBUTE_HIDDEN, stat.FILE_ATTRIBUTE_SYSTEM):
            with self.subTest(flag=flag):
                self.assertTrue(set_attributes(str(self.root / "a.txt"), flag))
                snapshot = scanning.scan_files(self.root)
                self.assertFalse(snapshot.result.errors)
                self.assertEqual(snapshot.files, ())
        set_attributes(str(self.root / "a.txt"), stat.FILE_ATTRIBUTE_NORMAL)

    def test_hidden_parent_cannot_be_destination(self):
        set_attributes = ctypes.windll.kernel32.SetFileAttributesW
        self.assertTrue(set_attributes(str(self.private), stat.FILE_ATTRIBUTE_HIDDEN))
        with self.assertRaises(ValueError):
            validate_destination(self.root, "Private/a.txt")


class ConfigProtectionTests(ProtectionFixtures):
    # Persistence: preserve exclusions; corrupt policy must not silently reset.
    def test_exclusions_round_trip_without_selected_workspace(self):
        path = self.base / "state" / "config.json"
        settings = config.AppConfig(None, (self.root / "Missing", self.private))
        config.save_config(settings, path)
        self.assertEqual(config.load_config(path, strict=True), settings)

    def test_service_selection_preserves_exclusions(self):
        services = Services(self.base / "state")
        services.set_protected_folders((self.private,))
        services.choose_root(self.root)
        self.assertEqual(services.get_protected_folders(), (self.private,))
        self.assertNotIn("Private", json.dumps(services.scan(self.root).manifest()))

    def test_corrupt_config_blocks_service_instead_of_dropping_protections(self):
        services = Services(self.base / "state")
        services.state_directory.mkdir()
        path = services.state_directory / "config.json"
        for data in ('{broken', '{"protected_folders": "invalid"}', '{"protected_folders": ["relative"]}'):
            path.write_text(data)
            with self.subTest(data=data), self.assertRaises((ValueError, OSError)):
                services.choose_root(self.root)
            self.assertEqual(path.read_text(), data)


class PlanProtectionTests(ProtectionFixtures):
    # build / approve / execute: a scan and approval belong to one policy.
    def proposal(self, folder="Docs"):
        return {"moves": [{"file_id": "f1", "destination_folder": folder}]}

    def test_plan_rejects_excluded_existing_and_missing_nested_destination(self):
        policy = protection.ProtectionPolicy((self.private, self.root / "Docs" / "Secret"))
        snapshot = operations.scan_files(self.root, policy=policy)
        for folder in ("Private", "Docs/Secret"):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                operations.build_organization_plan(self.root, snapshot, self.proposal(folder),
                    proposal_scan_id=snapshot.scan_id, policy=policy)

    def test_changed_policy_requires_new_scan_and_review(self):
        snapshot = operations.scan_files(self.root)
        with self.assertRaises(ValueError):
            operations.build_organization_plan(self.root, snapshot, self.proposal(),
                proposal_scan_id=snapshot.scan_id, policy=self.policy)

    def test_approval_and_execution_reject_policy_mismatch_without_mutation(self):
        snapshot = operations.scan_files(self.root)
        plan = operations.build_organization_plan(self.root, snapshot, self.proposal(), proposal_scan_id=snapshot.scan_id)
        with self.assertRaises(ValueError):
            operations.approve_organization_plan(plan, workspace=self.root, scan_id=snapshot.scan_id,
                                                confirmed=True, policy=self.policy)
        approval = operations.approve_organization_plan(plan, workspace=self.root, scan_id=snapshot.scan_id, confirmed=True)
        report = operations.execute_organization_plan(self.root, plan, scan_id=snapshot.scan_id,
                    approval=approval, policy=self.policy, state_directory=self.base / "state")
        self.assertNotEqual(report.status, "success")
        self.assertTrue((self.root / "a.txt").exists())
        self.assertFalse((self.root / "Docs").exists())

    def test_source_becoming_hidden_after_approval_blocks_execution(self):
        snapshot = operations.scan_files(self.root)
        plan = operations.build_organization_plan(self.root, snapshot, self.proposal(), proposal_scan_id=snapshot.scan_id)
        approval = operations.approve_organization_plan(plan, workspace=self.root, scan_id=snapshot.scan_id, confirmed=True)
        ctypes.windll.kernel32.SetFileAttributesW(str(self.root / "a.txt"), stat.FILE_ATTRIBUTE_HIDDEN)
        report = operations.execute_organization_plan(self.root, plan, scan_id=snapshot.scan_id,
                    approval=approval, state_directory=self.base / "state")
        self.assertNotEqual(report.status, "success")
        self.assertTrue((self.root / "a.txt").exists())
        self.assertFalse((self.root / "Docs").exists())


class RecoveryProtectionTests(ProtectionFixtures):
    # inspect_recovery: excluded historical paths yield uncertainty, not access.
    def test_recovery_does_not_inspect_protected_destination(self):
        snapshot = operations.scan_files(self.root)
        plan = operations.build_organization_plan(self.root, snapshot,
            {"moves": [{"file_id": "f1", "destination_folder": "Private"}]},
            proposal_scan_id=snapshot.scan_id)
        with recovery.ExecutionLock(self.root, self.base / "state") as lock:
            recovery.begin_batch(lock, plan)
            recovery.record_intent(lock, plan.plan_id, plan.operations[0].plan_id)
            original = Path.lstat
            def guarded(path, *args, **kwargs):
                if path == self.private or path.is_relative_to(self.private):
                    raise AssertionError("Recovery inspected an excluded path")
                return original(path, *args, **kwargs)
            with patch.object(Path, "lstat", guarded):
                findings = recovery.inspect_recovery(lock, policy=self.policy)
            self.assertEqual(findings[0].conclusion, "uncertain")
            self.assertIn("Protected", findings[0].detail)


class ExecutionPolicyRefreshTests(ProtectionFixtures):
    # execute: settings changes between durable intent and mutation stop work.
    def test_policy_change_after_intent_blocks_native_call(self):
        services = Services(self.base / "state")
        services.choose_root(self.root)
        snapshot = services.scan(self.root)
        plan = services.plan(self.root, snapshot,
            {"moves": [{"file_id": "f1", "destination_folder": "Docs"}]},
            proposal_scan_id=snapshot.scan_id)
        approval = services.approve(plan, workspace=self.root, scan_id=snapshot.scan_id, confirmed=True)
        original = operations.record_intent
        def changed_settings(*args, **kwargs):
            result = original(*args, **kwargs)
            services.set_protected_folders((self.root / "Docs",))
            return result
        with patch.object(operations, "record_intent", side_effect=changed_settings), \
                patch.object(operations, "_create_directory") as create, \
                patch.object(operations, "_move_no_replace") as move:
            report = services.execute(self.root, plan, scan_id=snapshot.scan_id, approval=approval)
        self.assertNotEqual(report.status, "success")
        create.assert_not_called()
        move.assert_not_called()
        self.assertTrue((self.root / "a.txt").exists())

    def test_changed_then_restored_exclusions_do_not_revive_approval(self):
        services = Services(self.base / "state")
        services.choose_root(self.root)
        snapshot = services.scan(self.root)
        plan = services.plan(self.root, snapshot,
            {"moves": [{"file_id": "f1", "destination_folder": "Docs"}]},
            proposal_scan_id=snapshot.scan_id)
        approval = services.approve(plan, workspace=self.root, scan_id=snapshot.scan_id, confirmed=True)
        services.set_protected_folders((self.private,))
        services.set_protected_folders(())
        report = services.execute(self.root, plan, scan_id=snapshot.scan_id, approval=approval)
        self.assertEqual(report.status, "rejected")
        self.assertFalse((self.root / "Docs").exists())


class ProtectedExecutionIntegrationTests(ProtectionFixtures):
    # End-to-end backend: allowed moves still work with persisted exclusions.
    def test_allowed_move_preserves_excluded_subtree_across_service_restart(self):
        private_file = self.private / "secret.txt"
        private_file.write_bytes(b"private fixture")
        services = Services(self.base / "state")
        services.set_protected_folders((self.private,))
        services.choose_root(self.root)
        services = Services(self.base / "state")
        snapshot = services.scan(self.root)
        self.assertNotIn("Private", json.dumps(snapshot.manifest()))
        plan = services.plan(self.root, snapshot,
            {"moves": [{"file_id": "f1", "destination_folder": "Docs"}]},
            proposal_scan_id=snapshot.scan_id)
        approval = services.approve(plan, workspace=self.root, scan_id=snapshot.scan_id, confirmed=True)
        report = services.execute(self.root, plan, scan_id=snapshot.scan_id, approval=approval)
        self.assertEqual(report.status, "success", report.message)
        self.assertEqual((self.root / "Docs/a.txt").read_bytes(), b"fixture")
        self.assertEqual(private_file.read_bytes(), b"private fixture")

    def test_automatic_protection_survives_empty_user_exclusions(self):
        services = Services(self.base / "state")
        services.set_protected_folders(())
        # Simulated installed location: never select or mutate actual system files.
        with patch.object(protection, "system_protected_folders", return_value=(self.private,)):
            with self.assertRaises(ValueError):
                services.choose_root(self.private)
        self.assertIsNone(config.load_config(services.state_directory / "config.json", strict=True).workspace)

    def test_known_folder_api_failure_is_not_a_partial_protection_list(self):
        with patch.object(protection, "_known_folder", side_effect=OSError("API unavailable")):
            with self.assertRaisesRegex(OSError, "Cannot establish protection"):
                protection.system_protected_folders.__wrapped__()
