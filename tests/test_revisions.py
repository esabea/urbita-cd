import unittest
from unittest.mock import patch
from subprocess import CompletedProcess
from pathlib import Path
from agent.revisions import probe

class RevisionTests(unittest.TestCase):
    @patch("agent.revisions.subprocess.run")
    def test_verified_target(self, run):
        ref = "ghcr.io/esabea/urbita-finance@sha256:" + "a"*64
        image_id = "sha256:" + "b"*64
        def execute(args, **kwargs):
            output = image_id if args[1] == "image" else '["0002_seo_finance"]'
            return CompletedProcess(args, 0, stdout=output)
        run.side_effect = execute
        self.assertEqual(probe(Path("/protected"), dict(previous_image=ref,
            previous_image_id=image_id, candidate_image=ref),
            dict(candidate_image_id=image_id)), (["0002_seo_finance"],)*3)
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("-d")+1], "urbita")
        self.assertIn("finance.alembic_version", args[-1])
        self.assertIn("vps-services-postgres-1", args)
