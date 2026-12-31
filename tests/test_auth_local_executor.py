import json
import unittest
from unittest.mock import patch, Mock
from agent.auth_local_executor import DIRECTORY, inspect_compose, dry_run

IMAGE = "ghcr.io/esabea/urbita-auth@sha256:" + "a"*64


class AuthLocalExecutorTests(unittest.TestCase):
    @patch("agent.auth_local_executor.subprocess.run")
    def test_compose(self, run):
        run.return_value = Mock(returncode=0, stdout=json.dumps(
            {"services": {"auth": {"image": IMAGE}}}))
        self.assertEqual(inspect_compose(DIRECTORY, IMAGE)["image"], IMAGE)
        self.assertEqual(run.call_args.kwargs["env"]["IMAGE"], IMAGE)
        self.assertIn("config", run.call_args.args[0])

    @patch("agent.auth_local_executor.subprocess.run")
    def test_extra_service_rejected(self, run):
        run.return_value = Mock(returncode=0, stdout=json.dumps(
            {"services": {"auth": {"image": IMAGE}, "finance": {}}}))
        with self.assertRaises(RuntimeError):
            inspect_compose(DIRECTORY, IMAGE)

    @patch("agent.auth_local_executor.inspect_compose")
    @patch("agent.auth_local_executor.plan_auth")
    def test_changed_deployment_rejected(self, plan, inspect):
        plan.side_effect = [{"previous_image": IMAGE}, {"previous_image": "changed"}]
        with self.assertRaises(RuntimeError):
            dry_run({"service": "urbita-auth", "mode": "dry-run", "image": IMAGE})

    def test_prepare_rejected(self):
        with self.assertRaises(ValueError):
            dry_run({"service": "urbita-auth", "mode": "prepare", "image": IMAGE})


    @patch("agent.auth_local_executor.inspect_compose")
    @patch("agent.auth_local_executor.plan_auth")
    @patch("agent.registry.verify_available")
    @patch("agent.staging.prepare")
    @patch("agent.auth_production_probe.baseline")
    @patch("agent.auth_production_probe.candidate_schema_contract")
    @patch("agent.auth_crypto_probe.compare_crypto")
    def test_stage_not_activation(self, crypto, schema, baseline, stage, verify, plan, inspect):
        import tempfile
        from pathlib import Path
        from agent.auth_local_executor import _prepare_images as prepare_images
        plan.return_value = {"previous_image": IMAGE, "previous_image_id": "sha256:"+"b"*64}
        stage.return_value = {"previous_image_id": "sha256:"+"b"*64, "candidate_image_id": "sha256:"+"c"*64}
        from agent.auth_crypto_probe import evidence
        crypto.return_value = evidence(*stage.return_value.values())
        schema.return_value = {"query_count":6,"schema_fingerprint":"f"*64}
        baseline.return_value = {"image_id":"sha256:"+"b"*64, "container_id":"a"*64, "compatibility":{"schema_readable":True,"identity_fingerprint":"d"*64}}
        request = {"service":"urbita-auth", "mode":"prepare", "image":IMAGE, "run_id":1, "attempt":1}
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory)/"state.db"
            result = prepare_images(request, db)
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(db)) as conn:
                saved = json.loads(conn.execute("SELECT payload FROM auth_production_staging").fetchone()[0])
            self.assertEqual(saved["synthetic_crypto"], crypto.return_value)
            self.assertEqual(result["status"], "images_staged")
            self.assertEqual(result["production_baseline"], baseline.return_value)
            self.assertEqual(result["schema_contract"], schema.return_value)
            self.assertFalse(result["activation_enabled"])
            self.assertFalse(result["compatibility_validated"])
            with self.assertRaises(RuntimeError):
                prepare_images(request, db)
        stage.assert_called_once()
        self.assertEqual(baseline.call_count, 2)
        with tempfile.TemporaryDirectory() as directory:
            baseline.side_effect = [baseline.return_value, dict(baseline.return_value, container_id="e"*64)]
            with self.assertRaisesRegex(RuntimeError, "baseline changed"):
                prepare_images(request, Path(directory)/"state.db")
        with tempfile.TemporaryDirectory() as directory:
            baseline.side_effect = None
            schema.side_effect = [schema.return_value, dict(schema.return_value, schema_fingerprint="e"*64)]
            with self.assertRaisesRegex(RuntimeError, "schema contract changed"):
                prepare_images(request, Path(directory)/"state.db")


        schema.side_effect = None
        for invalid in ({}, dict(crypto.return_value, directions=True),
                        dict(crypto.return_value, token="unexpected")):
            crypto.return_value = invalid
            with tempfile.TemporaryDirectory() as directory:
                with self.assertRaisesRegex(RuntimeError, "crypto evidence"):
                    prepare_images(request, Path(directory)/"state.db")

    def test_fixture_evidence_does_not_authorize_production(self):
        import tempfile
        import sqlite3
        from contextlib import closing
        from pathlib import Path
        from agent.auth_local_executor import attach_fixture_evidence
        from agent.auth_prepare_state import persist_preparation
        deployment = {"previous_image": IMAGE, "candidate_image": IMAGE}
        staged = {"previous_image_id": "sha256:"+"b"*64, "candidate_image_id": "sha256:"+"c"*64}
        record = {"status":"images_staged", "deployment":deployment, "staged":staged}
        fixture = {"service":"urbita-auth", "status":"fixture_validated", "activation_enabled":False,
                   "run_id":2, "attempt":1, "deployment":deployment, "staged":staged,
                   "compatibility":{"schema_readable":True, "identity_fingerprint":"d"*64}}
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory)/"state.db"
            fdb = Path(directory)/"fixture.db"
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("CREATE TABLE auth_production_staging (run_id INTEGER, attempt INTEGER, payload TEXT)")
                conn.execute("INSERT INTO auth_production_staging VALUES (1,1,?)", (json.dumps(record),))
            persist_preparation(fdb, fixture)
            result = attach_fixture_evidence(db, 1, 1, fdb, 2, 1)
            self.assertFalse(result["activation_enabled"])
            self.assertFalse(result["compatibility_validated"])
            self.assertTrue(result["fixture_evidence"]["compatibility"]["schema_readable"])
            fixture["run_id"] = 3
            fixture["staged"] = dict(staged, candidate_image_id="sha256:"+"e"*64)
            persist_preparation(fdb, fixture)
            with self.assertRaises(ValueError):
                attach_fixture_evidence(db, 1, 1, fdb, 3, 1)

    @patch("agent.auth_local_executor._prepare_images")
    @patch("agent.operation_lock.existing_auth_lock")
    def test_legacy_lock_order(self, lock, prepare):
        from unittest.mock import call
        from agent.auth_local_executor import prepare_images
        prepare_images({}, "state.db")
        self.assertEqual(lock.call_args_list, [call(DIRECTORY / ".deploy.lock"),
                                               call(DIRECTORY.parent / ".image-cleanup.lock")])
        prepare.assert_called_once_with({}, "state.db")

    @patch("agent.auth_local_executor._prepare_images")
    @patch("agent.operation_lock.existing_auth_lock")
    def test_legacy_lock_failure_blocks_prepare(self, lock, prepare):
        from agent.auth_local_executor import prepare_images
        lock.side_effect = PermissionError("lock unavailable")
        with self.assertRaises(PermissionError):
            prepare_images({}, "state.db")
        prepare.assert_not_called()


    @patch("agent.auth_probe.compare_images")
    @patch("agent.auth_probe.isolated_network_id")
    def test_validate_staged_fixture(self, network_id, compare):
        import tempfile
        import sqlite3
        from contextlib import closing
        from pathlib import Path
        from agent.auth_local_executor import validate_staged_fixture
        network_id.return_value = "a"*64
        compare.return_value = {"schema_readable":True, "identity_fingerprint":"b"*64}
        staged = {"previous_image_id":"sha256:"+"c"*64, "candidate_image_id":"sha256:"+"d"*64}
        record = {"status":"images_staged", "activation_enabled":False, "staged":staged}
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory)/"state.db"
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("CREATE TABLE auth_production_staging (run_id INTEGER, attempt INTEGER, payload TEXT)")
                conn.execute("INSERT INTO auth_production_staging VALUES (1,1,?)", (json.dumps(record),))
            fixture = dict(network="urbita-cd-auth-test-"+"e"*16, env_file="/fixture/env", secrets_directory="/fixture/secrets")
            result = validate_staged_fixture(db, 1, 1, **fixture)
            self.assertEqual(result["isolated_compatibility"], compare.return_value)
            self.assertFalse(result["compatibility_validated"])
            self.assertFalse(result["activation_enabled"])
            compare.assert_called_once_with(staged["previous_image_id"], staged["candidate_image_id"], **fixture)
            network_id.side_effect = ["a"*64, "f"*64]
            with self.assertRaisesRegex(RuntimeError, "network changed"):
                validate_staged_fixture(db, 1, 1, **fixture)
