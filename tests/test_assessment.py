"""T17: read-only candidate filtering never grants plan/approval authority."""

import json
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from unittest.mock import patch

from file_assistant import operations, ollama_client
from file_assistant.models import ScanResult
from test_operations import PlanningFixtures
from test_ollama_client import connections
from ui_fixtures import ControllerFixtures


class CandidateStructureTests(PlanningFixtures):
    """parse_candidate_proposal: strict envelope and IDs, deferred destination eligibility."""

    def test_bad_destination_is_data_but_strict_parser_still_rejects_it(self):
        """A candidate parse cannot replace strict planning validation."""
        snapshot = self.snapshot()
        proposal = self.proposal(snapshot, {"alpha.txt": "../escape", "beta.jpg": "Safe"})
        self.assertEqual(ollama_client.parse_candidate_proposal(json.dumps(proposal), snapshot.manifest()), proposal)
        with self.assertRaises(ValueError):
            ollama_client.parse_proposal(json.dumps(proposal), snapshot.manifest())

    def test_structural_errors_are_never_filtered(self):
        """Unknown/duplicate IDs, invalid types, extra fields and ambiguous JSON block globally."""
        manifest = self.snapshot().manifest()
        invalid = [
            '{"moves":[],"moves":[]}', '{"moves":NaN}', '{"moves":[],"approved":true}',
            '{"moves":[{"file_id":"unknown","destination_folder":"Safe"}]}',
            '{"moves":[{"file_id":"f1","destination_folder":null}]}',
            '{"moves":[{"file_id":"f1","destination_folder":"../bad"},'
            '{"file_id":"f1","destination_folder":"Safe"}]}',
        ]
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                ollama_client.parse_candidate_proposal(payload, manifest)
        with self.assertRaises(ValueError):
            ollama_client.parse_candidate_proposal(' ' * (ollama_client.MAX_RESPONSE_BYTES + 1), manifest)

    def test_candidate_conversation_keeps_rejected_history_bounded_and_inert(self):
        """Follow-ups may include prior rejected destinations without granting them authority."""
        manifest = self.snapshot().manifest()
        reply = {"kind": "proposal", "message": "I suggest these moves.", "moves": [
            {"file_id": "f1", "destination_folder": "../bad"},
            {"file_id": "f2", "destination_folder": "Safe"}]}
        with patch('file_assistant.ollama_client.HTTPConnection', side_effect=connections(json.dumps(reply))):
            first = ollama_client.request_conversation(manifest, "Organize", model="fixture", candidate_review=True)
        self.assertEqual(first, reply)
        history = [{"request": "Organize", "reply": first}]
        with patch('file_assistant.ollama_client.HTTPConnection', side_effect=connections(json.dumps(reply))):
            self.assertEqual(ollama_client.request_conversation(
                manifest, "Keep the safe move", model="fixture", history=history, candidate_review=True), reply)
        with patch('file_assistant.ollama_client.HTTPConnection', side_effect=connections(json.dumps(reply))):
            with self.assertRaises(ValueError):
                ollama_client.request_conversation(manifest, "Organize", model="fixture")


