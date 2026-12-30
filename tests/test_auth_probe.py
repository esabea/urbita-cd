import json
import unittest
from unittest.mock import patch
from subprocess import CompletedProcess
from agent.auth_probe import probe_image, compare_images

IMAGE = "sha256:" + "a"*64
FIXTURE = dict(network="urbita-cd-auth-test-"+"b"*16,
               env_file="/tmp/auth-test.env", secrets_directory="/tmp/auth-secrets")
GOOD = {"schema_readable": True, "identity_fingerprint": "c"*64}

class AuthProbeTests(unittest.TestCase):
    @patch("agent.auth_probe.subprocess.run")
    def test_isolated_execution(self, run):
        run.return_value = CompletedProcess([],0,json.dumps(GOOD),"")
        self.assertEqual(compare_images(IMAGE,IMAGE,**FIXTURE),GOOD)
        self.assertEqual(run.call_count,2)
        args = run.call_args.args[0]
        for flag in ("--read-only","--cap-drop","--rm","--pull"):
            self.assertIn(flag,args)
    @patch("agent.auth_probe.subprocess.run")
    def test_reject_production_network(self, run):
        with self.assertRaises(ValueError):
            probe_image(IMAGE,**dict(FIXTURE,network="shared-services"))
        run.assert_not_called()
    @patch("agent.auth_probe.subprocess.run")
    def test_failure_does_not_expose_stderr(self, run):
        run.return_value = CompletedProcess([],1,"","secret")
        with self.assertRaisesRegex(RuntimeError,"^Auth container compatibility probe failed$"):
            probe_image(IMAGE,**FIXTURE)
    @patch("agent.auth_probe.subprocess.run")
    def test_reject_mutable_image(self, run):
        with self.assertRaises(ValueError):
            probe_image("auth:latest",**FIXTURE)
        run.assert_not_called()
