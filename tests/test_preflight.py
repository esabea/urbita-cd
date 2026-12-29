import unittest
from pathlib import Path
from unittest.mock import patch
from agent.preflight import inspect

class PreflightTests(unittest.TestCase):
    @patch("agent.preflight.subprocess.run")
    def test_rejects_mutable_tag(self, run):
        with self.assertRaises(ValueError):
            inspect(Path("/opt/apps/finance"), "ghcr.io/esabea/urbita-finance:latest")
        run.assert_not_called()

    @patch("agent.preflight.subprocess.run")
    def test_rejects_relative_directory(self, run):
        with self.assertRaises(ValueError):
            inspect(Path("finance"), "ghcr.io/esabea/urbita-finance@sha256:" + "a"*64)
        run.assert_not_called()
