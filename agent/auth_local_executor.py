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
