from datetime import datetime, timezone, timedelta
import json
import time
import sqlite3
import unittest
from unittest.mock import patch

from agent.auth_crypto_probe import evidence
from agent.auth_release import _activation_checks, _execute
from agent.requests import parse


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE auth_production_staging(run_id,attempt,payload)")
        a, b = ("sha256:" + i*64 for i in "ab")
        prefix = "ghcr.io/esabea/urbita-auth@"
        self.data = dict(status="images_staged", activation_enabled=False,
                         compatibility_validated=False, synthetic_crypto=evidence(a,b),
                         staged=dict(previous_image_id=a, candidate_image_id=b),
                         prepared_at=int(time.time()),
                         isolated_compatibility=dict(schema_readable=True, identity_fingerprint="e"*64),
                         deployment=dict(previous_image=prefix+a, candidate_image=prefix+b,
                                         service="urbita-auth", project="urbita-auth-production",
                                         previous_image_id=a, change_required=True,
                                         migration_policy="shared-api-schema-no-auth-migrations"),
                         production_baseline=dict(container_id="old", image_id=a, compatibility=dict(
                             schema_readable=True, identity_fingerprint="f"*64)))
        self.db.execute("INSERT INTO auth_production_staging VALUES (1,1,?)", (json.dumps(self.data),))
        self.request = dict(confirmation="f"*32, version=2, service="urbita-auth", mode="activate", image=prefix+b,
                            run_id=2, attempt=1, prepare_run_id=1, prepare_attempt=1,
                            expires_at=(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat())

    def test_protocol(self):
        for mode in ("activate", "rollback", "reconcile"):
            request = dict(self.request, mode=mode)
            if mode != "activate":
                request.pop("confirmation")
            self.assertEqual(parse(json.dumps(request))["mode"], mode)
        for changes in (dict(version=1), dict(prepare_attempt=True), dict(prepare_run_id=0),
                        dict(service="urbita-finance"), dict(mode="prepare")):
            with self.assertRaises(ValueError):
                parse(json.dumps(dict(self.request, **changes)))

    @patch("agent.auth_release._verify_images")
    @patch("agent.auth_release._observe", return_value={"container_id":"old"})
    def test_prepared_reconcile(self, observe, verify):
        observe.return_value = self.data["production_baseline"]
        request = dict(self.request, mode="reconcile")
        self.assertIn("confirmed", _execute(self.db, request))
        self.db.execute("UPDATE auth_production_staging SET payload=?", (json.dumps(
            dict(status="started", candidate_image=request["image"])),))
        self.assertIn("No replay", _execute(self.db, request))
        verify.assert_called_once()

    def test_disabled(self):
        with self.assertRaisesRegex(RuntimeError, "disabled"):
            _execute(self.db, self.request)

    @patch("agent.auth_release.PRODUCTION_VALIDATED", True)
    @patch("agent.auth_release._verify_images")
    @patch("agent.auth_release._observe")
    @patch("agent.auth_release._replace")
    @patch("agent.auth_release.time.sleep")
    def test_release(self, sleep, replace, observe, verify):
        observe.side_effect = [dict(container_id=i) for i in ("old","new","new","new","new","back","back")]
        self.assertIn("active", _execute(self.db, self.request, approval={"run":1}))
        self.assertIn("active", _execute(self.db, dict(self.request, mode="reconcile", run_id=3)))
        old = self.data["deployment"]["previous_image"]
        rollback = dict(self.request, mode="rollback", run_id=4, image=old)
        rollback.pop("confirmation")
        self.assertIn("rolled_back", _execute(self.db, rollback))
        with self.assertRaises(RuntimeError):
            _execute(self.db, dict(rollback, run_id=5))
        self.assertEqual([c.args[0] for c in replace.call_args_list], [self.request["image"],old])

    @patch("agent.auth_release.PRODUCTION_VALIDATED", True)
    @patch("agent.auth_release._verify_images")
    @patch("agent.auth_release._observe", return_value={"container_id":"old"})
    @patch("agent.auth_release._replace", side_effect=KeyboardInterrupt)
    def test_crash_never_replayed(self, replace, observe, verify):
        with self.assertRaises(KeyboardInterrupt):
            _execute(self.db, self.request, approval={"run":1})
        with self.assertRaises(RuntimeError):
            _execute(self.db, dict(self.request, run_id=3))
        self.assertIn("blocked", _execute(self.db, dict(self.request, run_id=4, mode="reconcile")))
        replace.assert_called_once()

    def test_poller_reconcile_once(self):
        import os
        import tempfile
        from pathlib import Path
        from agent.poller import poll
        from agent.requests import initialize, pending
        request = dict(self.request, mode="reconcile")
        issue = dict(number=7, title="CD reconcile 2-1")
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "state.db"
            initialize(path)
            with patch.dict(os.environ, CD_AUTH_RECONCILE_ENABLED="1"), \
                    patch("agent.poller.api", return_value=[issue]), \
                    patch("agent.poller.authorize", return_value=request), \
                    patch("agent.auth_release.execute", return_value="confirmed") as execute:
                for _ in range(2):
                    poll("fixture", b"fixture", Path(root), path)
                execute.assert_called_once_with(request, path)
                self.assertEqual(pending(path), [(2, 1, 7, "confirmed")])

    def test_expiry_and_isolated_evidence(self):
        now = self.data["prepared_at"]
        _activation_checks(self.data, now+1799)
        for changes in (dict(prepared_at=now-1800), dict(prepared_at=now+1),
                        dict(prepared_at=True), dict(isolated_compatibility=None),
                        dict(deployment=dict(self.data["deployment"], migration_policy="other"))):
            with self.assertRaises((ValueError, RuntimeError)):
                _activation_checks(dict(self.data, **changes), now)

    def test_unknown_journal_phase_blocks(self):
        self.test_disabled()
        self.db.execute("INSERT INTO auth_release_events VALUES (1,1,2,1,'unknown',NULL,0)")
        with self.assertRaisesRegex(RuntimeError, "Unknown Auth journal"):
            _execute(self.db, dict(self.request, mode="reconcile", run_id=3))
