import tempfile
import unittest
from pathlib import Path
from agent.auth_prepare_state import persist_preparation, load_preparation


class AuthPrepareStateTests(unittest.TestCase):
    def test_persistence_and_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'state.db'
            result = dict(service='urbita-auth', status='fixture_validated', activation_enabled=False, run_id=1, attempt=1)
            persist_preparation(path, result)
            persist_preparation(path, result)
            self.assertEqual(load_preparation(path, 1, 1), result)
            self.assertIsNone(load_preparation(path, 1, 2))
            with self.assertRaises(RuntimeError):
                persist_preparation(path, dict(result, extra='conflict'))
            with self.assertRaises(ValueError):
                persist_preparation(path, dict(result, activation_enabled=True))
