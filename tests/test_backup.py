import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from subprocess import CalledProcessError, CompletedProcess
from agent.backup import backup, validate_archive

TABLES = ['alembic_version', 'finance_accounts', 'finance_connections', 'finance_source_state', 'finance_transactions']
TOC = '\n'.join(f'{i}; 0 123 {kind} finance {table} owner' for i, (kind, table) in enumerate(((kind, table) for kind in ('TABLE', 'TABLE DATA') for table in TABLES), 1))

class BackupTests(unittest.TestCase):
    @patch("agent.backup.subprocess.run")
    def test_backup(self, run):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            def execute(args, **kwargs):
                if "pg_dump" in args:
                    kwargs["stdout"].write(b"archive")
                else:
                    return CompletedProcess(args, 0, stdout=TOC.encode())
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

    def test_archive_missing_tables(self):
        with self.assertRaises(RuntimeError):
            validate_archive("1; 0 123 TABLE finance alembic_version owner")

    def test_archive_foreign_schema(self):
        with self.assertRaises(RuntimeError):
            validate_archive(TOC + "\n99; 0 123 TABLE public users owner")
