import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.restore import restore

class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / "backup.dump"
        path.write_bytes(b"archive")
        self.archive = dict(path=str(path), sha256=hashlib.sha256(b"archive").hexdigest(), archive_checked=True)
        self.calls = []

    def fake_run(self, args, **kwargs):
        self.calls.append(args)
        if args[1] == "inspect":
            return ("sha256:" + "a" * 64).encode()
        if "psql" in args and b"SELECT count(*) FROM finance.alembic_version" in kwargs.get("input", b""):
            return b"1\nrev\n0\n3\n2\n1\n62\n1\n"
        return b""

    def test_success(self):
        with patch("agent.restore.run", side_effect=self.fake_run):
            self.assertTrue(restore(self.archive, "rev"))
        create = self.calls[1]
        self.assertIn("--network", create)
        self.assertEqual(create[create.index("--network")+1], "none")
        self.assertNotIn("-v", create)
        self.assertNotIn("-p", create)
        self.assertEqual(self.calls[-1][:3], ["docker", "rm", "-fv"])
        self.assertEqual(sum("pg_restore" in c for c in self.calls), 3)

    def test_bad_checksum(self):
        self.archive["sha256"] = "0" * 64
        with patch("agent.restore.run", side_effect=self.fake_run):
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                restore(self.archive, "rev")
        self.assertEqual(len(self.calls), 1)

    def test_restore_failure_cleans_up(self):
        def fail(args, **kwargs):
            if "pg_restore" in args:
                raise RuntimeError("restore failed")
            return self.fake_run(args, **kwargs)
        with patch("agent.restore.run", side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, "restore failed"):
                restore(self.archive, "rev")
        self.assertEqual(self.calls[-1][:3], ["docker", "rm", "-fv"])

    def test_wrong_revision(self):
        with patch("agent.restore.run", side_effect=self.fake_run):
            with self.assertRaisesRegex(RuntimeError, "validation failed"):
                restore(self.archive, "other")
        self.assertEqual(self.calls[-1][:3], ["docker", "rm", "-fv"])
