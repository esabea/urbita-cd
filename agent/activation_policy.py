"""One-shot approval of an exact, delivered PREPARE. Only Finance supports host activation."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

from agent.requests import parse

VALIDATED_SERVICES = frozenset({'urbita-finance'})


def register(path, request, result, deployment, staged, revision=None):
    service = request["service"]
    if (request["mode"] != "prepare" or deployment["service"] != service
            or request["image"] != deployment["candidate_image"]
            or staged["previous_image_id"] != deployment["previous_image_id"]):
        raise ValueError("Invalid preparation identity")
    ids = [staged[side + "_image_id"] for side in ("previous", "candidate")]
    if not all(re.fullmatch(r"sha256:[a-f0-9]{64}", i) for i in ids):
        raise ValueError("Invalid image IDs")
    eligible = (deployment["change_required"] is True and ids[0] != ids[1]
                and deployment["previous_image"] != request["image"]
                and (service == "urbita-auth" or revision is not None))
    key = request["run_id"], request["attempt"]
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS cd_prepared (
            run INTEGER, attempt INTEGER, service TEXT, image TEXT, previous TEXT,
            old_id TEXT, new_id TEXT, revision TEXT, prepared INTEGER, eligible INTEGER,
            receipt TEXT NOT NULL, used_by INTEGER UNIQUE, PRIMARY KEY(run,attempt))""")
        db.execute("UPDATE cd_prepared SET eligible=0 WHERE service=?", (service,))
        receipt = secrets.token_hex(16)
        db.execute("INSERT INTO cd_prepared VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
                   (*key, service, request["image"], deployment["previous_image"],
                    *ids, revision, int(time.time()), int(eligible), receipt))
        if eligible:
            result += "\nPrepared image: " + request["image"] + "\nConfirmation: " + receipt
        else:
            result += "\nNot eligible for activation."
        if db.execute("""UPDATE requests SET state='pending_delivery', result=?
                WHERE run_id=? AND attempt=? AND state='claimed'""", (result, *key)).rowcount != 1:
            raise RuntimeError("Missing PREPARE claim")


def reserve(path, request):
    parse(json.dumps(request))
    service = request["service"]
    if request["mode"] != "activate" or request["run_id"] == request["prepare_run_id"]:
        raise ValueError("Separate later activation required")
    key = request["prepare_run_id"], request["prepare_attempt"]
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.row_factory = sqlite3.Row
        row = db.execute("""SELECT p.* FROM cd_prepared p JOIN requests r
             ON r.run_id=p.run AND r.attempt=p.attempt
             WHERE p.run=? AND p.attempt=? AND p.service=? AND p.image=? AND p.receipt=?
             AND r.state='delivered' AND p.eligible=1 AND p.used_by IS NULL""",
             (*key, service, request["image"], request["confirmation"])).fetchone()
        if not row or not 0 <= time.time()-row["prepared"] < 1800:
            raise RuntimeError("Fresh unused delivered PREPARE required")
        if not db.execute("SELECT 1 FROM requests WHERE run_id=? AND attempt=? AND state='claimed'",
                          (request["run_id"], request["attempt"])).fetchone():
            raise RuntimeError("Missing activation claim")
        db.execute("UPDATE cd_prepared SET used_by=? WHERE run=? AND attempt=?",
                   (request["run_id"], *key))
        return dict(row, used_by=request["run_id"])


def revalidate(path, request, approval):
    parse(json.dumps(request))
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        live = db.execute("""SELECT * FROM cd_prepared WHERE run=? AND attempt=?
            AND service=? AND image=? AND receipt=? AND used_by=? AND eligible=1""",
            (request["prepare_run_id"], request["prepare_attempt"], request["service"],
             request["image"], request["confirmation"], request["run_id"])).fetchone()
        if not live or dict(live) != approval or not 0 <= time.time()-live["prepared"] < 1800:
            raise RuntimeError("Approval no longer valid")


def dispatch(path, directory, request):
    service = request["service"]
    flag = {"urbita-auth":"CD_AUTH_ACTIVATE_ENABLED", "urbita-finance":"CD_FINANCE_ACTIVATE_ENABLED"}[service]
    from agent.finance_host import permitted
    if (service not in VALIDATED_SERVICES or os.getenv(flag) != "1"
            or (service == "urbita-finance" and not permitted())):
        raise RuntimeError("Production activation disabled")
    approval = reserve(path, request)
    if service == "urbita-auth":
        from agent.auth_release import execute
        return execute(request, path, approval=approval)
    from agent.operation_lock import vps_operation_lock
    with vps_operation_lock():
        return _dispatch_finance(path, directory, request, approval)


def _dispatch_finance(path, directory, request, approval):
    from agent.finance_host import check_host
    from agent.database_targets import FINANCE
    from agent.orchestrator import execute

    check_host(path, directory, request, approval)

    def recheck(details):
        check_host(path, directory, request, approval)
        parse(json.dumps(request))
        revalidate(path, request, approval)
        if (details["previous_image"] != approval["previous"]
                or details["previous_image_id"] != approval["old_id"]
                or details["candidate_image_id"] != approval["new_id"]
                or details["revision"][0] != approval["revision"]):
            raise RuntimeError("Finance changed since PREPARE")

    return execute(directory, request["image"], request["run_id"], request["attempt"],
                   journal=Path(str(path)+".finance"), approved_image=approval["image"],
                   backup_directory=Path("/var/lib/urbita-cd-executor/backups/finance"),
                   pg_service="finance", pg_database=FINANCE.database, before_activate=recheck)
