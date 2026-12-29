"""Explicit local image preparation; not wired into the request worker."""
import re
import subprocess
from agent.deployment import REFERENCE

def prepare(previous, candidate, previous_id, run_id, attempt):
    for image in (previous, candidate):
        if not REFERENCE.fullmatch(image):
            raise ValueError("Immutable Finance reference required")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", previous_id):
        raise ValueError("Invalid previous image ID")
    if any(type(n) is not int or n <= 0 for n in (run_id, attempt)):
        raise ValueError("Invalid request identity")
    tag = f"urbita-cd-rollback/finance:{run_id}-{attempt}"
    def run(args):
        result = subprocess.run(["docker", *args], capture_output=True,
                                text=True, timeout=600, check=False)
        if result.returncode:
            raise RuntimeError("Image preparation failed")
        return result.stdout.strip()
    if run(["image", "inspect", "--format", "{{.Id}}", previous]) != previous_id:
        raise RuntimeError("Previous image changed since planning")
    # Keep a local reference before downloading anything. Never prune images.
    run(["image", "tag", previous_id, tag])
    if run(["image", "inspect", "--format", "{{.Id}}", tag]) != previous_id:
        raise RuntimeError("Rollback reference verification failed")
    run(["pull", candidate])
    candidate_id = run(["image", "inspect", "--format", "{{.Id}}", candidate])
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", candidate_id):
        raise RuntimeError("Invalid downloaded image ID")
    return {"rollback_tag": tag, "previous_image_id": previous_id,
            "candidate_image_id": candidate_id}
