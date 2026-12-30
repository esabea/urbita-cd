import os
import signal
import sqlite3
import unittest
from unittest.mock import patch
from agent.reconcile import reconcile
import test_orchestrator as fixtures
from test_orchestrator import NEW, NEW_ID

class CrashRecoveryTests(unittest.TestCase):
    def test_killed_activation_reconciles(self):
        fixture = fixtures.OrchestratorTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.m["activate"].side_effect = lambda *a, **k: os.kill(os.getpid(), signal.SIGKILL)
        pid = os.fork()
        if pid == 0:
            try:
                fixture.deploy()
            finally:
                os._exit(99)
        _, status = os.waitpid(pid, 0)
        self.assertTrue(os.WIFSIGNALED(status))
        self.assertEqual(os.WTERMSIG(status), signal.SIGKILL)
        self.assertEqual(fixture.state(), "activating")
        self.assertEqual(os.stat(str(fixture.journal)+".lock").st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(RuntimeError, "Unresolved deployment"):
            fixture.deploy(2)
        actual = dict(previous_image=NEW, previous_image_id=NEW_ID)
        with patch("agent.reconcile.plan", return_value=actual), patch("agent.reconcile.inspect_compose", return_value={"images":{"finance":NEW,"importer":NEW}}), patch("agent.reconcile.probe", return_value=(["rev"],["rev"],["rev"])), patch("agent.reconcile.check", return_value={"ready":True}):
            self.assertEqual(reconcile(fixture.directory, fixture.journal, 1, 1), "completed")
        self.assertEqual(fixture.state(), "completed")
        fixture.m["activate"].side_effect = None
        self.assertEqual(fixture.deploy(2), "completed")
