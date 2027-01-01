"""Strict request envelope and durable replay protection."""
import json
import re
import sqlite3
from datetime import datetime, timezone, timedelta

def parse(body, now=None):
    now = now or datetime.now(timezone.utc)
    def unique(items):
        if len(dict(items)) != len(items):
            raise ValueError("Duplicate request field")
        return dict(items)
    data = json.loads(body, object_pairs_hook=unique)
    if type(data) is not dict or type(data.get("version")) is not int:
        raise ValueError("Invalid request")
    fields = {"version","service","mode","image","run_id","attempt","expires_at"}
    allowed = {"urbita-finance": ("dry-run", "prepare"), "urbita-auth": ("dry-run", "prepare")}
    if data["version"] == 2:
        fields.update(("prepare_run_id", "prepare_attempt"))
        allowed = {"urbita-finance": ("activate",), "urbita-auth": ("activate", "rollback", "reconcile")}
    if data["version"] == 3:
        fields.update(("prepare_run_id", "prepare_attempt", "rollback_image"))
        allowed = {"urbita-auth": ("rollback",)}
        target = data.get("rollback_image")
        if (not isinstance(target, str) or not re.fullmatch(r"ghcr\.io/esabea/urbita-auth@sha256:[a-f0-9]{64}", target)
                or target == data.get("image") or data.get("attempt") != 1):
            raise ValueError("Distinct immutable Auth rollback image required")
    if data.get("mode") == "activate":
        fields.add("confirmation")
        if not isinstance(data.get("confirmation"), str) or not re.fullmatch("[a-f0-9]{32}", data["confirmation"]):
            raise ValueError("PREPARE confirmation required")
    if set(data) != fields or data["version"] not in (1, 2, 3):
        raise ValueError("Invalid request fields")
    service = data["service"]
    if not isinstance(service, str) or service not in allowed or data["mode"] not in allowed[service]:
        raise ValueError("Unsupported request")
    if not isinstance(data["image"], str) or not re.fullmatch(r"ghcr\.io/esabea/" + re.escape(service) + r"@sha256:[a-f0-9]{64}", data["image"]):
        raise ValueError("Invalid digest")
    for key in fields & {"run_id", "attempt", "prepare_run_id", "prepare_attempt"}:
        if type(data[key]) is not int or not 0 < data[key] < 2**63:
            raise ValueError("Invalid workflow identity")
    expires = datetime.fromisoformat(data["expires_at"])
    if expires.tzinfo is None or not now < expires <= now + timedelta(hours=1):
        raise ValueError("Expired or excessive lifetime")
    return data

def claim(db_path, request):
    """Claim only after independent authorization; never retry implicitly."""
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE IF NOT EXISTS requests (run_id INTEGER, attempt INTEGER, state TEXT NOT NULL, PRIMARY KEY(run_id, attempt))")
        cursor = db.execute("INSERT OR IGNORE INTO requests (run_id, attempt, state) VALUES (?, ?, 'claimed')", (request["run_id"], request["attempt"]))
        return cursor.rowcount == 1


def initialize(db_path):
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE IF NOT EXISTS requests (run_id INTEGER, attempt INTEGER, state TEXT NOT NULL, PRIMARY KEY(run_id, attempt))")
        columns = {row[1] for row in db.execute("PRAGMA table_info(requests)")}
        for name, kind in (("issue_number", "INTEGER"), ("result", "TEXT")):
            if name not in columns:
                db.execute("ALTER TABLE requests ADD COLUMN " + name + " " + kind)

def claim_with_issue(db_path, request, issue_number):
    with sqlite3.connect(db_path) as db:
        cursor = db.execute("INSERT OR IGNORE INTO requests (run_id, attempt, state, issue_number) VALUES (?, ?, 'claimed', ?)", (request["run_id"], request["attempt"], issue_number))
        return cursor.rowcount == 1

def finish(db_path, request, result):
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE requests SET state='pending_delivery', result=? WHERE run_id=? AND attempt=? AND state='claimed'", (result, request["run_id"], request["attempt"]))

def recover(db_path):
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE requests SET state='pending_delivery', result='Request interrupted; submit a new request. No automatic replay.' WHERE state='claimed' AND issue_number IS NOT NULL")

def pending(db_path):
    with sqlite3.connect(db_path) as db:
        return db.execute("SELECT run_id, attempt, issue_number, result FROM requests WHERE state='pending_delivery'").fetchall()

def delivered(db_path, run_id, attempt):
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE requests SET state='delivered' WHERE run_id=? AND attempt=? AND state='pending_delivery'", (run_id, attempt))


def known_issue(db_path, issue_number):
    """Skip issues already durably claimed, including pending result delivery."""
    with sqlite3.connect(db_path) as db:
        return db.execute("SELECT 1 FROM requests WHERE issue_number=? LIMIT 1",
                          (issue_number,)).fetchone() is not None
