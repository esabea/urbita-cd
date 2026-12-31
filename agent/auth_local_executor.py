"""Production Auth read-only preflight; mutation remains disabled."""
import json
import os
from pathlib import Path
import subprocess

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


def prepare_images(request, state_db):
    """Stage immutable images only; never authorize activation."""
    from contextlib import closing
    import sqlite3
    from agent.operation_lock import deployment_lock
    from agent.registry import verify_available
    from agent.staging import prepare as stage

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
            db.execute("INSERT INTO auth_production_staging VALUES (?, ?, ?)", (*identity, '{"status":"started"}'))
        deployment = plan_auth(DIRECTORY, image, project=PROJECT)
        inspect_compose(DIRECTORY, image)
        verify_available(image, service="urbita-auth")
        staged = stage(deployment["previous_image"], image, deployment["previous_image_id"],
                       *identity, service="urbita-auth")
        if plan_auth(DIRECTORY, image, project=PROJECT) != deployment:
            raise RuntimeError("Auth changed during preparation")
        result = {"status": "images_staged", "deployment": deployment, "staged": staged,
                  "compatibility_validated": False, "activation_enabled": False}
        with closing(sqlite3.connect(state_db)) as db, db:
            db.execute("UPDATE auth_production_staging SET payload=? WHERE run_id=? AND attempt=?",
                       (json.dumps(result, sort_keys=True), *identity))
        return result
