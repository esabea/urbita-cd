import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import auth_shared_release as release

OLD, NEW = ["ghcr.io/esabea/urbita-auth@sha256:" + letter*64 for letter in "ab"]


class SharedReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(release.shared, "DIRECTORY", Path(tmp.name)))
        self.file = release.source()
        self.file.write_bytes(OLD.encode())
        self.enterContext(patch.object(release.shared, "render", side_effect=self.render))
        self.inventory = self.enterContext(patch.object(release.shared, "running_contract"))
        self.inventory.side_effect = lambda: {"auth-internal": (self.file.read_text(),), "api-internal": ("same",)}
        self.up = self.enterContext(patch.object(release, "up"))
        self.phases = []

    def render(self, image=None):
        return {"services": {"auth-internal": {"image": image or self.file.read_text()}}}

    def transition(self, observe=lambda *args: None, authorize=lambda: None):
        return release.transition(OLD, NEW, observe, self.phases.append, authorize)

    def test_active(self):
        self.assertEqual(self.transition(), "active")
        self.assertEqual(self.phases, ["activating", "active"])
        self.assertEqual(self.file.read_text(), NEW)
        self.up.assert_called_once()

    def test_rollback(self):
        self.up.side_effect = [RuntimeError(), None]
        self.assertEqual(self.transition(), "rolled_back")
        self.assertEqual(self.phases, ["activating", "rolling_back", "rolled_back"])
        self.assertEqual(self.file.read_text(), OLD)

    def test_ambiguous(self):
        self.up.side_effect = subprocess.TimeoutExpired("compose", 1)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.transition()
        self.assertEqual(self.phases, ["activating", "blocked"])
        self.up.assert_called_once()

    def test_drift_not_overwritten(self):
        def changed(*args):
            self.file.write_text("changed")
            raise RuntimeError()
        with self.assertRaises(RuntimeError):
            self.transition(changed)
        self.assertEqual(self.file.read_text(), "changed")
        self.assertEqual(self.phases[-1], "blocked")
        self.up.assert_called_once()

    def test_denied(self):
        def deny():
            raise PermissionError()
        with self.assertRaises(PermissionError):
            self.transition(authorize=deny)
        self.assertEqual(self.file.read_text(), OLD)
        self.assertFalse(self.phases)
        self.up.assert_not_called()

    def test_default_closed_and_exclusive(self):
        with patch.dict(os.environ, {}, clear=True), patch("os.geteuid", return_value=0):
            self.assertFalse(release.permitted())
            os.environ.update(CD_AUTH_SHARED_ACTIVATE_ENABLED="1",
                              CD_AUTH_SHARED_PREPARE_ENABLED="1", CD_FINANCE_ACTIVATE_ENABLED="1")
            self.assertFalse(release.permitted())
            os.environ["CD_FINANCE_ACTIVATE_ENABLED"] = "0"
            self.assertTrue(release.permitted())