class AssessmentTests(PlanningFixtures):
    """assess_organization_proposal: exclusions are bounded data, never executable plans."""

    def assess(self, proposal, snapshot=None):
        snapshot = snapshot or self.snapshot()
        return operations.assess_organization_proposal(self.root, snapshot, proposal,
                                                       proposal_scan_id=snapshot.scan_id)

    def test_mixed_destinations_keep_safe_candidates_without_creating_anything(self):
        """Reject traversal visibly, preserving the original proposal and all file contents."""
        snapshot = self.snapshot()
        proposal = self.proposal(snapshot, {"alpha.txt": "Projects/Safe", "beta.jpg": "../bad"})
        before = json.dumps(proposal)
        with patch.object(Path, 'open', side_effect=AssertionError('content read')), \
             patch.object(Path, 'mkdir', side_effect=AssertionError('creation')):
            result = self.assess(proposal, snapshot)
        self.assertEqual(result.proposal(), {"moves": [proposal['moves'][0]]})
        self.assertEqual([(r.file_id, r.filename, r.destination_folder) for r in result.rejected],
                         [('f2', 'beta.jpg', '../bad')])
        self.assertIn('traversal', result.rejected[0].reason)
        self.assertEqual(json.dumps(proposal), before)
        with self.assertRaises(FrozenInstanceError):
            result.accepted = ()
        with self.assertRaises(ValueError):
            operations.approve_organization_plan(result, workspace=self.root,
                                                scan_id=snapshot.scan_id, confirmed=True)
        plan = self.build(snapshot, result.proposal())
        self.assertEqual([op.request.destination for op in plan.operations],
                         ['Projects', 'Projects/Safe', 'Projects/Safe/alpha.txt'])
        self.assertEqual(self.build(snapshot, result.proposal(), selected_file_ids=()).operations, ())
        self.assertFalse((self.root / 'Projects').exists())

    def test_all_invalid_and_omitted_files_produce_no_operations(self):
        """An empty accepted set stays a no-op, including all-invalid proposals."""
        snapshot = self.snapshot()
        result = self.assess(self.proposal(snapshot, {'alpha.txt': 'CON', 'beta.jpg': '../bad'}), snapshot)
        self.assertEqual(result.proposal(), {'moves': []})
        self.assertEqual(len(result.rejected), 2)
        self.assertEqual(self.build(snapshot, result.proposal()).operations, ())

    def test_file_folder_collisions_exclude_every_participant_case_insensitively(self):
        """Neither the file producer nor consumers of its conflicting folder may win."""
        (self.root / 'third.txt').touch()
        snapshot = self.snapshot()
        proposal = self.proposal(snapshot, {'alpha.txt': 'A', 'beta.jpg': 'a/ALPHA.TXT/Child',
                                            'third.txt': 'Independent'})
        result = self.assess(proposal, snapshot)
        self.assertEqual([r.file_id for r in result.rejected], ['f1', 'f2'])
        self.assertEqual([m.file_id for m in result.accepted], ['f3'])
        self.assertTrue(all('collision' in r.reason.lower() for r in result.rejected))

    def test_occupied_shared_ancestor_excludes_all_dependents(self):
        """Every candidate depending on a file-as-folder is excluded together."""
        (self.root / 'Projects').mkdir()
        (self.root / 'Projects/Blocked').touch()
        (self.root / 'third.txt').touch()
        snapshot = self.snapshot()
        proposal = self.proposal(snapshot, {'alpha.txt': 'Projects/Blocked/A',
                                            'beta.jpg': 'projects/blocked/B', 'third.txt': 'Other'})
        result = self.assess(proposal, snapshot)
        self.assertEqual(len(result.rejected), 2)
        self.assertEqual([m.file_id for m in result.accepted], ['f3'])
        self.assertFalse((self.root / 'Other').exists())

    def test_occupied_target_does_not_exclude_independent_sibling(self):
        """A leaf conflict is local to that move, not to the whole shared folder."""
        (self.root / 'A/B').mkdir(parents=True)
        (self.root / 'A/B/ALPHA.TXT').touch()
        snapshot = self.snapshot()
        result = self.assess(self.proposal(snapshot, {'alpha.txt': 'A/B', 'beta.jpg': 'A/B'}), snapshot)
        self.assertEqual([r.file_id for r in result.rejected], ['f1'])
        self.assertEqual([m.file_id for m in result.accepted], ['f2'])

    def test_stale_rejected_source_still_blocks_entire_assessment(self):
        """An invalid destination must not hide a changed or unsafe source."""
        snapshot = self.snapshot()
        (self.root / 'alpha.txt').write_bytes(b'changed source')
        with self.assertRaises(ValueError):
            self.assess(self.proposal(snapshot, {'alpha.txt': '../bad', 'beta.jpg': 'Safe'}), snapshot)

    def test_incomplete_or_wrong_scan_and_unexpected_failures_block_globally(self):
        """No broad exception-and-continue loop may turn uncertain safety into filtering."""
        snapshot = self.snapshot()
        proposal = self.proposal(snapshot)
        with self.assertRaises(ValueError):
            self.assess(proposal, replace(snapshot, result=ScanResult((), ('failed',), False)))
        with self.assertRaises(ValueError):
            operations.assess_organization_proposal(self.root, snapshot, proposal, proposal_scan_id='old')
        with patch('file_assistant.planning.build_organization_plan', side_effect=PermissionError('unreadable')):
            with self.assertRaises(PermissionError):
                self.assess(proposal, snapshot)

    def test_unsafe_ancestor_blocks_globally_instead_of_filtering_around_it(self):
        """Redirects are not ordinary occupied destinations and cannot be ignored."""
        (self.root / 'A/B').mkdir(parents=True)
        snapshot = self.snapshot()
        with patch.object(Path, 'is_junction', new=lambda p: p == self.root / 'A/B'):
            with self.assertRaises(ValueError):
                self.assess(self.proposal(snapshot, {'alpha.txt': 'A/B', 'beta.jpg': 'Safe'}), snapshot)


