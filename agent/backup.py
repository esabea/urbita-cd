"""Local Finance database backup; explicit configuration, no automatic restore."""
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
    if not service or not database or any(c in service + database for c in "\r\n\x00"):
        raise ValueError("Explicit PostgreSQL service and database required")
    if any(type(n) is not int or n <= 0 for n in (run_id, attempt)):
        raise ValueError("Invalid request identity")
    target = directory / f"finance-{run_id}-{attempt}.dump"
    if target.exists():
        raise FileExistsError("Backup already exists")
    # Use a dedicated libpq service and password file; never pass credentials in argv.
    env = dict(os.environ, PGSERVICE=service)
    fd, temporary = tempfile.mkstemp(prefix=".finance-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            subprocess.run(["pg_dump", "--no-password", "--format=custom",
                            "--dbname", database], env=env, stdout=stream,
                           stderr=subprocess.DEVNULL, timeout=1800, check=True)
            stream.flush()
            os.fsync(stream.fileno())
        subprocess.run(["pg_restore", "--list", temporary],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=120, check=True)
        with open(temporary, "rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        os.link(temporary, target)
        return {"path": str(target), "sha256": digest, "archive_checked": True,
                "restore_tested": False}
    finally:
        os.unlink(temporary)
