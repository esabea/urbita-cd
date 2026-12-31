"""Durable, fixture-only Auth preparation records; never authorizes activation."""
import json
import sqlite3
from contextlib import closing


def persist_preparation(db_path, result):
    if (result.get('service') != 'urbita-auth' or result.get('status') != 'fixture_validated'
            or result.get('activation_enabled') is not False):
        raise ValueError('Only fixture validation records accepted')
    identity = tuple(result[k] for k in ('run_id', 'attempt'))
    if any(type(n) is not int or n <= 0 for n in identity):
        raise ValueError('Invalid request identity')
    payload = json.dumps(result, sort_keys=True, separators=(',', ':'))
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS auth_preparations (run_id INTEGER NOT NULL, attempt INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(run_id, attempt))')
        db.execute('INSERT OR IGNORE INTO auth_preparations VALUES (?, ?, ?)', (*identity, payload))
        existing = db.execute('SELECT payload FROM auth_preparations WHERE run_id=? AND attempt=?', identity).fetchone()[0]
        if existing != payload:
            raise RuntimeError('Conflicting Auth preparation record')


def load_preparation(db_path, run_id, attempt):
    with closing(sqlite3.connect(db_path)) as db:
        row = db.execute('SELECT payload FROM auth_preparations WHERE run_id=? AND attempt=?', (run_id, attempt)).fetchone()
        return json.loads(row[0]) if row else None
