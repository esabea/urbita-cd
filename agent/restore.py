"""Restore a Finance archive in a disposable, disconnected PostgreSQL container."""
import hashlib
import re
import secrets
import logging
import sys

LOG = logging.getLogger("urbita-cd")
import subprocess
import time
from pathlib import Path
from agent.database_targets import FINANCE

FIXTURE = """
CREATE TABLE public.users (id uuid PRIMARY KEY);
INSERT INTO public.users
SELECT owner_id FROM finance.finance_connections WHERE owner_id IS NOT NULL
UNION SELECT owner_id FROM finance.finance_accounts WHERE owner_id IS NOT NULL
UNION SELECT owner_id FROM finance.finance_source_state WHERE owner_id IS NOT NULL;
"""
VALIDATE = """
SELECT count(*) FROM finance.alembic_version;
SELECT version_num FROM finance.alembic_version;
SELECT count(*) FROM pg_constraint
WHERE connamespace = 'finance'::regnamespace AND NOT convalidated;
SELECT count(*) FROM pg_constraint
WHERE connamespace = 'finance'::regnamespace AND contype = 'f'
AND confrelid = 'public.users'::regclass;
SELECT count(*) FROM finance.finance_connections;
SELECT count(*) FROM finance.finance_accounts;
SELECT count(*) FROM finance.finance_transactions;
SELECT count(*) FROM finance.finance_source_state;
"""

def run(args, **kwargs):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=kwargs.pop("timeout", 120), **kwargs).stdout

def restore(archive, revision):
    if not archive["archive_checked"] or not re.fullmatch(r"[A-Za-z0-9_]{1,128}", revision):
        raise ValueError("Invalid restore inputs")
    path = Path(archive["path"])
    image = run(["docker", "inspect", "--format", "{{.Image}}", FINANCE.container]).decode().strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise RuntimeError("Invalid PostgreSQL image ID")
    name = "urbita-cd-restore-" + secrets.token_hex(16)
    base = ["docker", "exec", "-i", name]
    psql = base + ["psql", "-X", "-At", "-v", "ON_ERROR_STOP=1", "-U", "restore_admin", "-d", "restore_test"]
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != archive["sha256"]:
            raise RuntimeError("Backup checksum mismatch")
        try:
            run(["docker", "run", "-d", "--pull", "never", "--name", name,
                 "--network", "none", "--memory", "512m", "--cpus", "1",
                 "-e", "POSTGRES_USER=restore_admin", "-e", "POSTGRES_DB=restore_test",
                 "-e", "POSTGRES_HOST_AUTH_METHOD=trust", image])
            for _ in range(60):
                try:
                    run(base + ["pg_isready", "-h", "127.0.0.1", "-U", "restore_admin", "-d", "restore_test"], timeout=5)
                    break
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    time.sleep(2)
            else:
                raise RuntimeError("Restore database not ready")
            def section(part):
                stream.seek(0)
                run(base + ["pg_restore", "-U", "restore_admin", "-d", "restore_test",
                            "--no-owner", "--no-privileges", "--exit-on-error", "--section=" + part],
                    stdin=stream, timeout=1800)
            section("pre-data")
            section("data")
            run(psql, input=FIXTURE.encode())
            section("post-data")
            lines = run(psql, input=VALIDATE.encode()).decode().splitlines()
            if len(lines) != 8 or lines[:4] != ["1", revision, "0", "3"] or not all(x.isdecimal() for x in lines[4:]):
                raise RuntimeError("Restored database validation failed")
        finally:
            failed = sys.exc_info()[0] is not None
            try:
                run(["docker", "rm", "-fv", name])
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                LOG.error("Restore container cleanup failed: %s", name)
                if not failed:
                    raise RuntimeError("Restore container cleanup failed") from None
    return True
