import unittest
import json
import hmac
import hashlib
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
from agent.poller import authorize

class PollerTests(unittest.TestCase):
    @patch("agent.poller.api")
    def test_requires_successful_manual_main_workflow(self, api):
        key = b"x"*32
        body = json.dumps(dict(version=1, service="urbita-finance", mode="dry-run",
            image="ghcr.io/esabea/urbita-finance@sha256:"+"a"*64, run_id=123, attempt=1,
            expires_at=(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat()))
        issue = dict(body=json.dumps(dict(body=body, signature=hmac.new(key,body.encode(),hashlib.sha256).hexdigest())),
                     user={"login":"github-actions[bot]"})
        api.return_value = dict(path=".github/workflows/deploy.yml",head_branch="main",
                                event="workflow_dispatch",conclusion="success")
        self.assertEqual(authorize(issue,"token",key)["run_id"],123)
        api.return_value["conclusion"]="failure"
        with self.assertRaises(ValueError):
            authorize(issue,"token",key)
        api.return_value["conclusion"]="success"
        issue["user"]["login"]="someone"
        with self.assertRaises(ValueError):
            authorize(issue,"token",key)
