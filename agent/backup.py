"""Local Finance database backup; explicit configuration, no automatic restore."""
from agent.database_targets import FINANCE
import hashlib
import os
import subprocess
import tempfile
from pathlib import Path

def backup(directory: Path, service: str, database: str, run_id: int, attempt: int):
    if not directory.is_absolute() or not directory.is_dir():
        raise ValueError("Existing absolute backup directory required")
    if directory.stat().st_mode & 0o077:
        raise ValueError("Backup directory must be private")
    if service != "finance" or database != FINANCE.database:
        raise ValueError("Only the verified Finance database is permitted")
    if any(type(n) is not int or n <= 0 for n in (run_id, attempt)):
        raise ValueError("Invalid request identity")
    target = directory / f"finance-{run_id}-{attempt}.dump"
    if target.exists():
        raise FileExistsError("Backup already exists")
    postgres = ["docker", "exec", "-i", FINANCE.container]
    fd, temporary = tempfile.mkstemp(prefix=".finance-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            subprocess.run(postgres + ["pg_dump", "--no-password", "--format=custom", "-U", FINANCE.user, f"--schema={FINANCE.schema}", "--strict-names", "--dbname", FINANCE.database], stdout=stream,
                           stderr=subprocess.DEVNULL, timeout=1800, check=True)
            stream.flush()
            os.fsync(stream.fileno())
        with open(temporary, "rb") as stream:
            subprocess.run(postgres + ["pg_restore", "--list"], stdin=stream,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=120, check=True)
        with open(temporary, "rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        os.link(temporary, target)
        return {"path": str(target), "sha256": digest, "archive_checked": True,
                "restore_tested": False}
    finally:
        os.unlink(temporary)
