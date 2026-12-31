"""Shared Compose validation and gated image staging without activation."""
import json
from pathlib import Path
import subprocess
import re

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


def running_contract():
    """Compare live Compose hashes without exporting container environments."""
    def run(*args):
        result = subprocess.run(["docker", *args], cwd=DIRECTORY, capture_output=True,
                                text=True, timeout=60, check=False)
        if result.returncode:
            raise RuntimeError("Shared Compose inventory failed")
        return result.stdout.strip()

    ids = run("ps", "-aq", "--no-trunc", "--filter",
              "label=com.docker.compose.project=" + PROJECT).splitlines()
    if len(ids) != len(SERVICES) or any(not re.fullmatch("[a-f0-9]{64}", i) for i in ids):
        raise RuntimeError("Unexpected shared container count")
    template = ('{{.Id}} {{.State.Status}} {{.State.StartedAt}} {{.RestartCount}} '
                '{{index .Config.Labels "com.docker.compose.service"}} '
                '{{index .Config.Labels "com.docker.compose.config-hash"}} '
                '{{index .Config.Labels "com.docker.compose.project.config_files"}}')
    inventory = {}
    base = str(DIRECTORY / "preview.compose.yaml")
    combined = base + "," + str(DIRECTORY / "api-update.compose.json")
    for line in run("inspect", "--type", "container", "--format", template, *ids).splitlines():
        cid, state, started, restarts, name, digest, files = line.split()
        if (name not in SERVICES or name in inventory or state != "running"
                or files not in (base, combined) or not re.fullmatch("[a-f0-9]{64}", digest)):
            raise RuntimeError("Unexpected shared service or source")
        output = run("compose", "--project-name", PROJECT, "-f", "preview.compose.yaml",
                     "-f", "api-update.compose.json", "config", "--hash", name).split()
        if output != [name, digest]:
            raise RuntimeError("Shared Compose configuration drift")
        inventory[name] = (cid, started, restarts, digest, files)
    if set(inventory) != SERVICES or {row[0] for row in inventory.values()} != set(ids):
        raise RuntimeError("Incomplete shared Compose inventory")
    return inventory


def prepare_shared(request, db):
    from agent.auth_local_executor import _prepare_images
    from agent.operation_lock import vps_operation_lock
    with vps_operation_lock():
        return _prepare_images(request, db, shared=True)
