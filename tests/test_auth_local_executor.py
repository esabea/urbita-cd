import json
import unittest
from unittest.mock import patch, Mock
from agent.auth_local_executor import DIRECTORY, inspect_compose, dry_run

IMAGE = "ghcr.io/esabea/urbita-auth@sha256:" + "a"*64


class AuthLocalExecutorTests(unittest.TestCase):
    @patch("agent.auth_local_executor.subprocess.run")
    def test_compose(self, run):
        run.return_value = Mock(returncode=0, stdout=json.dumps(
            {"services": {"auth": {"image": IMAGE}}}))
        self.assertEqual(inspect_compose(DIRECTORY, IMAGE)["image"], IMAGE)
        self.assertEqual(run.call_args.kwargs["env"]["IMAGE"], IMAGE)
        self.assertIn("config", run.call_args.args[0])

    @patch("agent.auth_local_executor.subprocess.run")
    def test_extra_service_rejected(self, run):
        run.return_value = Mock(returncode=0, stdout=json.dumps(
            {"services": {"auth": {"image": IMAGE}, "finance": {}}}))
        with self.assertRaises(RuntimeError):
            inspect_compose(DIRECTORY, IMAGE)

    @patch("agent.auth_local_executor.inspect_compose")
    @patch("agent.auth_local_executor.plan_auth")
    def test_changed_deployment_rejected(self, plan, inspect):
        plan.side_effect = [{"previous_image": IMAGE}, {"previous_image": "changed"}]
        with self.assertRaises(RuntimeError):
            dry_run({"service": "urbita-auth", "mode": "dry-run", "image": IMAGE})

    def test_prepare_rejected(self):
        with self.assertRaises(ValueError):
            dry_run({"service": "urbita-auth", "mode": "prepare", "image": IMAGE})
