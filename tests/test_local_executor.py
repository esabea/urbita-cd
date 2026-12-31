import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.local_executor import deployment_lock, persist_image, inspect_compose

IMAGE = "ghcr.io/esabea/urbita-finance@sha256:" + "a" * 64

class ExecutorTests(unittest.TestCase):
    def test_lock_excludes_second_caller(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lock"
            with deployment_lock(path):
                with self.assertRaises(BlockingIOError):
                    with deployment_lock(path):
                        pass
            with deployment_lock(path):
                pass

    def test_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            with patch("agent.local_executor.inspect_compose", return_value={"images": {"finance": IMAGE, "importer": IMAGE}}):
                persist_image(directory, IMAGE)
            self.assertEqual(json.loads((directory / "cd-image.compose.yaml").read_text())["services"]["finance"]["image"], IMAGE)
            self.assertEqual(len(list(directory.iterdir())), 1)

    def test_failed_validation_preserves_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            override = directory / "cd-image.compose.yaml"
            override.write_text("previous")
            with patch("agent.local_executor.inspect_compose", side_effect=RuntimeError("invalid")):
                with self.assertRaises(RuntimeError):
                    persist_image(directory, IMAGE)
            self.assertEqual(override.read_text(), "previous")
            self.assertEqual(len(list(directory.iterdir())), 1)

    def test_reject_mutable_image(self):
        with self.assertRaises(ValueError):
            persist_image(Path("/unused"), "ghcr.io/esabea/urbita-finance:latest")

    def test_inspect_redacts_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("agent.local_executor.subprocess.run") as run:
                run.return_value.returncode = 0
                run.return_value.stdout = json.dumps({"services": {s: {"image": IMAGE, "environment": {"SECRET": "private"}} for s in ("finance", "importer")}})
                result = inspect_compose(Path(tmp))
            self.assertNotIn("private", json.dumps(result))
            self.assertFalse(result["activation_enabled"])

    @patch("agent.local_executor.subprocess.run")
    def test_only_executor_docker_config(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = json.dumps({"services": {s: {"image": IMAGE} for s in ("finance", "importer")}})
        for config in ("/etc/urbita-cd/docker", "/tmp/other"):
            with patch.dict("os.environ", DOCKER_CONFIG=config, DOCKER_HOST="invalid", CD_REQUEST_KEY="fixture"):
                inspect_compose(Path("/unused"))
                env = run.call_args.kwargs["env"]
                self.assertEqual(env.get("DOCKER_CONFIG"), config if config.startswith("/etc/") else None)
                self.assertEqual(set(env)-{"DOCKER_CONFIG"}, {"HOME", "PATH"})
