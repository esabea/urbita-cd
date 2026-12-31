from contextlib import closing
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from agent import activation_policy as policy
from agent.requests import initialize, claim_with_issue, pending, delivered


class ApprovalTests(unittest.TestCase):
    def setup_pair(self, service="urbita-finance", deliver=True, revision="rev"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name)/"state.db"
        initialize(self.db)
        prefix = "ghcr.io/esabea/" + service + "@sha256:"
        prep = dict(service=service, mode="prepare", run_id=1, attempt=1, image=prefix+"b"*64)
        deployment = dict(service=service, previous_image=prefix+"a"*64, candidate_image=prep["image"],
                          previous_image_id="sha256:"+"c"*64, change_required=True)
        staged = dict(previous_image_id=deployment["previous_image_id"], candidate_image_id="sha256:"+"d"*64)
        claim_with_issue(self.db, prep, 1)
        policy.register(self.db, prep, "prepared", deployment, staged, revision)
        code = pending(self.db)[0][3].split()[-1]
        if deliver:
            delivered(self.db, 1, 1)
        request = dict(prep, mode="activate", version=2, run_id=2, prepare_run_id=1, prepare_attempt=1,
                       confirmation=code, expires_at=(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat())
        claim_with_issue(self.db, request, 2)
        return request

    def test_once_per_service(self):
        for service in ("urbita-auth", "urbita-finance"):
            request = self.setup_pair(service)
            self.assertEqual(policy.reserve(self.db, request)["service"], service)
            other = dict(request, run_id=3)
            claim_with_issue(self.db, other, 3)
            with self.assertRaises(RuntimeError):
                policy.reserve(self.db, other)

    def test_binding(self):
        request = self.setup_pair()
        for change in (dict(confirmation="0"*32), dict(prepare_attempt=2), dict(run_id=1),
                       dict(image=request["image"][:-1]+"e"), dict(run_id=99),
                       dict(service="urbita-auth", image=request["image"].replace("finance","auth"))):
            with self.assertRaises((ValueError, RuntimeError)):
                policy.reserve(self.db, dict(request, **change))
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE cd_prepared SET prepared=prepared-1800")
        with self.assertRaises(RuntimeError):
            policy.reserve(self.db, request)

    def test_undelivered_and_divergent(self):
        for options in (dict(deliver=False),dict(revision=None)):
            request = self.setup_pair(**options)
            with self.assertRaises((ValueError, RuntimeError)):
                policy.reserve(self.db, request)

    def test_closed_even_with_env(self):
        with patch.dict(os.environ, CD_AUTH_ACTIVATE_ENABLED="1", CD_FINANCE_ACTIVATE_ENABLED="1"):
            for service in ("urbita-auth","urbita-finance"):
                request = self.setup_pair(service)
                with self.assertRaisesRegex(RuntimeError, "disabled"):
                    policy.dispatch(self.db, self.db.parent, request)

    @patch("agent.finance_host.permitted", return_value=True)
    @patch("agent.finance_host.check_host")
    @patch.object(policy, "VALIDATED_SERVICES", {"urbita-finance"})
    @patch.dict(os.environ, CD_FINANCE_ACTIVATE_ENABLED="1")
    @patch("agent.orchestrator.execute")
    def test_finance_rechecks(self, execute, host, permitted):
        request = self.setup_pair()
        with patch("agent.operation_lock.vps_operation_lock") as lock:
            policy.dispatch(self.db, self.db.parent, request)
            lock.return_value.__enter__.assert_called_once()
            lock.return_value.__exit__.assert_called_once()
        check = execute.call_args.kwargs["before_activate"]
        details = dict(previous_image=request["image"][:-64]+"a"*64, previous_image_id="sha256:"+"c"*64,
                       candidate_image_id="sha256:"+"d"*64, revision=["rev"])
        check(details)
        self.assertEqual(host.call_count, 2)
        with self.assertRaises(RuntimeError):
            check(dict(details, revision=["changed"]))
        request["expires_at"] = (datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
        with self.assertRaisesRegex(ValueError, "Expired"):
            check(details)

    @patch("agent.finance_host.permitted", return_value=True)
    @patch.object(policy, "VALIDATED_SERVICES", {"urbita-finance"})
    @patch.dict(os.environ, CD_FINANCE_ACTIVATE_ENABLED="1")
    @patch("agent.orchestrator.execute")
    def test_busy_vps_consumes_approval_without_execution(self, execute, permitted):
        request = self.setup_pair()
        with patch("agent.operation_lock.vps_operation_lock", side_effect=BlockingIOError):
            with self.assertRaises(BlockingIOError):
                policy.dispatch(self.db, self.db.parent, request)
        execute.assert_not_called()
        with self.assertRaises(RuntimeError):
            policy.reserve(self.db, request)

    def test_signed_manual_request(self):
        import io
        from contextlib import redirect_stdout
        from agent.publish import main
        from agent.poller import authorize
        for service in ("urbita-auth", "urbita-finance"):
            req = self.setup_pair(service)
            env = dict(CD_REQUEST_KEY="x"*32, CD_MODE="activate", CD_SERVICE=service,
                       IMAGE=req["image"], CD_APPROVED_IMAGE=req["image"],
                       GITHUB_RUN_ID="2", GITHUB_RUN_ATTEMPT="1",
                       CD_PREPARE_RUN="1", CD_PREPARE_ATTEMPT="1", CD_CONFIRMATION=req["confirmation"])
            stream = io.StringIO()
            with patch.dict(os.environ, env, clear=True), redirect_stdout(stream):
                main()
                os.environ["CD_APPROVED_IMAGE"] = "wrong"
                with self.assertRaises(ValueError):
                    main()
            issue = dict(body=stream.getvalue(), user={"login":"github-actions[bot]"})
            run = dict(id=2, run_attempt=1, status="completed", conclusion="success",
                       path=".github/workflows/deploy.yml", head_branch="main", event="workflow_dispatch")
            with patch("agent.poller.api", return_value=run):
                signed = authorize(issue, "fixture", b"x"*32)
                self.assertEqual(policy.reserve(self.db, signed)["service"], service)
                run["run_attempt"] = 2
                with self.assertRaises(ValueError):
                    authorize(issue, "fixture", b"x"*32)
                run["run_attempt"] = 1
                issue["body"] = issue["body"].replace(req["confirmation"], "0"*32)
                with self.assertRaises(ValueError):
                    authorize(issue, "fixture", b"x"*32)

    def test_revalidate_consumed_identity(self):
        request = self.setup_pair()
        approval = policy.reserve(self.db, request)
        policy.revalidate(self.db, request, approval)
        with self.assertRaises(RuntimeError):
            policy.revalidate(self.db, request, dict(approval, new_id="different"))
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE cd_prepared SET eligible=0")
        with self.assertRaises(RuntimeError):
            policy.revalidate(self.db, request, approval)
