"""Read-only deployment planning. Execution intentionally not enabled."""
import re
import subprocess
import json
import os
from pathlib import Path
from agent.preflight import inspect

REFERENCE = re.compile(r"ghcr\.io/esabea/urbita-finance@sha256:[a-f0-9]{64}")

def plan(directory: Path, candidate: str):
    inspect(directory, candidate)
    def run(args):
        result = subprocess.run(args, capture_output=True,
                                text=True, timeout=60, check=False)
        if result.returncode:
            raise RuntimeError("Deployment inspection failed")
        return result.stdout.strip()
    previous = set()
    image_ids = set()
    for service in ("finance", "importer"):
        cid = run(["docker", "ps", "-q", "--filter", "label=com.docker.compose.project=urbita-finance", "--filter", "label=com.docker.compose.service=" + service])
        if not re.fullmatch(r"[a-f0-9]{12,64}", cid):
            raise ValueError("Expected one container per service")
        reference = run(["docker", "inspect", "--format", "{{.Config.Image}}", cid])
        image_id = run(["docker", "inspect", "--format", "{{.Image}}", cid])
        if not REFERENCE.fullmatch(reference) or not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
            raise ValueError("Current image is not pinned to an immutable digest")
        previous.add(reference)
        image_ids.add(image_id)
    if len(previous) != 1 or len(image_ids) != 1:
        raise ValueError("Finance and importer have inconsistent images")
    old = previous.pop()
    return {"service": "urbita-finance", "previous_image": old,
            "previous_image_id": image_ids.pop(), "candidate_image": candidate,
            "change_required": old != candidate, "execution_enabled": False,
            "migration_policy": "manual-review-required"}
