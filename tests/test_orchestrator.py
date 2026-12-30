import os
import fcntl
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from contextlib import ExitStack
from agent.orchestrator import execute

OLD = "ghcr.io/esabea/urbita-finance@sha256:" + "a"*64
NEW = "ghcr.io/esabea/urbita-finance@sha256:" + "b"*64
OLD_ID = "sha256:" + "c"*64
NEW_ID = "sha256:" + "d"*64

class OrchestratorTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.directory = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.journal = self.directory / "journal.db"
        self.m = {name: stack.enter_context(patch("agent.orchestrator."+name))
                  for name in ("verify_available","plan","prepare","backup","restore","activate","check","rollback")}
        self.m["plan"].return_value = dict(previous_image=OLD, candidate_image=NEW,
            previous_image_id=OLD_ID, change_required=True)
        self.m["prepare"].return_value = dict(candidate_image_id=NEW_ID)
        self.m["backup"].return_value = dict(archive_checked=True)
        self.m["restore"].return_value = True
        self.m["check"].return_value = dict(api_ready=True)
        self.m["rollback"].return_value = dict(api_ready=True)
        self.probe = Mock(return_value=(["rev"],["rev"],["rev"]))

    def deploy(self, run_id=1):
        return execute(self.directory,NEW,run_id,1,journal=self.journal,
                       approved_image=NEW,backup_directory=self.directory,
                       pg_service="finance",pg_database="urbita",revision_probe=self.probe)

    def state(self):
        with sqlite3.connect(self.journal) as db:
            return db.execute("SELECT phase FROM deployments WHERE run_id=1").fetchone()[0]

    def test_success(self):
        self.assertEqual(self.deploy(),"completed")
        self.assertEqual(self.state(),"completed")
        self.m["activate"].assert_called_once_with(self.directory,NEW,NEW_ID,approved_image=NEW)
        self.m["rollback"].assert_not_called()

    def test_no_change(self):
        self.m["plan"].return_value["change_required"] = False
        self.assertEqual(self.deploy(),"no_change")
        self.m["backup"].assert_not_called()
        self.m["activate"].assert_not_called()

    def test_registry_failure(self):
        self.m["verify_available"].side_effect = RuntimeError("unavailable")
        with self.assertRaises(RuntimeError): self.deploy()
        self.assertEqual(self.state(),"preparation_failed")
        self.m["activate"].assert_not_called()

    def test_schema_mismatch(self):
        self.probe.return_value = (["rev"],["rev"],["other"])
        with self.assertRaises(RuntimeError): self.deploy()
        self.assertEqual(self.state(),"preparation_failed")
        self.m["backup"].assert_not_called()

    def test_backup_failure(self):
        self.m["backup"].return_value = dict(archive_checked=False)
        with self.assertRaises(RuntimeError): self.deploy()
        self.assertEqual(self.state(),"preparation_failed")
        self.m["activate"].assert_not_called()

    def test_restore_failure(self):
        self.m["restore"].return_value = False
        with self.assertRaises(RuntimeError): self.deploy()
        self.assertEqual(self.state(),"preparation_failed")
        self.m["activate"].assert_not_called()

    def test_restore_exception(self):
        self.m["restore"].side_effect = RuntimeError("restore failed")
        with self.assertRaises(RuntimeError): self.deploy()
        self.assertEqual(self.state(),"preparation_failed")
        self.m["activate"].assert_not_called()

    def test_restore_before_activation(self):
        def activate_after_restore(*args, **kwargs):
            self.m["restore"].assert_called_once_with(self.m["backup"].return_value, "rev")
            self.assertTrue(self.m["backup"].return_value["restore_tested"])
        self.m["activate"].side_effect = activate_after_restore
        self.assertEqual(self.deploy(),"completed")

    def test_deployment_drift(self):
        initial = self.m["plan"].return_value
        self.m["plan"].side_effect = [initial, dict(initial, previous_image_id=NEW_ID)]
        with self.assertRaises(RuntimeError): self.deploy()
        self.assertEqual(self.state(),"preparation_failed")
        self.m["activate"].assert_not_called()

    def test_activation_failure(self):
        self.m["activate"].side_effect = RuntimeError("failed")
        self.assertEqual(self.deploy(),"rolled_back")
        self.assertEqual(self.state(),"rolled_back")
        self.m["rollback"].assert_called_once()

    def test_health_failure(self):
        self.m["check"].side_effect = RuntimeError("unhealthy")
        self.assertEqual(self.deploy(),"rolled_back")

    def test_rollback_failure(self):
        self.m["activate"].side_effect = RuntimeError("failed")
        self.m["rollback"].side_effect = RuntimeError("failed")
        with self.assertRaises(RuntimeError): self.deploy()
        self.assertEqual(self.state(),"manual_recovery")
        with self.assertRaises(RuntimeError): self.deploy(2)

    def test_interrupted_preparation_allows_new_request(self):
        self.m["restore"].side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt): self.deploy()
        self.assertEqual(self.state(),"restoring")
        self.m["restore"].side_effect = None
        self.assertEqual(self.deploy(2),"completed")
        self.assertEqual(self.state(),"preparation_failed")
        self.m["activate"].assert_called_once()

    def test_interrupted_preparation_cannot_replay(self):
        self.m["backup"].side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt): self.deploy()
        self.m["backup"].side_effect = None
        with self.assertRaises(sqlite3.IntegrityError): self.deploy()
        self.assertEqual(self.state(),"preparation_failed")
        self.m["activate"].assert_not_called()

    def test_interruption(self):
        self.m["activate"].side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt): self.deploy()
        self.assertEqual(self.state(),"activating")
        with self.assertRaises(RuntimeError): self.deploy(2)

    def test_duplicate(self):
        self.deploy()
        with self.assertRaises(sqlite3.IntegrityError): self.deploy()
        self.m["activate"].assert_called_once()

    def test_lock(self):
        fd = os.open(str(self.journal)+".lock", os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd,"a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError): self.deploy()
        self.m["activate"].assert_not_called()
