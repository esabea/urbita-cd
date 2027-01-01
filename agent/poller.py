"""Pull-only dry-run worker; fixed repository and local configuration."""
import json
import os
import time
import logging
import fcntl
from pathlib import Path
from urllib.request import Request, urlopen
from agent.auth import verify
from agent import metrics
from agent.requests import parse, initialize, claim_with_issue, finish, recover, pending, delivered, known_issue
from agent.deployment import plan
from agent.registry import verify_available
from agent.prepare import prepare

BASE = "https://api.github.com/repos/esabea/urbita-cd"
LOG = logging.getLogger("urbita-cd")

def api(path, token, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = Request(BASE + path, data=data, headers={
        "Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
        "Content-Type": "application/json", "X-GitHub-Api-Version": "2022-11-28"})
    with urlopen(req, timeout=20) as response:
        return json.load(response)

def authorize(issue, token, key):
    envelope = json.loads(issue["body"])
    if set(envelope) != {"body", "signature"}:
        raise ValueError("Invalid envelope")
    verify(envelope["body"].encode(), envelope["signature"], key)
    request = parse(envelope["body"])
    run = api("/actions/runs/{}/attempts/{}".format(request["run_id"], request["attempt"]), token)
    if (run["path"] != ".github/workflows/deploy.yml" or run["head_branch"] != "main"
            or run["event"] != "workflow_dispatch" or run["conclusion"] != "success"):
        raise ValueError("Workflow not authorized or not complete")
    if request["mode"] in ("activate", "rollback", "reconcile") and (
            run.get("id") != request["run_id"] or run.get("run_attempt") != request["attempt"]
            or run.get("status") != "completed" or request["attempt"] != 1):
        raise ValueError("Fresh completed manual operation required")
    if issue["user"]["login"] != "github-actions[bot]":
        raise ValueError("Unexpected issue author")
    return request

def poll(token, key, directory, db):
    for page in range(1, 21):
        issues = api(f"/issues?state=open&per_page=100&page={page}", token)
        for issue in issues:
            if "pull_request" in issue or not issue["title"].startswith(("CD dry-run ", "CD prepare ", "CD activate ", "CD rollback ", "CD reconcile ")):
                continue
            if known_issue(db, int(issue["number"])):
                continue
            try:
                request = authorize(issue, token, key)
            except Exception:
                LOG.warning("Request %s not authorized or not ready", issue["number"])
                continue
            process_issue(issue, request, directory, db)
        if len(issues) < 100:
            break

def process_issue(issue, request, directory, db, *, shared_auth=False):
    if not claim_with_issue(db, request, int(issue['number'])):
        return
    try:
        if (shared_auth and request["service"] == "urbita-auth"
                and request["mode"] in ("rollback", "reconcile")):
            from agent.auth_shared_recovery import execute as recover_shared
            finish(db, request, recover_shared(db, request))
            return
        if request["mode"] == "activate":
            if shared_auth and request["service"] == "urbita-auth":
                from agent.auth_shared_release import execute as release_shared
                finish(db, request, release_shared(db, request))
                return
            from agent.activation_policy import dispatch
            finish(db, request, dispatch(db, directory, request))
            return
        if request["service"] == "urbita-auth":
            if shared_auth:
                from agent.auth_shared import dry_run as shared_dry_run, prepare_shared
                if request["mode"] == "prepare" and os.getenv("CD_AUTH_SHARED_PREPARE_ENABLED") == "1":
                    staged = prepare_shared(request, db)
                    if os.getenv("CD_AUTH_SHARED_APPROVAL") == "1":
                        from agent.activation_policy import register
                        register(db, request, "Auth staged. Host authorization required.",
                                 staged["deployment"], staged["staged"])
                        return
                    finish(db, request, "Shared Auth images staged. Synthetic checks passed. "
                           "Production compatibility pending. No deployment performed.")
                    return
                if request["mode"] != "dry-run" or os.getenv("CD_AUTH_DRY_RUN_ENABLED") != "1":
                    raise ValueError("Shared Auth mutation disabled")
                finish(db, request, shared_dry_run(request))
                return
            from agent.auth_local_executor import dry_run, prepare_images
            if request["mode"] == "dry-run" and os.environ.get("CD_AUTH_DRY_RUN_ENABLED") == "1":
                finish(db, request, dry_run(request))
            elif request["mode"] == "prepare" and os.environ.get("CD_AUTH_PREPARE_ENABLED") == "1":
                from agent.activation_policy import register
                record = prepare_images(request, db)
                register(db, request, "Auth images staged. Production compatibility pending. Activation disabled.",
                         record["deployment"], record["staged"])
            elif request["version"] == 2 and os.environ.get(
                    "CD_AUTH_" + request["mode"].upper() + "_ENABLED") == "1":
                from agent.auth_release import execute
                finish(db, request, execute(request, db))
            else:
                raise ValueError("Auth operation disabled locally")
            return
        if request["service"] != "urbita-finance":
            raise ValueError("Unsupported service")
        if request["mode"] == "prepare":
            if os.environ.get("CD_PREPARE_ENABLED") != "1":
                raise ValueError("Prepare disabled locally")
            prepare(directory, request, state_db=db)
            return
        if request["mode"] != "dry-run":
            raise ValueError("Effective deployment disabled")
        verify_available(request["image"])
        deployment = plan(directory, request["image"])
        result = ("Dry-run passed. No deployment performed.\n"
                  + "Current: " + deployment["previous_image"] + "\n"
                  + "Candidate: " + deployment["candidate_image"] + "\n"
                  + "Migration policy: manual review required.")
        metrics.increment("urbita_cd_dry_runs_success_total")
    except Exception:
        result = "Request failed. Inspect local agent logs and configuration."
        metrics.increment("urbita_cd_dry_runs_failure_total")
        LOG.error("Preflight failed for issue %s", issue["number"])
    finish(db, request, result)


def flush_results(token, db):
    for run_id, attempt, issue, result in pending(db):
        marker = f"<!-- urbita-cd-result:{run_id}:{attempt} -->"
        try:
            found = False
            for page in range(1, 21):
                comments = api(f"/issues/{issue}/comments?per_page=100&page={page}", token)
                if any(c.get("body") == result + "\n" + marker for c in comments):
                    found = True
                    break
                if len(comments) < 100:
                    break
            else:
                raise RuntimeError("Comment pagination limit")
            if not found:
                api(f"/issues/{issue}/comments", token, {"body": result + "\n" + marker})
            delivered(db, run_id, attempt)
        except Exception:
            LOG.error("Result delivery pending for issue %s", issue)

def main():
    logging.basicConfig(level=logging.INFO)
    token = os.environ["CD_QUEUE_TOKEN"]
    key = os.environ["CD_REQUEST_KEY"].encode()
    directory = Path(os.environ["CD_FINANCE_DIRECTORY"])
    db = Path(os.environ["CD_STATE_DB"])
    if len(key) < 32 or not directory.is_absolute() or not db.is_absolute():
        raise ValueError("Invalid agent configuration")
    lock = open(str(db) + ".lock", "a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    initialize(db)
    recover(db)
    port = int(os.environ.get("CD_METRICS_PORT", "0"))
    if port:
        metrics.start(port)
    while True:
        try:
            flush_results(token, db)
            poll(token, key, directory, db)
            flush_results(token, db)
            metrics.poll_success()
        except Exception:
            metrics.increment("urbita_cd_github_errors_total")
            LOG.error("Queue polling failed; retrying")
        time.sleep(30)

if __name__ == "__main__":
    main()
