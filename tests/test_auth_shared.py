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


    def test_explicit_gate_only(self):
        from agent.restricted_executor import shared_allowed
        with patch.dict("os.environ", {"CD_AUTH_PREPARE_ENABLED":"1"}, clear=True):
            self.assertFalse(shared_allowed("prepare"))
        with patch.dict("os.environ", {"CD_AUTH_SHARED_PREPARE_ENABLED":"1"}, clear=True):
            self.assertTrue(shared_allowed("prepare"))
            for mode in ("activate", "rollback", "reconcile", "dry-run"):
                self.assertFalse(shared_allowed(mode))

    @patch("agent.auth_local_executor._prepare_images")
    @patch("agent.operation_lock.vps_operation_lock")
    def test_locks_required(self, lock, prepare):
        lock.side_effect = PermissionError()
        with self.assertRaises(PermissionError):
            shared.prepare_shared({}, "db")
        prepare.assert_not_called()

    @patch("agent.operation_lock.vps_operation_lock")
    @patch("agent.auth_shared.running_contract", return_value={})
    @patch("agent.auth_shared.render")
    @patch("agent.auth_shared.validate_overlay")
    @patch("agent.registry.verify_available")
    @patch("agent.staging.prepare")
    @patch("agent.auth_production_probe.baseline")
    @patch("agent.auth_production_probe.candidate_schema_contract")
    @patch("agent.auth_crypto_probe.compare_crypto")
    def test_shared_preparation(self, crypto, schema, baseline, stage, verify, overlay, render, inventory, lock):
        from agent.auth_crypto_probe import evidence
        from pathlib import Path
        import tempfile
        import sqlite3
        from contextlib import closing
        old, new = ["sha256:" + letter*64 for letter in "ab"]
        overlay.return_value = dict(previous_image=OLD, previous_image_id=old, project=shared.PROJECT)
        stage.return_value = dict(previous_image_id=old, candidate_image_id=new)
        baseline.return_value = dict(image_id=old)
        schema.return_value = dict(query_count=2, schema_fingerprint="e"*64)
        crypto.return_value = evidence(old, new)
        req = dict(REQUEST, mode="prepare", run_id=31, attempt=1)
        render.return_value = {"synthetic_marker":"never_persist"}
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/"state.db"
            result = shared.prepare_shared(req, db)
            lock.assert_called_once_with()
            baseline.assert_called_with(shared.DIRECTORY, shared.PROJECT, NEW)
            self.assertIs(result["activation_enabled"], False)
            self.assertIs(result["compatibility_validated"], False)
            with closing(sqlite3.connect(db)) as conn:
                payload = conn.execute("SELECT payload FROM auth_production_staging").fetchone()[0]
                self.assertNotIn("never_persist", payload)
                self.assertEqual(json.loads(payload), result)
            render.side_effect = [{}, {}, {"changed":True}]
            with self.assertRaisesRegex(RuntimeError, "Compose changed"):
                shared.prepare_shared(dict(req, run_id=32), db)

    def test_vps_lock_rejects_busy_missing_and_untrusted(self):
        import os
        import tempfile
        from pathlib import Path
        from agent.operation_lock import vps_operation_lock
        if os.geteuid() != 0:
            self.skipTest("requires isolated root fixture")
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            target = directory / "operation.lock"
            with patch("pathlib.Path", return_value=directory):
                with self.assertRaises(FileNotFoundError), vps_operation_lock():
                    self.fail()
                target.touch()
                target.chmod(0o644)
                with vps_operation_lock():
                    with self.assertRaises(BlockingIOError), vps_operation_lock():
                        self.fail()
                target.chmod(0o666)
                with self.assertRaises(RuntimeError), vps_operation_lock():
                    self.fail()
                target.chmod(0o644)
                directory.chmod(0o755)
                with self.assertRaises(RuntimeError), vps_operation_lock():
                    self.fail()

    @patch("agent.poller.claim_with_issue", return_value=True)
    @patch("agent.poller.finish")
    @patch("agent.auth_shared.prepare_shared")
    @patch("agent.activation_policy.register")
    def test_no_activation_approval(self, register, prepare, finish, claim):
        from agent.poller import process_issue
        req = dict(REQUEST, mode="prepare", run_id=31, attempt=1)
        with patch.dict("os.environ", {"CD_AUTH_SHARED_PREPARE_ENABLED":"1"}, clear=True):
            process_issue({"number":42}, req, None, "db", shared_auth=True)
        prepare.assert_called_once_with(req, "db")
        register.assert_not_called()
        self.assertIn("No deployment", finish.call_args.args[-1])

    @patch("agent.auth_shared.subprocess.run")
    def test_running_contract(self, run):
        ids = [letter*64 for letter in "abc"]
        names = sorted(shared.SERVICES)
        base = str(shared.DIRECTORY / "preview.compose.yaml")
        rows = [f"{cid} running start 0 {name} {cid} {base}" for cid, name in zip(ids, names)]
        rows[0] += "," + str(shared.DIRECTORY / "api-update.compose.json")
        hashes = [f"{name} {cid}" for cid, name in zip(ids, names)]
        def inputs(records, values):
            run.side_effect = [subprocess.CompletedProcess([], 0, text, "") for text in
                               ["\n".join(ids), "\n".join(records), *values]]
        inputs(rows, hashes)
        self.assertEqual(set(shared.running_contract()), shared.SERVICES)
        for records, values in ((rows, ["wrong"]), (rows[:-1], hashes),
                                (rows[:2]+[rows[1]], hashes),
                                ([rows[0]+".other"]+rows[1:], hashes),
                                ([rows[0].replace("running","exited")]+rows[1:], hashes)):
            inputs(records, values)
            with self.assertRaises(RuntimeError):
                shared.running_contract()
