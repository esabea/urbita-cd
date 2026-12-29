import tempfile
import unittest
from pathlib import Path
from agent.requests import initialize, claim_with_issue, finish, recover, pending, delivered

class RecoveryTests(unittest.TestCase):
    def test_interrupted_claim(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory)/"state.db"
            request = {"run_id": 1, "attempt": 1}
            initialize(db)
            self.assertTrue(claim_with_issue(db, request, 42))
            initialize(db)
            recover(db)
            self.assertIn("interrupted", pending(db)[0][3])
            self.assertFalse(claim_with_issue(db, request, 42))
            delivered(db, 1, 1)
            self.assertEqual(pending(db), [])

    def test_completed_result_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory)/"state.db"
            request = {"run_id": 2, "attempt": 1}
            initialize(db)
            claim_with_issue(db, request, 43)
            finish(db, request, "passed")
            recover(db)
            self.assertEqual(pending(db), [(2, 1, 43, "passed")])
