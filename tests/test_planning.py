"""Planning extraction: compatibility and unchanged approval provenance."""

import copy
import gc
import weakref
import unittest

from ui_fixtures import ControllerFixtures
from file_assistant import operations


class PlanningImportTests(unittest.TestCase):
    # Public entry points: old imports must reference the one implementation.
    def test_existing_operations_imports_are_direct_planning_exports(self):
        from file_assistant import planning
        for name in ("build_organization_plan", "assess_organization_proposal"):
            self.assertIs(getattr(operations, name), getattr(planning, name))


class PlanningApprovalBoundaryTests(ControllerFixtures):
    # build_organization_plan(): moving modules cannot issue or weaken approval.
    def test_direct_planner_requires_exact_original_plan_and_explicit_confirmation(self):
        from file_assistant import planning
        snapshot = operations.scan_files(self.root)
        plan = planning.build_organization_plan(self.root, snapshot, {"moves": []},
                                                proposal_scan_id=snapshot.scan_id)
        for candidate, confirmed in ((plan, False), (copy.deepcopy(plan), True)):
            with self.subTest(confirmed=confirmed, original=candidate is plan):
                with self.assertRaises(ValueError):
                    operations.approve_organization_plan(candidate, workspace=self.root,
                                                        scan_id=snapshot.scan_id, confirmed=confirmed)
        approval = operations.approve_organization_plan(plan, workspace=self.root,
                                                        scan_id=snapshot.scan_id, confirmed=True)
        self.assertIsInstance(approval, operations.PlanApproval)
        with self.assertRaises(ValueError):
            operations.approve_organization_plan(plan, workspace=self.root,
                                                 scan_id=snapshot.scan_id, confirmed=True)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["a.txt", "b.jpg"])

    def test_discarded_plan_releases_provenance_after_extraction(self):
        """Temporary assessment plans must not accumulate in the shared registry."""
        from file_assistant import planning
        snapshot = operations.scan_files(self.root)
        plan = planning.build_organization_plan(self.root, snapshot, {"moves": []},
                                                proposal_scan_id=snapshot.scan_id)
        key, reference = plan.plan_id, weakref.ref(plan)
        self.assertIn(key, planning._BUILT_PLANS)
        del plan
        gc.collect()
        self.assertIsNone(reference())
        self.assertNotIn(key, planning._BUILT_PLANS)
