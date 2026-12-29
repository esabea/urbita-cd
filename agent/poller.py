"""Pull-only dry-run worker; fixed repository and local configuration."""
import json
import os
import time
import logging
from pathlib import Path
from urllib.request import Request, urlopen
from agent.auth import verify
from agent import metrics
from agent.requests import parse, claim
from agent.preflight import inspect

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
    if issue["user"]["login"] != "github-actions[bot]":
        raise ValueError("Unexpected issue author")
    return request

def poll(token, key, directory, db):
    for page in range(1, 21):
        issues = api(f"/issues?state=open&per_page=100&page={page}", token)
        for issue in issues:
            if "pull_request" in issue or not issue["title"].startswith("CD dry-run "):
                continue
            try:
                request = authorize(issue, token, key)
            except Exception:
                LOG.warning("Request %s not authorized or not ready", issue["number"])
                continue
            if not claim(db, request):
                continue
            try:
                inspect(directory, request["image"])
                result = "Dry-run passed. No deployment performed."
                metrics.increment("urbita_cd_dry_runs_success_total")
            except Exception:
                result = "Dry-run failed. Inspect local agent logs and configuration."
                metrics.increment("urbita_cd_dry_runs_failure_total")
                LOG.error("Preflight failed for issue %s", issue["number"])
            try:
                api(f"/issues/{int(issue['number'])}/comments", token, {"body": result})
            except Exception:
                LOG.error("Result delivery failed for issue %s; no automatic replay", issue["number"])
        if len(issues) < 100:
            break

def main():
    logging.basicConfig(level=logging.INFO)
    token = os.environ["CD_QUEUE_TOKEN"]
    key = os.environ["CD_REQUEST_KEY"].encode()
    directory = Path(os.environ["CD_FINANCE_DIRECTORY"])
    db = Path(os.environ["CD_STATE_DB"])
    if len(key) < 32 or not directory.is_absolute() or not db.is_absolute():
        raise ValueError("Invalid agent configuration")
    port = int(os.environ.get("CD_METRICS_PORT", "0"))
    if port:
        metrics.start(port)
    while True:
        try:
            poll(token, key, directory, db)
            metrics.poll_success()
        except Exception:
            metrics.increment("urbita_cd_github_errors_total")
            LOG.error("Queue polling failed; retrying")
        time.sleep(30)

if __name__ == "__main__":
    main()
