import json
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from agent.auth_production_probe import baseline

DIR = Path("/opt/urbita-auth/production")
PROJECT = "urbita-auth-production"
CID = "a"*64
IMAGE = "sha256:"+"b"*64
PROBE = {"schema_readable": True, "identity_fingerprint": "c"*64}


class ProductionProbeTests(unittest.TestCase):
    @patch("agent.auth_production_probe.plan_auth")
    @patch("agent.auth_production_probe.subprocess.run")
    def test_baseline(self, run, plan):
        plan.return_value = {"previous_image_id": IMAGE}
        run.side_effect = [Mock(returncode=0, stdout=v) for v in
                           (CID, IMAGE, str(DIR), json.dumps(PROBE), CID)]
        result = baseline(DIR, PROJECT, "candidate")
        self.assertEqual(result["compatibility"], PROBE)
        args = run.call_args_list[3].args[0]
        self.assertIn("PGOPTIONS=-c default_transaction_read_only=on", args)
        self.assertEqual(args[1], "exec")

    @patch("agent.auth_production_probe.plan_auth")
    @patch("agent.auth_production_probe.subprocess.run")
    def test_changed_container(self, run, plan):
        plan.return_value = {"previous_image_id": IMAGE}
        run.side_effect = [Mock(returncode=0, stdout=v) for v in
                           (CID, IMAGE, str(DIR), json.dumps(PROBE), "d"*64)]
        with self.assertRaises(RuntimeError):
            baseline(DIR, PROJECT, "candidate")

    @patch("agent.auth_production_probe.subprocess.run")
    def test_wrong_target(self, run):
        with self.assertRaises(ValueError):
            baseline(Path("/tmp"), PROJECT, "candidate")
        run.assert_not_called()
