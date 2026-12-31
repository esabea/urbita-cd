import subprocess
import unittest
from unittest.mock import patch
from agent.staging import prepare
from agent.registry import verify_available

OLD = "ghcr.io/esabea/urbita-auth@sha256:" + "a"*64
NEW = "ghcr.io/esabea/urbita-auth@sha256:" + "b"*64
OLD_ID = "sha256:" + "c"*64
NEW_ID = "sha256:" + "d"*64

class AuthStagingTests(unittest.TestCase):
    def test_prepare(self):
        with patch("agent.staging.subprocess.run", side_effect=[subprocess.CompletedProcess([],0,v,"") for v in (OLD_ID,"",OLD_ID,"e"*64,OLD_ID+" created","",NEW_ID)]) as run:
            result = prepare(OLD,NEW,OLD_ID,1,1,service="urbita-auth")
            self.assertEqual(result["rollback_tag"],"urbita-cd-rollback/auth:1-1")
            self.assertEqual(result["candidate_image_id"],NEW_ID)
            self.assertEqual(run.call_args_list[5].args[0],["docker","pull",NEW])
    def test_pin_failure_prevents_pull(self):
        with patch("agent.staging.subprocess.run", side_effect=[subprocess.CompletedProcess([],0,v,"") for v in (OLD_ID,"",OLD_ID,"e"*64,OLD_ID+" running")]) as run:
            with self.assertRaises(RuntimeError):
                prepare(OLD,NEW,OLD_ID,1,1,service="urbita-auth")
            self.assertFalse(any(c.args[0][1] == "pull" for c in run.call_args_list))
    def test_cross_service_rejected(self):
        with patch("agent.staging.subprocess.run") as run:
            with self.assertRaises(ValueError):
                prepare(OLD,NEW.replace("urbita-auth","urbita-finance"),OLD_ID,1,1,service="urbita-auth")
            run.assert_not_called()
    def test_registry(self):
        with patch("agent.registry.subprocess.run",return_value=subprocess.CompletedProcess([],0)) as run:
            verify_available(NEW,service="urbita-auth")
            self.assertEqual(run.call_args.args[0],["docker","manifest","inspect",NEW])
    def test_registry_cross_service(self):
        with patch("agent.registry.subprocess.run") as run:
            with self.assertRaises(ValueError):
                verify_available(NEW)
            run.assert_not_called()
