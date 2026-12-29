import json
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.deployment import plan

class DeploymentTests(unittest.TestCase):
    @patch("agent.deployment.subprocess.run")
    @patch("agent.deployment.inspect")
    def test_plan(self, inspect, run):
        old = "ghcr.io/esabea/urbita-finance@sha256:" + "a"*64
        new = "ghcr.io/esabea/urbita-finance@sha256:" + "b"*64
        def response(args, **kwargs):
            from types import SimpleNamespace
            output = json.dumps({"Config":{"Image":old},"Image":"sha256:"+"c"*64}) if args[1]=="inspect" else "d"*64
            return SimpleNamespace(returncode=0, stdout=output)
        run.side_effect = response
        result = plan(Path("/opt/apps/finance"), new)
        self.assertEqual(result["previous_image"], old)
        self.assertTrue(result["change_required"])
        self.assertFalse(result["execution_enabled"])
        self.assertEqual(plan(Path("/opt/apps/finance"), old)["change_required"], False)
        self.assertTrue(all("up" not in call.args[0] and "pull" not in call.args[0] for call in run.call_args_list))
