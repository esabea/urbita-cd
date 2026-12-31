"""Manual Auth transitions. No unattended resume or database rollback."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time

from agent.auth_compatibility import parse_probe, require_compatible
from agent.auth_crypto_probe import evidence
from agent.auth_local_executor import DIRECTORY, PROJECT, inspect_compose
from agent.auth_planning import plan_auth, AUTH_IMAGE
from agent.auth_production_probe import baseline, candidate_schema_contract
from agent.requests import parse

# Hard gate until host permissions and production contract are independently verified.
PRODUCTION_VALIDATED = False


def _activation_checks(record, now):
    prepared = record.get("prepared_at")
    if type(prepared) is not int or not 0 <= now - prepared < 1800:
        raise RuntimeError("Missing or stale Auth preparation")
    plan = record["deployment"]
    staged = record["staged"]
    if (plan.get("service") != "urbita-auth" or plan.get("project") != PROJECT
            or plan.get("migration_policy") != "shared-api-schema-no-auth-migrations"
            or plan.get("change_required") is not True
            or plan["previous_image"] == plan["candidate_image"]
            or staged["previous_image_id"] == staged["candidate_image_id"]
            or plan.get("previous_image_id") != staged["previous_image_id"]
            or record["production_baseline"].get("image_id") != staged["previous_image_id"]):
        raise RuntimeError("Inconsistent Auth preparation")
    parse_probe(json.dumps(record["production_baseline"].get("compatibility")))
    # The fixture has its own synthetic identity. Never compare its key to production.
    parse_probe(json.dumps(record.get("isolated_compatibility")))


def _docker(*args):
    result = subprocess.run(["docker", *args], capture_output=True, timeout=30)
    if result.returncode:
        raise RuntimeError("Auth image inspection failed")
    return result.stdout.decode("ascii").strip()


def _verify_images(record):
    staged = record["staged"]
    plan = record["deployment"]
    for side in ("previous", "candidate"):
        ref = plan[side + "_image"]
        if not AUTH_IMAGE.fullmatch(ref):
            raise ValueError("Invalid Auth digest")
        image = staged[side + "_image_id"]
        if not re.fullmatch("sha256:[a-f0-9]{64}", image):
            raise ValueError("Invalid Auth ID")
        if _docker("image", "inspect", "--format", "{{.Id}}", ref) != image:
            raise RuntimeError("Auth digest changed")
        if candidate_schema_contract(image) != record["schema_contract"]:
            raise RuntimeError("Auth schema changed")
    pin = staged["rollback_container_id"]
    if not re.fullmatch("[a-f0-9]{64}", pin) or _docker(
            "inspect", "--type", "container", "--format", "{{.Image}} {{.State.Status}}",
            pin) != staged["previous_image_id"] + " created":
        raise RuntimeError("Rollback pin missing")


def _replace(image):
    if not AUTH_IMAGE.fullmatch(image):
        raise ValueError("Auth digest required")
    inspect_compose(DIRECTORY, image)
    result = subprocess.run([
        "docker", "compose", "--project-name", PROJECT, "--env-file", ".env",
        "-f", "compose.yaml", "up", "-d", "--no-deps", "--no-build",
        "--pull", "never", "--wait", "--wait-timeout", "150", "auth"],
        env=dict(os.environ, IMAGE=image), cwd=DIRECTORY, capture_output=True, timeout=310)
    if result.returncode:
        raise RuntimeError("Auth replacement requires review")


def _observe(record, side):
    ref = record["deployment"][side + "_image"]
    current = plan_auth(DIRECTORY, ref, project=PROJECT)
    observed = baseline(DIRECTORY, PROJECT, ref)
    if (current["previous_image"] != ref or
            observed["image_id"] != record["staged"][side + "_image_id"]):
        raise RuntimeError("Unexpected running Auth image")
    require_compatible(record["production_baseline"]["compatibility"], observed["compatibility"])
    return observed


def _save(db, key, phase, cid=None):
    with db:
        db.execute("INSERT INTO auth_release_events VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (*key, phase, cid, int(time.time())))


def _execute(db, request, *, approval=None):
    key = tuple(request[k] for k in ("prepare_run_id", "prepare_attempt", "run_id", "attempt"))
    mode = request["mode"]
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS auth_release_events (
            prep INTEGER, prep_attempt INTEGER, run INTEGER, attempt INTEGER,
            phase TEXT NOT NULL, cid TEXT, recorded INTEGER, UNIQUE(run,attempt,phase))""")
    row = db.execute("SELECT payload FROM auth_production_staging WHERE run_id=? AND attempt=?",
                     key[:2]).fetchone()
    if not row:
        raise ValueError("Unknown preparation")
    record = json.loads(row[0])
    if (mode == "reconcile" and record.get("status") == "started"
            and request["image"] == record.get("candidate_image")):
        return "Incomplete Auth PREPARE. Manual inspection required. No replay."
    if record.get("status") != "images_staged":
        raise RuntimeError("Incomplete preparation requires manual review")
    plan = record["deployment"]
    target = "previous" if mode == "rollback" else "candidate"
    if request["image"] != plan[target + "_image"]:
        raise ValueError("Approval digest mismatch")
    last = db.execute("SELECT prep,prep_attempt,phase,cid FROM auth_release_events ORDER BY rowid DESC LIMIT 1").fetchone()
    if last and last[2] not in ("activating", "rolling_back", "blocked", "active", "rolled_back"):
        raise RuntimeError("Unknown Auth journal phase")
    if last and last[2] in ("activating", "rolling_back", "blocked"):
        if mode != "reconcile" or last[:2] != key[:2]:
            raise RuntimeError("Unresolved Auth operation")
        if last[2] != "blocked":
            _save(db, key, "blocked")
        return "Interrupted Auth operation blocked. Manual inspection required."
    if mode == "reconcile":
        if not last or last[:2] != key[:2]:
            if db.execute("SELECT 1 FROM auth_release_events WHERE prep=? AND prep_attempt=?",
                          key[:2]).fetchone():
                raise RuntimeError("Superseded preparation")
            _verify_images(record)
            if _observe(record, "previous") != record["production_baseline"]:
                raise RuntimeError("Stale preparation")
            return "Prepared images and baseline confirmed. Activation disabled."
        side = "candidate" if last[2] == "active" else "previous"
        try:
            if _observe(record, side)["container_id"] != last[3]:
                raise RuntimeError("Auth drift requires review")
        except Exception:
            _save(db, key, "blocked")
            raise
        return "Auth state confirmed: " + last[2]
    if not PRODUCTION_VALIDATED or mode not in ("activate", "rollback"):
        raise RuntimeError("Production mutation disabled")
    staged = record["staged"]
    expected = evidence(staged["previous_image_id"], staged["candidate_image_id"])
    if json.dumps(record["synthetic_crypto"], sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("Missing crypto evidence")
    if mode == "activate":
        if (not approval or record.get("activation_enabled") is not False or
                record.get("compatibility_validated") is not False or
                db.execute("SELECT 1 FROM auth_release_events WHERE prep=? AND prep_attempt=?", key[:2]).fetchone()):
            raise RuntimeError("Fresh validated preparation required")
        _activation_checks(record, int(time.time()))
        expected_cid = record["production_baseline"]["container_id"]
    else:
        if not last or last[:3] != (*key[:2], "active"):
            raise RuntimeError("Current activation required")
        expected_cid = last[3]
    _verify_images(record)
    before = _observe(record, "previous" if mode == "activate" else "candidate")
    if before["container_id"] != expected_cid:
        raise RuntimeError("Auth container changed")
    parse(json.dumps(request))
    if mode == "activate":
        _activation_checks(record, int(time.time()))
    _save(db, key, "activating" if mode == "activate" else "rolling_back")
    try:
        _replace(request["image"])
        observed = _observe(record, target)
        time.sleep(15)
        if observed != _observe(record, target) or observed["container_id"] == expected_cid:
            raise RuntimeError("Unstable Auth replacement")
    except Exception:
        _save(db, key, "blocked")
        raise
    phase = "active" if mode == "activate" else "rolled_back"
    _save(db, key, phase, observed["container_id"])
    return "Auth status: " + phase


def execute(request, state_db, *, approval=None):
    from agent.operation_lock import deployment_lock, existing_auth_lock
    if parse(json.dumps(request))["service"] != "urbita-auth" or request["version"] != 2:
        raise ValueError("Auth release request required")
    with existing_auth_lock(DIRECTORY / ".deploy.lock"), \
            existing_auth_lock(DIRECTORY.parent / ".image-cleanup.lock"), \
            deployment_lock(Path(str(state_db) + ".auth-prepare.lock")), \
            closing(sqlite3.connect(state_db)) as db:
        if request["mode"] == "activate":
            from agent.activation_policy import revalidate
            revalidate(state_db, request, approval)
            if not approval or approval["service"] != "urbita-auth" or approval["image"] != request["image"]:
                raise RuntimeError("Common activation approval required")
            row = db.execute("SELECT payload FROM auth_production_staging WHERE run_id=? AND attempt=?",
                             (request["prepare_run_id"], request["prepare_attempt"])).fetchone()
            record = json.loads(row[0])
            if (record["deployment"]["previous_image"] != approval["previous"]
                    or record["staged"]["previous_image_id"] != approval["old_id"]
                    or record["staged"]["candidate_image_id"] != approval["new_id"]):
                raise RuntimeError("Auth approval mismatch")
        return _execute(db, request, approval=approval)
