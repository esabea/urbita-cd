"""Read-only planning for single-container services; no activation."""
import re
import subprocess
from pathlib import Path

# Auth owns no schema migrations. Identity tables remain owned by API.
AUTH_IMAGE = re.compile(r"ghcr\.io/esabea/urbita-auth@sha256:[a-f0-9]{64}")

def plan_auth(directory: Path, candidate: str, *, project: str):
    if not directory.is_absolute() or not AUTH_IMAGE.fullmatch(candidate):
        raise ValueError("Invalid Auth directory or digest")
    if project not in ("urbita-auth", "urbita-auth-production", "urbita-internal"):
        raise ValueError("Unsupported Auth project")
    def run(*args):
        result = subprocess.run(["docker", *args], capture_output=True,
                                text=True, timeout=60, check=False)
        if result.returncode:
            raise RuntimeError("Auth inspection failed")
        return result.stdout.strip()
    service = "auth-internal" if project == "urbita-internal" else "auth"
    if project == "urbita-internal" and directory != Path("/opt/apps/urbita"):
        raise ValueError("Unexpected shared project directory")
    cid = run("ps", "-q", "--filter", "label=com.docker.compose.project=" + project,
              "--filter", "label=com.docker.compose.service=" + service)
    if not re.fullmatch(r"[a-f0-9]{12,64}", cid):
        raise ValueError("Expected exactly one running Auth container")
    if run("inspect", "--format", '{{index .Config.Labels "com.docker.compose.project.working_dir"}}', cid) != str(directory):
        raise ValueError("Unexpected Auth working directory")
    if run("inspect", "--format", "{{.State.Status}}", cid) != "running":
        raise ValueError("Auth is not running")
    if run("inspect", "--format", "{{if .State.Health}}{{.State.Health.Status}}{{end}}", cid) != "healthy":
        raise ValueError("Auth is not healthy")
    old = run("inspect", "--format", "{{.Config.Image}}", cid)
    image_id = run("inspect", "--format", "{{.Image}}", cid)
    if not AUTH_IMAGE.fullmatch(old) or not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
        raise ValueError("Auth image is not immutable")
    return {"service": "urbita-auth", "project": project, "previous_image": old,
            "previous_image_id": image_id, "candidate_image": candidate,
            "change_required": old != candidate, "execution_enabled": False,
            "migration_policy": "shared-api-schema-no-auth-migrations"}
