import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.requests import initialize, claim_with_issue, finish, pending, delivered
from agent.poller import poll

class ProcessedIssueTests(unittest.TestCase):
    def test_processed_issues_skipped(self):
        with tempfile.TemporaryDirectory() as root:
            db = Path(root) / "state.db"
            initialize(db)
            request = dict(run_id=123, attempt=1)
            claim_with_issue(db, request, 5)
            finish(db, request, "result")
            issue = dict(number=5, title="CD prepare 123-1")
            with patch("agent.poller.api", return_value=[issue]), patch("agent.poller.authorize") as auth:
                poll("token", b"key", Path(root), db)
                auth.assert_not_called()
                self.assertEqual(pending(db), [(123, 1, 5, "result")])
                delivered(db, 123, 1)
                poll("token", b"key", Path(root), db)
                auth.assert_not_called()
                self.assertEqual(pending(db), [])

    def test_new_issue_still_authorized(self):
        with tempfile.TemporaryDirectory() as root:
            db = Path(root) / "state.db"
            initialize(db)
            issue = dict(number=6, title="CD prepare 124-1")
            with patch("agent.poller.api", return_value=[issue]), patch("agent.poller.authorize", side_effect=ValueError) as auth:
                poll("token", b"key", Path(root), db)
                auth.assert_called_once_with(issue, "token", b"key")
