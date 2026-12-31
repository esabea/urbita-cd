import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.auth_operation_state import claim, transition, load_operation
from agent.auth_reconcile import reconcile_fixture


class AuthReconcileTests(unittest.TestCase):
    def test_ambiguous_candidate_blocks_without_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'journal.db'
            claim(db, 1, 1, network_id='a'*64, previous_id='b'*64, candidate_image_id='sha256:'+'c'*64)
            transition(db, 1, 1, 'planned', 'stopping')
            transition(db, 1, 1, 'stopping', 'starting')
            with patch('agent.auth_reconcile.load_preparation', return_value={'staged': {'candidate_image_id': 'sha256:'+'c'*64}}), patch('agent.auth_reconcile.isolated_network_id', return_value='a'*64), patch('agent.auth_reconcile.rollback_fixture') as rollback, patch('agent.auth_reconcile.discover_candidates', side_effect=RuntimeError('ambiguous')):
                with self.assertRaisesRegex(RuntimeError, 'ambiguous'):
                    reconcile_fixture(db, 1, 1, network='urbita-cd-auth-test-0123456789abcdef')
                rollback.assert_not_called()
            self.assertEqual(load_operation(db, 1, 1)['phase'], 'blocked')

    def test_recover_each_interrupted_phase(self):
        for phase in ('stopping', 'starting', 'observing', 'cleaning', 'recovering'):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as tmp:
                db = Path(tmp) / 'journal.db'
                claim(db, 1, 1, network_id='a'*64, previous_id='b'*64, candidate_image_id='sha256:'+'c'*64)
                current = 'planned'
                for target in ('stopping', 'starting', 'observing', 'cleaning', 'recovering'):
                    transition(db, 1, 1, current, target)
                    current = target
                    if current == phase:
                        break
                record = {'staged': {'candidate_image_id': 'sha256:'+'c'*64}, 'deployment': {'previous_image': 'old'}}
                with patch('agent.auth_reconcile.load_preparation', return_value=record), patch('agent.auth_reconcile.isolated_network_id', return_value='a'*64), patch('agent.auth_reconcile.discover_candidates', return_value=[]), patch('agent.auth_reconcile.rollback_fixture') as rollback:
                    self.assertEqual(reconcile_fixture(db, 1, 1, network='urbita-cd-auth-test-0123456789abcdef'), 'recovered')
                    rollback.assert_called_once()
                self.assertEqual(load_operation(db, 1, 1)['phase'], 'recovered')

    def test_remove_owned_candidate_before_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'journal.db'
            claim(db, 1, 1, network_id='a'*64, previous_id='b'*64, candidate_image_id='sha256:'+'c'*64)
            transition(db, 1, 1, 'planned', 'stopping')
            transition(db, 1, 1, 'stopping', 'starting')
            record = {'staged': {'candidate_image_id': 'sha256:'+'c'*64}, 'deployment': {'previous_image': 'old'}}
            events = []
            with patch('agent.auth_reconcile.load_preparation', return_value=record), patch('agent.auth_reconcile.isolated_network_id', return_value='a'*64), patch('agent.auth_reconcile.discover_candidates', side_effect=[['d'*64], ['d'*64], []]), patch('agent.auth_reconcile.subprocess.run', side_effect=lambda *a, **k: events.append('remove')) as remove, patch('agent.auth_reconcile.rollback_fixture', side_effect=lambda *a, **k: events.append('rollback')):
                self.assertEqual(reconcile_fixture(db, 1, 1, network='urbita-cd-auth-test-0123456789abcdef'), 'recovered')
                self.assertEqual(events, ['remove', 'rollback'])
                self.assertEqual(remove.call_args.args[0], ['docker', 'rm', '-fv', 'd'*64])
