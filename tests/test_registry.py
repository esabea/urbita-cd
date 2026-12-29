import unittest
from unittest.mock import patch
from agent.registry import verify_available

class RegistryTests(unittest.TestCase):
    @patch("agent.registry.subprocess.run")
    def test_digest_required(self, run):
        with self.assertRaises(ValueError):
            verify_available("ghcr.io/esabea/urbita-finance:latest")
        run.assert_not_called()

    @patch("agent.registry.subprocess.run")
    def test_manifest_available(self, run):
        image = "ghcr.io/esabea/urbita-finance@sha256:" + "a"*64
        run.return_value.returncode = 0
        verify_available(image)
        self.assertEqual(run.call_args.args[0], ["docker", "manifest", "inspect", image])
        run.return_value.returncode = 1
        with self.assertRaises(RuntimeError):
            verify_available(image)
