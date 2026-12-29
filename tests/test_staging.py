import unittest
from unittest.mock import patch
from agent.staging import prepare

class StagingTests(unittest.TestCase):
    @patch("agent.staging.subprocess.run")
    def test_preserve_before_pull(self, run):
        from types import SimpleNamespace
        old = "ghcr.io/esabea/urbita-finance@sha256:" + "a"*64
        new = "ghcr.io/esabea/urbita-finance@sha256:" + "b"*64
        old_id = "sha256:" + "c"*64
        new_id = "sha256:" + "d"*64
        run.side_effect = [SimpleNamespace(returncode=0, stdout=x) for x in
                           (old_id, "", old_id, "", new_id)]
        result = prepare(old, new, old_id, 123, 1)
        self.assertEqual(result["candidate_image_id"], new_id)
        self.assertEqual(run.call_args_list[1].args[0][:3], ["docker","image","tag"])
        self.assertEqual(run.call_args_list[3].args[0], ["docker","pull",new])
    @patch("agent.staging.subprocess.run")
    def test_reject_mutable(self, run):
        with self.assertRaises(ValueError):
            prepare("latest", "latest", "sha256:"+"a"*64, 1, 1)
        run.assert_not_called()
