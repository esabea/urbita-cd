"""Explicit migration gate; not connected to the production request worker."""
import os
import json
import tempfile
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
    if not (directory / "migration.compose.yaml").is_file():
        raise ValueError("Migration Compose file unavailable")
    compose = ["docker", "compose", "--project-name", "urbita-finance-migration",
               "-f", "migration.compose.yaml"]
    with tempfile.TemporaryDirectory(prefix="urbita-migration-") as root:
        override = Path(root) / "image.json"
        override.write_text(json.dumps({"services": {"migration": {"image": candidate}}}))
        result = subprocess.run(
            compose + ["-f", str(override), "run", "--rm", "--no-deps", "--pull", "never",
                       "migration", "alembic", "upgrade", "head"],
            cwd=directory, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=600, check=False)
    if result.returncode:
        raise RuntimeError("Migration failed; manual database reconciliation required")


def require_no_migration(current, target):
    """Compare structured revision IDs; reject unknown or divergent schemas."""
    for revisions in (current, target):
        if not isinstance(revisions, (list, tuple)) or len(revisions) != 1:
            raise ValueError("Exactly one known Alembic revision required")
        if not isinstance(revisions[0], str) or not re.fullmatch(r"[A-Za-z0-9_]{1,128}", revisions[0]):
            raise ValueError("Invalid Alembic revision")
    if current[0] != target[0]:
        raise RuntimeError("Schema change requires explicit migration review")
    return current[0]
