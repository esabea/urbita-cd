import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.prepare import prepare, retain
from agent.poller import poll
from agent.requests import initialize, pending

class PrepareTests(unittest.TestCase):
    def test_retention(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for i in range(1, 13):
                path = directory / f"finance-{i}-1.dump"
                path.touch()
                os.utime(path, (i, i))
            (directory / "unrelated.dump").touch()
            (directory / "finance-99-1.dump").symlink_to("unrelated.dump")
            retain(directory)
            self.assertFalse((directory / "finance-1-1.dump").exists())
            self.assertFalse((directory / "finance-2-1.dump").exists())
            self.assertTrue((directory / "finance-3-1.dump").exists())
            self.assertTrue((directory / "unrelated.dump").exists())
            self.assertTrue((directory / "finance-99-1.dump").is_symlink())

    def test_prepare_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "state.db"
            initialize(db)
            request = dict(mode="prepare", run_id=1, attempt=1)
            with patch.dict(os.environ, {"CD_PREPARE_ENABLED": "0"}), \
                 patch("agent.poller.api", return_value=[dict(title="CD prepare 1-1", number=1)]), \
                 patch("agent.poller.authorize", return_value=request), \
                 patch("agent.poller.prepare") as execute:
                poll("token", b"key", Path(tmp), db)
                execute.assert_not_called()
            self.assertIn("failed", pending(db)[0][3])

    def test_prepare_success(self):
        request = dict(image="candidate", run_id=1, attempt=1)
        deployment = dict(previous_image="previous", previous_image_id="id")
        with patch("agent.prepare.verify_available"), \
             patch("agent.prepare.plan", return_value=deployment), \
             patch("agent.prepare.stage", return_value={"rollback_tag": "tag"}), \
             patch("agent.prepare.probe", return_value=(["a"], ["a"], ["b"])), \
             patch("agent.prepare.Path"), \
             patch("agent.prepare.retain") as retention, \
             patch("agent.prepare.restore", return_value=True) as restored, \
             patch("agent.prepare.backup", return_value={"archive_checked": True, "sha256": "hash"}):
            result = prepare("/protected", request)
            self.assertIn("No deployment performed", result)
            self.assertIn("inconsistent: True", result)
            retention.assert_called_once()
            restored.assert_called_once()
            self.assertIn("isolated restore passed", result)
            restored.return_value = False
            retention.reset_mock()
            with self.assertRaisesRegex(RuntimeError, "restore validation failed"):
                prepare("/protected", request)
            retention.assert_not_called()
