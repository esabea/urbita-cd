"""Manual shared Auth recovery. Reconciliation never starts or stops a service."""
from contextlib import closing
import json
import os
import re
import sqlite3
import time
from pathlib import Path

from agent import auth_shared as shared
from agent import auth_shared_release as release
from agent.auth_release import _verify_images
from agent.auth_crypto_probe import evidence
from agent.operation_lock import deployment_lock, vps_operation_lock
from agent.requests import parse

require = release.require


def allowed(mode):
    if mode not in ("rollback", "reconcile") or os.geteuid() != 0:
        return False
    if mode == "reconcile":
        return os.getenv("CD_AUTH_SHARED_RECONCILE_ENABLED") == "1"
    return (os.getenv("CD_AUTH_SHARED_ROLLBACK_ENABLED") == "1"
            and os.getenv("CD_AUTH_SHARED_ACTIVATE_ENABLED", "0") == "0"
            and os.getenv("CD_FINANCE_ACTIVATE_ENABLED") == "0")


def load(db, request):
    key = request["prepare_run_id"], request["prepare_attempt"]
    prep = db.execute("""SELECT p.previous,p.image,p.old_id,p.new_id,p.used_by
        FROM cd_prepared p JOIN requests r ON r.run_id=p.run AND r.attempt=p.attempt
        WHERE p.run=? AND p.attempt=? AND p.service='urbita-auth' AND r.state='delivered'""", key).fetchone()
    require(prep and prep[1] == request["image"], "Preparation mismatch")
    row = db.execute("SELECT payload FROM auth_production_staging WHERE run_id=? AND attempt=?", key).fetchone()
    require(row, "Missing staging record")
    record = json.loads(row[0])
    plan, staged = record["deployment"], record["staged"]
    previous, candidate, old_id, new_id, activation = prep
    require(record["status"] == "images_staged" and plan["project"] == shared.PROJECT
            and plan["service"] == "urbita-auth" and previous != candidate and old_id != new_id
            and plan["previous_image"] == previous and plan["candidate_image"] == candidate
            and plan["previous_image_id"] == old_id and record["production_baseline"]["image_id"] == old_id
            and staged["previous_image_id"] == old_id and staged["candidate_image_id"] == new_id
            and json.dumps(record["synthetic_crypto"], sort_keys=True) ==
            json.dumps(evidence(old_id, new_id), sort_keys=True), "Inconsistent staging")
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='shared_auth_events'").fetchone()
    events = db.execute("SELECT run,prep,phase FROM shared_auth_events ORDER BY rowid").fetchall() if exists else []
    if events and events[-1][2] not in ("active", "rolled_back"):
        raise RuntimeError("Unresolved shared Auth operation")
    if activation is None:
        latest = db.execute("SELECT run,attempt FROM cd_prepared WHERE service='urbita-auth' ORDER BY rowid DESC LIMIT 1").fetchone()
        require(latest == key, "Superseded preparation")
        require(request["mode"] == "reconcile" and not any(p == key[0] for _, p, _ in events),
                "No activation to reverse")
        return record, "prepared", None
    require(events and events[-1][1] == key[0], "Superseded preparation")
    require(db.execute("SELECT 1 FROM requests WHERE run_id=? AND attempt=1 AND state='delivered'",
                       (activation,)).fetchone(), "Activation outcome pending")
    history = [(run, phase) for run, p, phase in events if p == key[0]]
    start = [(activation, "activating")]
    manual = events[-1][0]
    rollback = [(manual, "rolling_back"), (manual, "rolled_back")]
    require(history == [(run, phase) for run, _, phase in events[-len(history):]],
            "Interleaved release history")
    require(history == start + [(activation, "active")]
            or (manual == activation and history == start + rollback)
            or (manual != activation and history == start + [(activation, "active")] + rollback),
            "Ambiguous release history")
    return record, events[-1][2], activation


def verify(record, state):
    _verify_images(record)
    inventory = shared.running_contract()
    expected = record["shared_inventory"]
    require(release.others(json.loads(json.dumps(inventory))) == release.others(expected),
            "Sibling drift")
    plan = record["deployment"]
    live = plan["candidate_image" if state == "active" else "previous_image"]
    other = plan["previous_image" if state == "active" else "candidate_image"]
    require(shared.validate_overlay(other)["previous_image"] == live, "Compose drift")
    cid = inventory[shared.SERVICE][0]
    if state == "prepared":
        require(json.loads(json.dumps(inventory)) == expected, "Prepared inventory changed")
    release.observe(record, live, cid)
    require(shared.running_contract() == inventory, "Unstable inventory")
    return cid


def recover(db, request):
    try:
        record, state, activation = load(db, request)
    except RuntimeError as exc:
        if request["mode"] == "reconcile":
            return "Manual review required. No replay. " + str(exc)
        raise
    if request["mode"] == "reconcile":
        try:
            verify(record, state)
        except Exception:
            return "Manual review required. Live state not verified. No replay."
        return "Shared Auth verified: " + state + ". No deployment performed."
    key = request["prepare_run_id"], request["prepare_attempt"]
    plan = record["deployment"]
    require(request["run_id"] not in (activation, key[0]) and state == "active" and request["rollback_image"] == plan["previous_image"]
            and os.getenv("CD_AUTH_PREPARE_ID") == "%d-%d" % key
            and os.getenv("CD_AUTH_ROLLBACK_ACTIVATION") == str(activation)
            and os.getenv("CD_AUTH_VERIFIED_PREVIOUS") == plan["previous_image"]
            and os.getenv("CD_AUTH_VERIFIED_CANDIDATE") == request["image"], "Rollback not authorized")
    cid = verify(record, state)
    require(re.fullmatch("[a-f0-9]{64}", cid) and cid == os.getenv("CD_AUTH_ROLLBACK_CONTAINER"),
            "Unexpected active container")
    release.runtime_check(plan["candidate_image"], plan["previous_image"])

    def authorize():
        parse(json.dumps(request))
        release.trusted()
        require(allowed("rollback") and load(db, request) == (record, state, activation)
                and shared.running_contract()[shared.SERVICE][0] == cid, "Rollback target changed")

    def phase(value):
        with db:
            db.execute("INSERT INTO shared_auth_events VALUES (?,?,?,?)",
                       (request["run_id"], key[0], value, int(time.time())))

    return release.transition(plan["candidate_image"], plan["previous_image"],
                              lambda image, current: release.observe(record, image, current),
                              phase, authorize, manual_rollback=True)


def execute(path, request):
    parse(json.dumps(request))
    require(Path(path) == release.STATE and request["service"] == "urbita-auth"
            and allowed(request["mode"]) and request["attempt"] == 1
            and request["version"] == (3 if request["mode"] == "rollback" else 2),
            "Shared recovery disabled")
    with vps_operation_lock(), deployment_lock(Path(str(path)+".auth-prepare.lock")), closing(sqlite3.connect(path)) as db:
        release.trusted()
        return recover(db, request)
