"""Production Auth read-only preflight; mutation remains disabled."""
import json
import os
from pathlib import Path
import subprocess
import time

from agent.auth_planning import plan_auth, AUTH_IMAGE

DIRECTORY = Path("/opt/urbita-auth/production")
PROJECT = "urbita-auth-production"


def inspect_compose(directory, image):
    if directory != DIRECTORY or not AUTH_IMAGE.fullmatch(image):
        raise ValueError("Invalid production Auth target")
    env = dict(os.environ, IMAGE=image)
    result = subprocess.run(
        ["docker", "compose", "--project-name", PROJECT, "--env-file",
         ".env", "-f", "compose.yaml", "config", "--format", "json"],
        cwd=directory, env=env, capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise RuntimeError("Auth Compose validation failed")
    services = json.loads(result.stdout)["services"]
    if set(services) != {"auth"} or services["auth"]["image"] != image:
        raise RuntimeError("Unexpected Auth Compose service or image")
    return {"service": "auth", "image": image}


def dry_run(request):
    if request.get("service") != "urbita-auth" or request.get("mode") != "dry-run":
        raise ValueError("Auth dry-run required")
    image = request["image"]
    deployment = plan_auth(DIRECTORY, image, project=PROJECT)
    inspect_compose(DIRECTORY, image)
    if plan_auth(DIRECTORY, image, project=PROJECT) != deployment:
        raise RuntimeError("Auth changed during inspection")
    return ("Auth dry-run passed. No deployment performed.\n"
            "Current: " + deployment["previous_image"] + "\n"
            "Candidate: " + image + "\n"
            "Activation disabled; compatibility validation pending.")


def _prepare_images(request, state_db, *, shared=False):
    """Stage immutable images only; never authorize activation."""
    from contextlib import closing
    import sqlite3
    from agent.operation_lock import deployment_lock
    from agent.registry import verify_available
    from agent.staging import prepare as stage
    from agent.auth_production_probe import baseline, candidate_schema_contract

    from agent.auth_crypto_probe import compare_crypto, evidence

    if request.get("service") != "urbita-auth" or request.get("mode") != "prepare":
        raise ValueError("Auth prepare required")
    image = request["image"]
    identity = (request["run_id"], request["attempt"])
    if any(type(n) is not int or n <= 0 for n in identity):
        raise ValueError("Invalid request identity")
    with deployment_lock(Path(str(state_db) + ".auth-prepare.lock")):
        with closing(sqlite3.connect(state_db)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS auth_production_staging (run_id INTEGER, attempt INTEGER, payload TEXT NOT NULL, PRIMARY KEY(run_id, attempt))")
            if db.execute("SELECT 1 FROM auth_production_staging WHERE run_id=? AND attempt=?", identity).fetchone():
                raise RuntimeError("Auth preparation already recorded")
            db.execute("INSERT INTO auth_production_staging VALUES (?, ?, ?)", (*identity, json.dumps({"status":"started", "candidate_image":image})))
        if shared:
            from agent.auth_shared import DIRECTORY as directory, PROJECT as project, validate_overlay, render, running_contract
            inventory = running_contract()
            original = render()
            def snapshot():
                plan = validate_overlay(image)
                if render() != original or running_contract() != inventory:
                    raise RuntimeError("Shared Compose changed during preparation")
                return plan
        else:
            directory, project = DIRECTORY, PROJECT
            def snapshot():
                return plan_auth(directory, image, project=project)
            inspect_compose(directory, image)
        deployment = snapshot()
        observed = baseline(directory, project, image)
        if observed["image_id"] != deployment["previous_image_id"]:
            raise RuntimeError("Auth baseline image mismatch")
        verify_available(image, service="urbita-auth")
        staged = stage(deployment["previous_image"], image, deployment["previous_image_id"],
                       *identity, service="urbita-auth")
        if snapshot() != deployment:
            raise RuntimeError("Auth changed during preparation")
        previous_schema = candidate_schema_contract(staged["previous_image_id"])
        candidate_schema = candidate_schema_contract(staged["candidate_image_id"])
        if previous_schema != candidate_schema:
            raise RuntimeError("Auth schema contract changed; manual review required")
        ids = staged["previous_image_id"], staged["candidate_image_id"]
        crypto = compare_crypto(*ids)
        expected = evidence(*ids)
        if json.dumps(crypto, sort_keys=True) != json.dumps(expected, sort_keys=True):
            raise RuntimeError("Invalid Auth crypto evidence")
        if snapshot() != deployment:
            raise RuntimeError("Auth changed during crypto verification")
        if baseline(directory, project, image) != observed or (shared and snapshot() != deployment):
            raise RuntimeError("Auth baseline changed during preparation")
        result = {"prepared_at": int(time.time()), "synthetic_crypto": expected, "schema_contract": candidate_schema, "production_baseline": observed, "status": "images_staged", "deployment": deployment, "staged": staged,
                  "compatibility_validated": False, "activation_enabled": False}
        if shared:
            result["shared_inventory"] = inventory
        with closing(sqlite3.connect(state_db)) as db, db:
            db.execute("UPDATE auth_production_staging SET payload=? WHERE run_id=? AND attempt=?",
                       (json.dumps(result, sort_keys=True), *identity))
        return result


def attach_fixture_evidence(state_db, run_id, attempt, fixture_db, fixture_run_id, fixture_attempt):
    """Associate matching isolated evidence, not production compatibility approval."""
    from contextlib import closing
    import sqlite3
    from agent.auth_prepare_state import load_preparation
    from agent.auth_compatibility import parse_probe
    from agent.operation_lock import deployment_lock

    evidence = load_preparation(fixture_db, fixture_run_id, fixture_attempt)
    if not evidence or evidence.get("status") != "fixture_validated" or evidence.get("activation_enabled") is not False:
        raise ValueError("Validated isolated evidence required")
    probe = parse_probe(json.dumps(evidence["compatibility"]))
    with deployment_lock(Path(str(state_db) + ".auth-prepare.lock")):
        with closing(sqlite3.connect(state_db)) as db, db:
            row = db.execute("SELECT payload FROM auth_production_staging WHERE run_id=? AND attempt=?", (run_id, attempt)).fetchone()
            if not row:
                raise ValueError("Staging record required")
            record = json.loads(row[0])
            if record.get("status") != "images_staged":
                raise ValueError("Completed staging required")
            for key in ("previous_image_id", "candidate_image_id"):
                if record["staged"][key] != evidence["staged"][key]:
                    raise ValueError("Fixture image identity mismatch")
            for key in ("previous_image", "candidate_image"):
                if record["deployment"][key] != evidence["deployment"][key]:
                    raise ValueError("Fixture image reference mismatch")
            record["fixture_evidence"] = {"run_id": fixture_run_id, "attempt": fixture_attempt,
                                          "compatibility": probe}
            record["compatibility_validated"] = False
            record["activation_enabled"] = False
            db.execute("UPDATE auth_production_staging SET payload=? WHERE run_id=? AND attempt=?",
                       (json.dumps(record, sort_keys=True), run_id, attempt))
            return record

def validate_staged_fixture(state_db, run_id, attempt, *, network, env_file, secrets_directory):
    """Probe staged images with synthetic credentials only; never grant activation."""
    from contextlib import closing
    import sqlite3
    from agent.auth_probe import compare_images, isolated_network_id
    from agent.operation_lock import deployment_lock
    with deployment_lock(Path(str(state_db) + ".auth-prepare.lock")):
        with closing(sqlite3.connect(state_db)) as db, db:
            row = db.execute("SELECT payload FROM auth_production_staging WHERE run_id=? AND attempt=?",
                             (run_id, attempt)).fetchone()
            if not row:
                raise ValueError("Staging record required")
            record = json.loads(row[0])
            if record.get("status") != "images_staged" or record.get("activation_enabled") is not False:
                raise ValueError("Inactive staged images required")
            if not network.startswith("urbita-cd-auth-test-"):
                raise ValueError("Isolated fixture required")
            network_id = isolated_network_id(network)
            staged = record["staged"]
            compatibility = compare_images(staged["previous_image_id"], staged["candidate_image_id"],
                                           network=network, env_file=env_file,
                                           secrets_directory=secrets_directory)
            if isolated_network_id(network) != network_id:
                raise RuntimeError("Auth fixture network changed")
            record["isolated_compatibility"] = compatibility
            record["compatibility_validated"] = False
            record["activation_enabled"] = False
            db.execute("UPDATE auth_production_staging SET payload=? WHERE run_id=? AND attempt=?",
                       (json.dumps(record, sort_keys=True), run_id, attempt))
            return record


def prepare_images(request, state_db):
    """Coordinate with the legacy deployment and image cleanup locks."""
    from agent.operation_lock import existing_auth_lock
    with existing_auth_lock(DIRECTORY / ".deploy.lock"):
        with existing_auth_lock(DIRECTORY.parent / ".image-cleanup.lock"):
            return _prepare_images(request, state_db)
