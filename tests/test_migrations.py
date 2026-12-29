import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.migrations import upgrade

IMAGE = "ghcr.io/esabea/urbita-finance@sha256:" + "a"*64

class MigrationTests(unittest.TestCase):
    @patch("agent.migrations.subprocess.run")
    def test_missing_approval(self, run):
        with self.assertRaises(ValueError):
            upgrade(Path("/opt/finance"), IMAGE, approved_image=IMAGE,
                    backup_verified=False, backward_compatible=True)
        run.assert_not_called()

    @patch("agent.migrations.subprocess.run")
    def test_explicit_upgrade(self, run):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            (directory/"secrets").mkdir()
            (directory/"secrets/migration.env").touch()
            (directory/"migration.compose.yaml").touch()
            run.return_value.returncode = 0
            upgrade(directory, IMAGE, approved_image=IMAGE,
                    backup_verified=True, backward_compatible=True)
            self.assertEqual(run.call_args.args[0][-3:], ["alembic", "upgrade", "head"])
            self.assertIn("never", run.call_args.args[0])
            self.assertIn("urbita-finance-migration", run.call_args.args[0])
            self.assertIn("migration.compose.yaml", run.call_args.args[0])
            run.return_value.returncode = 1
            with self.assertRaises(RuntimeError):
                upgrade(directory, IMAGE, approved_image=IMAGE,
                        backup_verified=True, backward_compatible=True)


    def test_revision_gate(self):
        from agent.migrations import require_no_migration
        self.assertEqual(require_no_migration(["abc"], ["abc"]), "abc")
        with self.assertRaises(RuntimeError):
            require_no_migration(["abc"], ["def"])
        for invalid in ([], ["a", "b"], [None], "abc", ["a b"]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                require_no_migration(invalid, ["abc"])
