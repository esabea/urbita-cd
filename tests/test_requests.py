import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone, timedelta
from agent.requests import parse, claim

class RequestTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.data = dict(version=1, service="urbita-finance", mode="dry-run",
                         image="ghcr.io/esabea/urbita-finance@sha256:"+"a"*64,
                         run_id=123, attempt=1,
                         expires_at=(self.now+timedelta(minutes=20)).isoformat())

    def test_valid(self):
        self.assertEqual(parse(json.dumps(self.data), self.now), self.data)

    def test_prepare_valid(self):
        self.data["mode"] = "prepare"
        self.assertEqual(parse(json.dumps(self.data), self.now), self.data)

    def test_deploy_rejected(self):
        self.data["mode"] = "deploy"
        with self.assertRaises(ValueError):
            parse(json.dumps(self.data), self.now)

    def test_expired(self):
        self.data["expires_at"] = self.now.isoformat()
        with self.assertRaises(ValueError):
            parse(json.dumps(self.data), self.now)

    def test_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"state.db"
            self.assertTrue(claim(path, self.data))
            self.assertFalse(claim(path, self.data))
