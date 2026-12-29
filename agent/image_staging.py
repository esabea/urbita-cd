"""Local image staging primitives. Not connected to the queue worker."""
import re
import subprocess
from agent.deployment import REFERENCE

def prepare_images(previous, previous_id, candidate):
    if not all(isinstance(ref, str) and REFERENCE.fullmatch(ref)
               for ref in (previous, candidate)):
        raise ValueError("Immutable Finance references required")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", previous_id):
        raise ValueError("Invalid previous image ID")

    def run(args, timeout=60):
        result = subprocess.run(["docker", *args], capture_output=True,
                                text=True, timeout=timeout, check=False)
        if result.returncode:
            raise RuntimeError("Image preparation failed: " + args[0])
        return result.stdout.strip()

    if run(["image", "inspect", "--format", "{{.Id}}", previous]) != previous_id:
        raise RuntimeError("Previous digest does not match running image")
    # A local tag aids recovery; it does not protect against prune -a.
    rollback_tag = "urbita-finance-rollback:" + previous_id.split(":")[1]
    run(["image", "tag", previous_id, rollback_tag])
    if run(["image", "inspect", "--format", "{{.Id}}", rollback_tag]) != previous_id:
        raise RuntimeError("Rollback tag verification failed")
    run(["pull", candidate], timeout=900)
    candidate_id = run(["image", "inspect", "--format", "{{.Id}}", candidate])
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", candidate_id):
        raise RuntimeError("Candidate image ID unavailable")
    return {"rollback_tag": rollback_tag, "previous_image_id": previous_id,
            "candidate_image_id": candidate_id}
