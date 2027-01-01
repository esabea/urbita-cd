from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

from agent import auth_shared_recovery as recovery
from agent.auth_crypto_probe import evidence
from agent.auth_shared_release import permitted
from agent.publish import main
from agent.requests import parse

OLD, NEW = ["ghcr.io/esabea/urbita-auth@sha256:" + letter*64 for letter in "ab"]
A, B = ["sha256:" + letter*64 for letter in "cd"]
CID = "e"*64


class SharedRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.executescript("""
            CREATE TABLE cd_prepared(run,attempt,service,previous,image,old_id,new_id,used_by);
            CREATE TABLE requests(run_id,attempt,state);
            CREATE TABLE shared_auth_events(run,prep,phase,recorded);
            CREATE TABLE auth_production_staging(run_id,attempt,payload);
            INSERT INTO requests VALUES(1,1,'delivered'),(2,1,'delivered');
            INSERT INTO shared_auth_events VALUES(2,1,'activating',1),(2,1,'active',2);
        """)
        r = dict(status="images_staged", deployment=dict(project="urbita-internal", service="urbita-auth",
                 previous_image=OLD, candidate_image=NEW, previous_image_id=A),
                 staged=dict(previous_image_id=A, candidate_image_id=B),
                 production_baseline=dict(image_id=A), synthetic_crypto=evidence(A, B))
        self.db.execute("INSERT INTO auth_production_staging VALUES (1,1,?)", (json.dumps(r),))
        self.db.execute("INSERT INTO cd_prepared VALUES(1,1,'urbita-auth',?,?,?,?,2)", (OLD, NEW, A, B))
        self.req = dict(version=3, mode="rollback", service="urbita-auth", run_id=3, attempt=1,
                        prepare_run_id=1, prepare_attempt=1, image=NEW, rollback_image=OLD,
                        expires_at=(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat())
        self.reconcile = dict(self.req, version=2, mode="reconcile")
        del self.reconcile["rollback_image"]
        self.enterContext(patch.dict(os.environ, dict(CD_AUTH_PREPARE_ID="1-1", CD_AUTH_ROLLBACK_ACTIVATION="2",
            CD_AUTH_VERIFIED_PREVIOUS=OLD, CD_AUTH_VERIFIED_CANDIDATE=NEW, CD_AUTH_ROLLBACK_CONTAINER=CID,
            CD_AUTH_SHARED_ROLLBACK_ENABLED="1", CD_FINANCE_ACTIVATE_ENABLED="0"), clear=True))
        self.enterContext(patch("os.geteuid", return_value=0))

    def test_signed_target(self):
        with patch.dict(os.environ, CD_REQUEST_KEY="x"*32, IMAGE=NEW, CD_SERVICE="urbita-auth",
                        CD_MODE="rollback", CD_PREPARE_RUN="1", CD_PREPARE_ATTEMPT="1",
                        CD_APPROVED_IMAGE=OLD, GITHUB_RUN_ID="3", GITHUB_RUN_ATTEMPT="1"):
            out = io.StringIO()
            with redirect_stdout(out):
                main()
            req = parse(json.loads(out.getvalue())["body"])
            self.assertEqual((req["version"], req["image"], req["rollback_image"]), (3, NEW, OLD))

    def test_bad_requests(self):
        for changes in (dict(rollback_image=NEW), dict(rollback_image="latest"), dict(attempt=2),
                        dict(version=2), dict(service="urbita-finance"), dict(mode="activate")):
            with self.assertRaises(ValueError):
                parse(json.dumps(dict(self.req, **changes)))

    def test_mutually_exclusive(self):
        self.assertTrue(recovery.allowed("rollback"))
        self.assertFalse(recovery.allowed("reconcile"))
        os.environ.update(CD_AUTH_SHARED_ACTIVATE_ENABLED="1", CD_AUTH_SHARED_PREPARE_ENABLED="1")
        self.assertFalse(recovery.allowed("rollback"))
        self.assertFalse(permitted())

    @patch("agent.auth_shared_release.transition")
    @patch("agent.auth_shared_recovery.verify", return_value=CID)
    def test_read_only(self, verify, change):
        count = self.db.total_changes
        self.assertIn("verified: active", recovery.recover(self.db, self.reconcile))
        verify.side_effect = RuntimeError()
        self.assertIn("Manual review", recovery.recover(self.db, self.reconcile))
        self.assertEqual(count, self.db.total_changes)
        change.assert_not_called()

    @patch("agent.auth_shared_release.transition")
    def test_block_interruption_and_supersession(self, change):
        for phase in ("activating", "rolling_back", "blocked", "unknown", "active"):
            self.db.execute("INSERT INTO shared_auth_events VALUES(9,8,?,3)", (phase,))
            self.assertIn("Manual review", recovery.recover(self.db, self.reconcile))
            with self.assertRaises(RuntimeError):
                recovery.recover(self.db, self.req)
        change.assert_not_called()

    @patch("agent.auth_shared_recovery.verify", return_value=CID)
    def test_target_binding(self, verify):
        for field in ("CD_AUTH_PREPARE_ID","CD_AUTH_ROLLBACK_ACTIVATION","CD_AUTH_VERIFIED_PREVIOUS",
                      "CD_AUTH_VERIFIED_CANDIDATE","CD_AUTH_ROLLBACK_CONTAINER"):
            with patch.dict(os.environ, {field:"wrong"}), self.assertRaises(RuntimeError):
                recovery.recover(self.db, self.req)

    @patch("agent.auth_shared_release.trusted")
    @patch("agent.auth_shared_release.runtime_check")
    @patch("agent.auth_shared.running_contract", return_value={"auth-internal": (CID,)})
    @patch("agent.auth_shared_recovery.verify", return_value=CID)
    @patch("agent.auth_shared_release.transition")
    def test_manual_once(self, change, *mocks):
        def apply(src, target, observe, phase, authorize, manual_rollback):
            self.assertTrue(manual_rollback)
            self.assertEqual((src, target), (NEW, OLD))
            authorize()
            phase("rolling_back")
            phase("rolled_back")
            return "rolled_back"
        change.side_effect = apply
        self.assertEqual(recovery.recover(self.db, self.req), "rolled_back")
        self.assertIn("verified: rolled_back", recovery.recover(self.db, self.reconcile))
        with self.assertRaises(RuntimeError):
            recovery.recover(self.db, self.req)
        change.assert_called_once()

    def test_prepared_without_activation_journal(self):
        self.db.execute("DROP TABLE shared_auth_events")
        self.db.execute("UPDATE cd_prepared SET used_by=NULL")
        self.assertEqual(recovery.load(self.db, self.reconcile)[1], "prepared")
        self.db.execute("INSERT INTO cd_prepared SELECT 8,1,service,previous,image,old_id,new_id,NULL FROM cd_prepared")
        with self.assertRaises(RuntimeError):
            recovery.load(self.db, self.reconcile)

    def test_pending_delivery_blocks_rollback(self):
        self.db.execute("UPDATE requests SET state='pending_delivery' WHERE run_id=2")
        with self.assertRaises(RuntimeError):
            recovery.load(self.db, self.req)

    def test_failed_manual_rollback_never_reactivates(self):
        with patch.object(recovery.shared, "running_contract", return_value={"auth-internal": (CID,)}), \
                patch.object(recovery.shared, "render", side_effect=lambda image=None: {"services":{"auth-internal":{"image":image or NEW}}}), \
                patch.object(recovery.release, "source") as source, patch.object(recovery.release, "persist") as persist:
            source.return_value.read_bytes.return_value = NEW.encode()
            persist.side_effect = PermissionError
            phases = []
            with self.assertRaises(PermissionError):
                recovery.release.transition(NEW, OLD, None, phases.append, lambda: None, manual_rollback=True)
            persist.assert_called_once()
            self.assertEqual(phases, ["rolling_back", "blocked"])
