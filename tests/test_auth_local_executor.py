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


    @patch("agent.auth_local_executor.inspect_compose")
    @patch("agent.auth_local_executor.plan_auth")
    @patch("agent.registry.verify_available")
    @patch("agent.staging.prepare")
    def test_stage_not_activation(self, stage, verify, plan, inspect):
        import tempfile
        from pathlib import Path
        from agent.auth_local_executor import prepare_images
        plan.return_value = {"previous_image": IMAGE, "previous_image_id": "sha256:"+"b"*64}
        stage.return_value = {"candidate_image_id": "sha256:"+"c"*64}
        request = {"service":"urbita-auth", "mode":"prepare", "image":IMAGE, "run_id":1, "attempt":1}
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory)/"state.db"
            result = prepare_images(request, db)
            self.assertEqual(result["status"], "images_staged")
            self.assertFalse(result["activation_enabled"])
            self.assertFalse(result["compatibility_validated"])
            with self.assertRaises(RuntimeError):
                prepare_images(request, db)
        stage.assert_called_once()
