import unittest
from pathlib import Path
from unittest.mock import patch
from agent.rollback import rollback

IMAGE = "ghcr.io/esabea/urbita-finance@sha256:" + "a"*64
ID = "sha256:" + "b"*64

class RollbackTests(unittest.TestCase):
    @patch("agent.rollback.check")
    @patch("agent.rollback.activate")
    def test_rollback(self, activate, check):
        directory = Path("/opt/finance")
        check.return_value = {"api_ready": True}
        result = rollback(directory, IMAGE, ID, database_revision=["abc"], compatible_revision=["abc"])
        activate.assert_called_once_with(directory, IMAGE, ID, approved_image=IMAGE)
        check.assert_called_once_with(directory, IMAGE, ID)
        self.assertTrue(result["api_ready"])

    @patch("agent.rollback.activate")
    def test_uncertain_schema(self, activate):
        for current, uncertain in [(["different"], False), (["abc"], True)]:
            with self.assertRaises(RuntimeError):
                rollback(Path("/opt/finance"), IMAGE, ID, database_revision=current,
                         compatible_revision=["abc"], migration_uncertain=uncertain)
        activate.assert_not_called()
