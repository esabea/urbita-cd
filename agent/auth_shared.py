"""Shared Compose validation and gated image staging without activation."""
import json
from pathlib import Path
import subprocess

from agent.auth_planning import AUTH_IMAGE, plan_auth

DIRECTORY = Path("/opt/apps/urbita")
PROJECT = "urbita-internal"
SERVICE = "auth-internal"
SERVICES = {SERVICE, "api-internal", "photo-worker"}


def render(image=None):
    command = ["docker", "compose", "--project-name", PROJECT, "-f",
               "preview.compose.yaml", "-f", "api-update.compose.json"]
    overlay = None
    if image is not None:
        if not AUTH_IMAGE.fullmatch(image):
            raise ValueError("Invalid Auth digest")
        command += ["-f", "-"]
        overlay = json.dumps({"services": {SERVICE: {"image": image}}})
    result = subprocess.run(command + ["config", "--format", "json"], cwd=DIRECTORY,
                            input=overlay, capture_output=True, timeout=60, text=True)
    if result.returncode:
        raise RuntimeError("Shared Compose inspection failed")
    try:
        config = json.loads(result.stdout)
        if config["name"] == PROJECT and set(config["services"]) == SERVICES:
            return config
    except (ValueError, KeyError, TypeError):
        pass
    raise RuntimeError("Unexpected shared Compose configuration")


def dry_run(request):
    if request.get("mode") != "dry-run" or request.get("service") != "urbita-auth":
        raise ValueError("Only Auth dry-run is permitted")
    image = request["image"]
    before = validate_overlay(image)
    return ("Auth dry-run passed for urbita-internal/auth-internal. No deployment performed.\n"
            "Current: " + before["previous_image"] + "\nCandidate: " + image)


def validate_overlay(image):
    before = plan_auth(DIRECTORY, image, project=PROJECT)
    expected = render()
    auth = expected["services"][SERVICE]
    if auth.get("image") != before["previous_image"] or "build" in auth:
        raise RuntimeError("Running and configured Auth differ")
    auth["image"] = image
    if render(image) != expected or plan_auth(DIRECTORY, image, project=PROJECT) != before:
        raise RuntimeError("Unexpected shared project change")
    return before


def prepare_shared(request, db):
    from agent.auth_local_executor import _prepare_images
    from agent.operation_lock import vps_operation_lock
    with vps_operation_lock():
        return _prepare_images(request, db, shared=True)
