import os
import subprocess
import unittest

from agent.auth_crypto_probe import compare_crypto


@unittest.skipUnless(os.getenv("CD_REAL_AUTH_TEST") == "1", "Opt-in Auth integration")
class NativeCrypto(unittest.TestCase):
    def test_native_keys(self):
        images = [subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", os.environ[name]],
            timeout=30, text=True).strip() for name in ("PREVIOUS_IMAGE", "CANDIDATE_IMAGE")]
        self.assertEqual(compare_crypto(*images)["directions"], 2)
