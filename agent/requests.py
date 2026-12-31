"""Strict request envelope and durable replay protection."""
import json
import re
import sqlite3
from datetime import datetime, timezone, timedelta

def parse(body, now=None):
    now = now or datetime.now(timezone.utc)
    data = json.loads(body)
    if not isinstance(data, dict) or set(data) != {"version","service","mode","image","run_id","attempt","expires_at"}:
        raise ValueError("Invalid request fields")
    allowed = {"urbita-finance": ("dry-run", "prepare"), "urbita-auth": ("dry-run", "prepare")}
    service = data["service"]
    if type(data["version"]) is not int or data["version"] != 1 or not isinstance(service, str) or service not in allowed or data["mode"] not in allowed[service]:
        raise ValueError("Unsupported request")
    if not isinstance(data["image"], str) or not re.fullmatch(r"ghcr\.io/esabea/" + re.escape(service) + r"@sha256:[a-f0-9]{64}", data["image"]):
        raise ValueError("Invalid digest")
    for key in ("run_id", "attempt"):
        if type(data[key]) is not int or data[key] <= 0:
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
