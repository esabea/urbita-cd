import os
import tempfile
import unittest
from pathlib import Path
from agent.operation_lock import deployment_lock, existing_auth_lock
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

    def test_conflict_both_directions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy"
            path.touch(mode=0o600)
            for first, second in ((deployment_lock, existing_auth_lock),
                                  (existing_auth_lock, deployment_lock)):
                with first(path), self.assertRaises(BlockingIOError), second(path):
                    self.fail("Lock bypassed")

    def test_existing_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy"
            with self.assertRaises(FileNotFoundError), existing_auth_lock(path):
                self.fail()
            self.assertFalse(path.exists())
            path.touch()
            path.chmod(0o644)
            with self.assertRaises(RuntimeError), existing_auth_lock(path):
                self.fail()
            path.chmod(0o600)
            with patch("os.geteuid", return_value=path.stat().st_uid+1):
                with self.assertRaises(RuntimeError), existing_auth_lock(path):
                    self.fail()
            alias = Path(tmp) / "alias"
            alias.symlink_to(path)
            with self.assertRaises(OSError), existing_auth_lock(alias):
                self.fail()
            alias.unlink()
            os.link(path, alias)
            with self.assertRaises(RuntimeError), existing_auth_lock(path):
                self.fail()
