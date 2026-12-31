import json
import subprocess
import unittest
from unittest.mock import patch
from agent import auth_shared as shared

OLD, NEW = ["ghcr.io/esabea/urbita-auth@sha256:" + letter*64 for letter in "ab"]
REQUEST = dict(mode="dry-run", service="urbita-auth", image=NEW)


def rendered(image, api="api"):
    model = {"name":shared.PROJECT, "services":{
        "auth-internal":{"image":image}, "api-internal":{"image":api},
        "photo-worker":{"image":"worker"}}}
    return subprocess.CompletedProcess([], 0, json.dumps(model), "")


class SharedTests(unittest.TestCase):
    @patch("agent.auth_shared.plan_auth", return_value={"previous_image": OLD})
    @patch("agent.auth_shared.subprocess.run")
    def test_only_auth_image_changes(self, run, plan):
        run.side_effect = [rendered(OLD), rendered(NEW)]
        self.assertIn("No deployment", shared.dry_run(REQUEST))
        self.assertEqual(plan.call_count, 2)
        for call in run.call_args_list:
            self.assertEqual(call.args[0][-3:], ["config","--format","json"])
        self.assertEqual(json.loads(run.call_args.kwargs["input"]),
                         {"services":{"auth-internal":{"image":NEW}}})

    @patch("agent.auth_shared.plan_auth", return_value={"previous_image": OLD})
    @patch("agent.auth_shared.subprocess.run")
    def test_drift(self, run, plan):
        for pair in ([rendered(OLD), rendered(NEW, "changed")], [rendered(NEW)],
                     [rendered(OLD), rendered(OLD)]):
            run.side_effect = pair
            with self.assertRaises(RuntimeError):
                shared.dry_run(REQUEST)

    @patch("agent.auth_shared.subprocess.run")
    def test_no_mutations(self, run):
        for mode in ("prepare","activate","rollback","reconcile"):
            with self.assertRaises(ValueError):
                shared.dry_run(dict(REQUEST, mode=mode))
        run.assert_not_called()
