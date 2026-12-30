import os
import tempfile
import unittest
from pathlib import Path
from agent.operation_lock import deployment_lock
from agent.auth_operation_state import claim, transition, load_operation
from agent.auth_reconcile import reconcile_fixture
from unittest.mock import patch

class AuthLockTests(unittest.TestCase):
    def test_reconcile_cannot_enter_held_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'journal.db'
            claim(db, 1, 1, network_id='a'*64, previous_id='b'*64, candidate_image_id='sha256:'+'c'*64)
            transition(db, 1, 1, 'planned', 'stopping')
            with deployment_lock(Path(str(db)+'.lock')):
                with patch('agent.auth_reconcile.load_preparation') as preparation:
                    with self.assertRaises(BlockingIOError):
                        reconcile_fixture(db, 1, 1, network='urbita-cd-auth-test-0123456789abcdef')
                    preparation.assert_not_called()
            self.assertEqual(load_operation(db, 1, 1)['phase'], 'stopping')