class PartialReviewTests(ControllerFixtures):
    """UI review contains only accepted moves and requires a new exact-plan confirmation."""

    def test_mixed_review_discloses_rejections_and_never_resurrects_them_on_selection(self):
        """Selection rebuilds preserve rejection evidence and cannot introduce excluded IDs."""
        self.ready()
        self.services.reply['moves'][1]['destination_folder'] = '../bad'
        self.c.send('Organize')
        self.worker.run()
        self.assertEqual(self.c.state, 'reviewable')
        card = self.c.cards[-1]
        self.assertEqual(len(card.rejected), 1)
        self.assertEqual([m['file_id'] for m in card.proposal['moves']], ['f1'])
        self.assertEqual(self.c.history[-1]['reply']['moves'][1]['destination_folder'], '../bad')
        old = self.c.plan
        self.c.open_confirmation(old.plan_id)
        self.c.select_moves(old.plan_id, ())
        self.assertEqual(self.worker.jobs, [])
        self.assertIsNone(self.c.confirmation)
        self.assertFalse(self.c.confirm_moves(old.plan_id))
        self.assertEqual(len(card.rejected), 1)
        self.assertEqual(card.selected, ())
        self.assertFalse(self.c.open_confirmation(old.plan_id))
        self.assertFalse((self.root / 'Docs').exists())

    def test_all_invalid_has_no_apply_and_reports_every_rejection(self):
        """No valid candidates means no executable review and no Apply action."""
        self.ready()
        for move in self.services.reply['moves']:
            move['destination_folder'] = '../bad'
        self.c.send('Organize')
        self.worker.run()
        text = self.c.messages[-1][1]
        self.assertIn('a.txt', text)
        self.assertIn('b.jpg', text)
        self.assertIn('Rejected', text)
        self.assertFalse(self.c.open_confirmation('anything'))
        self.assertIsNone(self.c.plan)


class PartialExecutionTests(ControllerFixtures):
    """Real planner/executor on disposable files; fake HTTP supplies proposals only."""

    def test_only_retained_reviewed_moves_execute_and_raw_diagnostics_remain_separate(self):
        """Rejected files and unused folders never reach execution, even after deselection."""
        from file_assistant.ui import ConversationController, Services
        from file_assistant.ui.developer_details import diagnostic_summary
        self.c = ConversationController(Services(self.area / 'state'), self.worker)
        self.ready()
        reply = {'kind': 'proposal', 'message': 'I suggest these moves.', 'moves': [
            {'file_id': 'f1', 'destination_folder': 'Projects/Safe'},
            {'file_id': 'f2', 'destination_folder': '../bad'}]}
        with patch('file_assistant.ollama_client.HTTPConnection', side_effect=connections(json.dumps(reply))):
            self.c.send('Organize')
            self.worker.run()
        plan = self.c.plan
        self.assertIsNotNone(plan)
        self.assertIsNone(self.c.confirmation)
        record, = self.c.services.diagnostics.snapshot()
        self.assertEqual(json.loads(record.raw_content), reply)
        self.assertEqual(json.loads(record.proposal_json)['moves'], reply['moves'])
        self.assertIn('structure/IDs only', diagnostic_summary(record))
        self.assertEqual([m['file_id'] for m in self.c.cards[-1].proposal['moves']], ['f1'])
        self.assertFalse((self.root / 'Projects').exists())
        self.assertFalse(self.c.confirm_moves(plan.plan_id))
        self.c.open_confirmation(plan.plan_id)
        self.c.confirm_moves(plan.plan_id)
        self.worker.run()
        self.assertEqual(self.c.report.status, 'success', self.c.report.message)
        self.assertEqual((self.root / 'Projects/Safe/a.txt').read_bytes(), b'alpha')
        self.assertEqual((self.root / 'b.jpg').read_bytes(), b'beta')
        self.assertEqual([r.file_id for r in self.c.cards[-1].rejected], ['f2'])

    def test_late_partial_assessment_after_rescan_cannot_restore_old_review(self):
        """Revision binding also applies to a reduced candidate plan."""
        self.ready()
        self.services.reply['moves'][1]['destination_folder'] = '../bad'
        self.c.send('Organize')
        self.worker.compute()
        self.c.rescan()
        self.worker.deliver()
        self.worker.run()
        self.assertIsNone(self.c.plan)
        self.assertIsNone(self.c.confirmation)
        self.assertEqual(self.c.state, 'ready')

    def test_excluded_id_cannot_be_selected_into_retained_plan(self):
        """Forged selection cannot bypass the strict retained-proposal boundary."""
        self.ready()
        self.services.reply['moves'][1]['destination_folder'] = '../bad'
        self.c.send('Organize')
        self.worker.run()
        old = self.c.plan
        self.c.open_confirmation(old.plan_id)
        self.assertFalse(self.c.select_moves(old.plan_id, ('f1', 'f2')))
        self.assertEqual(self.worker.jobs, [])
        self.assertIsNone(self.c.plan)
        self.assertIsNone(self.c.confirmation)
        self.assertFalse((self.root / 'Docs').exists())
