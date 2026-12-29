"""Explicit migration gate; not connected to the production request worker."""
import os
import re
import subprocess
from pathlib import Path
from agent.deployment import REFERENCE

def upgrade(directory: Path, candidate: str, *, approved_image: str,
            backup_verified: bool, backward_compatible: bool):
    """Require external review of backup and compatibility before any mutation."""
    if not directory.is_absolute() or not REFERENCE.fullmatch(candidate):
        raise ValueError("Invalid migration target")
    if approved_image != candidate or backup_verified is not True or backward_compatible is not True:
        raise ValueError("Migration approval, verified backup and compatibility required")
    secrets = directory / "secrets/migration.env"
    if not secrets.is_file() or not os.access(secrets, os.R_OK):
        raise ValueError("Migration credentials unavailable")
    compose = ["docker", "compose", "--project-name", "urbita-finance-production",
               "--env-file", ".env", "-f", "compose.yaml"]
    env = dict(os.environ, IMAGE=candidate)
    result = subprocess.run(
        compose + ["run", "--rm", "--no-deps", "--pull", "never",
                   "--env-from-file", "secrets/migration.env",
                   "finance", "alembic", "upgrade", "head"],
        cwd=directory, env=env, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, timeout=600, check=False)
    if result.returncode:
        raise RuntimeError("Migration failed; manual database reconciliation required")
