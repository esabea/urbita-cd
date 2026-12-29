"""Local activation primitive; deliberately not wired to the queue."""
import os
import json
import tempfile
import re
import subprocess
from pathlib import Path
from agent.deployment import REFERENCE

def activate(directory: Path, image: str, image_id: str, *, approved_image: str):
    if not directory.is_absolute() or not REFERENCE.fullmatch(image):
        raise ValueError("Invalid activation target")
    if approved_image != image or not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
        raise ValueError("Explicit approval and staged image ID required")
    env = dict(os.environ, IMAGE=image)
    compose = ["docker", "compose", "--project-name", "urbita-finance",
               "--profile", "prepared", "--env-file", ".env", "-f", "compose.yaml"]
    def run(args, timeout=60):
        result = subprocess.run(args, cwd=directory, env=env, capture_output=True,
                                text=True, timeout=timeout, check=False)
        if result.returncode:
            raise RuntimeError("Finance activation command failed")
        return result.stdout.strip()
    if run(["docker", "image", "inspect", "--format", "{{.Id}}", image]) != image_id:
        raise RuntimeError("Staged image identity mismatch")
    # Persist the image override so future Compose operations retain the release.
    override = directory / "cd-image.compose.yaml"
    fd, temporary = tempfile.mkstemp(prefix=".cd-image-", dir=directory)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump({"services": {s: {"image": image} for s in ("finance", "importer")}}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        compose += ["-f", temporary]
        run(compose + ["config", "--quiet"])
        os.replace(temporary, override)
        compose[-1] = str(override)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    # Stop importer first so it cannot work against a transitioning API.
    run(compose + ["stop", "importer"], timeout=180)
    run(compose + ["up", "-d", "--no-deps", "--no-build", "--pull", "never",
                   "--wait", "--wait-timeout", "180", "finance"], timeout=240)
    run(compose + ["up", "-d", "--no-deps", "--no-build", "--pull", "never",
                   "--wait", "--wait-timeout", "180", "importer"], timeout=240)
    for service in ("finance", "importer"):
        cid = run(compose + ["ps", "-q", service])
        if not re.fullmatch(r"[a-f0-9]{12,64}", cid):
            raise RuntimeError("Expected one running container")
        if run(["docker", "inspect", "--format", "{{.Image}}", cid]) != image_id:
            raise RuntimeError("Activated image identity mismatch")
        if run(["docker", "inspect", "--format", "{{.State.Status}}", cid]) != "running":
            raise RuntimeError("Activated container not running")
