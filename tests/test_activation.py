import unittest
import tempfile
import json
from pathlib import Path
from unittest.mock import patch
from agent.activation import activate

IMAGE = "ghcr.io/esabea/urbita-finance@sha256:" + "a"*64
ID = "sha256:" + "b"*64

class ActivationTests(unittest.TestCase):
    @patch("agent.activation.subprocess.run")
    def test_reject_mismatch(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = "wrong"
        with self.assertRaises(RuntimeError):
            activate(Path("/opt/finance"), IMAGE, ID, approved_image=IMAGE)
        self.assertEqual(run.call_count, 1)

    @patch("agent.activation.subprocess.run")
    def test_order(self, run):
        def execute(args, **kwargs):
            from subprocess import CompletedProcess
            value = ""
            if "{{.Id}}" in args or "{{.Image}}" in args:
                value = ID
            elif "{{.State.Status}}" in args:
                value = "running"
            elif "config" in args:
                value = json.dumps({"services": {s: {"image": IMAGE} for s in ("finance", "importer")}})
            elif "ps" in args:
                value = "c"*64
            return CompletedProcess(args, 0, stdout=value)
        run.side_effect = execute
        with tempfile.TemporaryDirectory() as root:
            activate(Path(root), IMAGE, ID, approved_image=IMAGE)
            override = json.loads((Path(root) / "cd-image.compose.yaml").read_text())
            self.assertEqual(override["services"]["finance"]["image"], IMAGE)
            self.assertEqual(override["services"]["importer"]["image"], IMAGE)
        commands = [c.args[0] for c in run.call_args_list]
        self.assertEqual(commands[2][-2:], ["stop", "importer"])
        self.assertEqual(commands[3][-1], "finance")
        self.assertEqual(commands[4][-1], "importer")
        self.assertIn("never", commands[3])
