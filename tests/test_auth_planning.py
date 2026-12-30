import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.auth_planning import plan_auth

OLD = "ghcr.io/esabea/urbita-auth@sha256:" + "a"*64
NEW = "ghcr.io/esabea/urbita-auth@sha256:" + "b"*64
DIRECTORY = Path("/opt/apps/urbita")

class AuthPlanningTests(unittest.TestCase):
    def plan(self, candidate=NEW, project="urbita-internal", **overrides):
        values = ["a"*12, str(DIRECTORY), "running", "healthy", OLD, "sha256:"+"c"*64]
        for index, value in overrides.items():
            values[int(index[1:])] = value
        with patch("agent.auth_planning.subprocess.run", side_effect=[subprocess.CompletedProcess([],0,v,"") for v in values]) as run:
            result = plan_auth(DIRECTORY,candidate,project=project)
            self.assertTrue(all(call.args[0][1] in ("ps","inspect") for call in run.call_args_list))
            return result
    def test_change(self):
        result = self.plan()
        self.assertTrue(result["change_required"])
        self.assertFalse(result["execution_enabled"])
    def test_no_change(self):
        self.assertFalse(self.plan(OLD)["change_required"])
    def test_wrong_service(self):
        with self.assertRaises(ValueError):
            self.plan(NEW.replace("urbita-auth","urbita-finance"))
    def test_wrong_project(self):
        with self.assertRaises(ValueError):
            self.plan(project="unknown")
    def test_wrong_directory(self):
        with self.assertRaises(ValueError):
            self.plan(v1="/unexpected")
    def test_unhealthy(self):
        with self.assertRaises(ValueError):
            self.plan(v3="unhealthy")
    def test_multiple_containers(self):
        with self.assertRaises(ValueError):
            self.plan(v0="a"*12+"\n"+"b"*12)
    def test_mutable_current(self):
        with self.assertRaises(ValueError):
            self.plan(v4="ghcr.io/esabea/urbita-auth:latest")
