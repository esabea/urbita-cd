import json
import unittest
from pathlib import Path
from unittest.mock import patch
from subprocess import CompletedProcess
from agent.health import check

IMAGE = "ghcr.io/esabea/urbita-finance@sha256:" + "a"*64
ID = "sha256:" + "b"*64

class HealthTests(unittest.TestCase):
    @patch("agent.health.subprocess.run")
    def test_checks(self, run):
        def execute(args, **kwargs):
            value = ""
            if "ps" in args:
                value = ("c" if args[-1]=="finance" else "d")*64
            elif "inspect" in args:
                value = json.dumps({"Image":ID,"RestartCount":0,"State":{"Status":"running","StartedAt":"start","Health":{"Status":"healthy"}}})
            return CompletedProcess(args, 0, stdout=value)
        run.side_effect = execute
        result = check(Path("/opt/finance"), IMAGE, ID, observation_seconds=0)
        self.assertTrue(result["database_ready"])
        self.assertFalse(result["import_cycle_verified"])
        self.assertEqual(sum("exec" in c.args[0] for c in run.call_args_list), 4)

    @patch("agent.health.subprocess.run")
    def test_failure(self, run):
        run.return_value = CompletedProcess([], 1, stdout="")
        with self.assertRaises(RuntimeError):
            check(Path("/opt/finance"), IMAGE, ID, observation_seconds=0)
