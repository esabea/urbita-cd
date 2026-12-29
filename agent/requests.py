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
    if type(data["version"]) is not int or data["version"] != 1 or data["service"] != "urbita-finance" or data["mode"] != "dry-run":
        raise ValueError("Unsupported request")
    if not isinstance(data["image"], str) or not re.fullmatch(r"ghcr\.io/esabea/urbita-finance@sha256:[a-f0-9]{64}", data["image"]):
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
        cursor = db.execute("INSERT OR IGNORE INTO requests VALUES (?, ?, 'claimed')", (request["run_id"], request["attempt"]))
        return cursor.rowcount == 1
