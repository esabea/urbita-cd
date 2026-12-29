import unittest
from types import SimpleNamespace
from unittest.mock import patch
from agent.image_staging import prepare_images

class ImageStagingTests(unittest.TestCase):
    @patch("agent.image_staging.subprocess.run")
    def test_prepare(self, run):
        old = "ghcr.io/esabea/urbita-finance@sha256:" + "a"*64
        new = "ghcr.io/esabea/urbita-finance@sha256:" + "b"*64
        old_id = "sha256:" + "c"*64
        new_id = "sha256:" + "d"*64
        run.side_effect = [SimpleNamespace(returncode=0, stdout=s)
                           for s in (old_id, "", old_id, "", new_id)]
        result = prepare_images(old, old_id, new)
        self.assertEqual(result["candidate_image_id"], new_id)
        self.assertEqual(run.call_args_list[3].args[0], ["docker", "pull", new])
        self.assertFalse(any("prune" in c.args[0] for c in run.call_args_list))

    @patch("agent.image_staging.subprocess.run")
    def test_mismatch_blocks_pull(self, run):
        old = "ghcr.io/esabea/urbita-finance@sha256:" + "a"*64
        run.return_value = SimpleNamespace(returncode=0, stdout="wrong")
        with self.assertRaises(RuntimeError):
            prepare_images(old, "sha256:" + "c"*64, old)
        self.assertEqual(run.call_count, 1)
