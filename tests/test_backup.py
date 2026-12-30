import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from subprocess import CalledProcessError
from agent.backup import backup

class BackupTests(unittest.TestCase):
    @patch("agent.backup.subprocess.run")
    def test_backup(self, run):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            def execute(args, **kwargs):
                if "pg_dump" in args:
                    kwargs["stdout"].write(b"archive")
            run.side_effect = execute
            result = backup(directory, "finance", "urbita", 1, 1)
            self.assertTrue(Path(result["path"]).is_file())
            self.assertFalse(result["restore_tested"])
            self.assertIn("--schema=finance", run.call_args_list[0].args[0])
            self.assertEqual(run.call_args_list[0].args[0][-1], "urbita")
            with self.assertRaises(FileExistsError):
                backup(directory, "finance", "urbita", 1, 1)

    @patch("agent.backup.subprocess.run")
    def test_failure(self, run):
        with tempfile.TemporaryDirectory() as root:
            run.side_effect = CalledProcessError(1, "pg_dump")
            with self.assertRaises(CalledProcessError):
                backup(Path(root), "finance", "urbita", 1, 1)
            self.assertEqual(list(Path(root).iterdir()), [])

    @patch("agent.backup.subprocess.run")
    def test_other_database_rejected(self, run):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                backup(Path(root), "finance", "finance", 1, 1)
            run.assert_not_called()
