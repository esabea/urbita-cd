"""Durable fixture operation journal with compare-and-set transitions."""
import json
import re
import sqlite3
from contextlib import closing
from agent.journal import require_single_transition

TRANSITIONS = {
    'planned': {'stopping', 'blocked'},
    'stopping': {'starting', 'recovering', 'blocked'},
    'starting': {'observing', 'recovering', 'blocked'},
    'observing': {'cleaning', 'recovering', 'blocked'},
    'cleaning': {'validated', 'recovering', 'blocked'},
    'recovering': {'recovered', 'blocked'},
    'validated': set(), 'recovered': set(), 'blocked': set(),
}


def _connect(path):
    db = sqlite3.connect(path, timeout=15)
    db.execute('PRAGMA synchronous=FULL')
    db.execute('CREATE TABLE IF NOT EXISTS auth_operations (run_id INTEGER NOT NULL, attempt INTEGER NOT NULL, phase TEXT NOT NULL, identity TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(run_id,attempt))')
    return db


def claim(path, run_id, attempt, *, network_id, previous_id, candidate_image_id):
    if any(type(n) is not int or n <= 0 for n in (run_id, attempt)):
        raise ValueError('Invalid operation identity')
    if not all(re.fullmatch(r'[a-f0-9]{64}', v) for v in (network_id, previous_id)) or not re.fullmatch(r'sha256:[a-f0-9]{64}', candidate_image_id):
        raise ValueError('Invalid fixture identity')
    identity = json.dumps(dict(network_id=network_id, previous_id=previous_id, candidate_image_id=candidate_image_id), sort_keys=True)
    with closing(_connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute("SELECT 1 FROM auth_operations WHERE phase NOT IN ('validated','recovered') AND json_extract(identity,'$.previous_id')=?", (previous_id,)).fetchone():
            raise RuntimeError('Fixture already has an unresolved operation')
        try:
            db.execute('INSERT INTO auth_operations(run_id,attempt,phase,identity) VALUES (?,?,?,?)', (run_id,attempt,'planned',identity))
        except sqlite3.IntegrityError as exc:
            raise RuntimeError('Operation already claimed') from exc


def transition(path, run_id, attempt, expected, target):
    if target not in TRANSITIONS.get(expected, set()):
        raise ValueError('Invalid operation transition')
    with closing(_connect(path)) as db, db:
        result = db.execute('UPDATE auth_operations SET phase=?,updated_at=CURRENT_TIMESTAMP WHERE run_id=? AND attempt=? AND phase=?', (target,run_id,attempt,expected))
        require_single_transition(result)


def load_operation(path, run_id, attempt):
    with closing(_connect(path)) as db:
        row = db.execute('SELECT phase,identity,updated_at FROM auth_operations WHERE run_id=? AND attempt=?',(run_id,attempt)).fetchone()
        return dict(phase=row[0],identity=json.loads(row[1]),updated_at=row[2]) if row else None
