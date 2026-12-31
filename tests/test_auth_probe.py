import json
import unittest
from unittest.mock import patch
from subprocess import CompletedProcess
from agent.auth_probe import probe_image, compare_images

IMAGE = "sha256:" + "a"*64
FIXTURE = dict(network="urbita-cd-auth-test-"+"b"*16,
               env_file="/tmp/auth-test.env", secrets_directory="/tmp/auth-secrets")
NETWORK = {"Name": FIXTURE["network"], "Id": "d"*64, "Internal": True,
           "Driver": "bridge", "Scope": "local"}
INSPECT = CompletedProcess([], 0, json.dumps([NETWORK]), "")
GOOD = {"schema_readable": True, "identity_fingerprint": "c"*64}

class AuthProbeTests(unittest.TestCase):
    @patch("agent.auth_probe.subprocess.run")
    def test_isolated_execution(self, run):
        run.side_effect = [INSPECT, CompletedProcess([],0,json.dumps(GOOD),"")] * 2
        self.assertEqual(compare_images(IMAGE,IMAGE,**FIXTURE),GOOD)
        self.assertEqual(run.call_count,4)
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("--network") + 1], NETWORK["Id"])
        for flag in ("--read-only","--cap-drop","--rm","--pull"):
            self.assertIn(flag,args)
    @patch("agent.auth_probe.subprocess.run")
    def test_reject_production_network(self, run):
        with self.assertRaises(ValueError):
            probe_image(IMAGE,**dict(FIXTURE,network="shared-services"))
        run.assert_not_called()
    @patch("agent.auth_probe.subprocess.run")
    def test_failure_does_not_expose_stderr(self, run):
        run.side_effect = [INSPECT, CompletedProcess([],1,"","secret")]
        with self.assertRaisesRegex(RuntimeError,"^Auth container compatibility probe failed$"):
            probe_image(IMAGE,**FIXTURE)
    @patch("agent.auth_probe.subprocess.run")
    def test_reject_mutable_image(self, run):
        with self.assertRaises(ValueError):
            probe_image("auth:latest",**FIXTURE)
        run.assert_not_called()

    @patch("agent.auth_probe.subprocess.run")
    def test_reject_nonisolated_network(self, run):
        for changes in ({"Internal": False}, {"Driver": "overlay"},
                        {"Scope": "swarm"}, {"Id": "invalid"}, {"Name": "other"}):
            with self.subTest(changes=changes):
                run.reset_mock()
                run.return_value = CompletedProcess([], 0, json.dumps([dict(NETWORK, **changes)]), "")
                with self.assertRaisesRegex(RuntimeError, "not an isolated local bridge"):
                    probe_image(IMAGE, **FIXTURE)
                self.assertEqual(run.call_count, 1)

    @patch("agent.auth_probe.subprocess.run")
    def test_reject_failed_inspection(self, run):
        run.return_value = CompletedProcess([], 1, "", "secret")
        with self.assertRaisesRegex(RuntimeError, "not an isolated local bridge"):
            probe_image(IMAGE, **FIXTURE)
        self.assertEqual(run.call_count, 1)
