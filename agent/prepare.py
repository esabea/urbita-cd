"""Prepare Finance without changing running containers or database schema."""
from pathlib import Path
from agent.database_targets import FINANCE
import logging

LOG = logging.getLogger('urbita-cd')
import re
import stat
from agent.deployment import plan
from agent.registry import verify_available
from agent.staging import prepare as stage
from agent.revisions import probe
from agent.backup import backup
from agent.restore import restore

def retain(directory, keep=10):
    files = [p for p in directory.iterdir()
             if re.fullmatch(r"finance-[1-9][0-9]*-[1-9][0-9]*\.dump", p.name)
             and stat.S_ISREG(p.lstat().st_mode)]
    files.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
    for path in files[keep:]:
        path.unlink()

def prepare(directory, request, *, state_db=None):
    image = request["image"]
    LOG.info("Prepare phase: registry")
    verify_available(image)
    LOG.info("Prepare phase: plan")
    deployment = plan(directory, image)
    LOG.info("Prepare phase: staging")
    staged = stage(deployment["previous_image"], image,
                   deployment["previous_image_id"], request["run_id"], request["attempt"])
    LOG.info("Prepare phase: revisions")
    current, previous, candidate = probe(directory, deployment, staged)
    LOG.info("Prepare phase: backup directory")
    target = Path("/var/lib/urbita-cd-executor/backups/finance")
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    LOG.info("Prepare phase: backup")
    archive = backup(target, "finance", FINANCE.database, request["run_id"], request["attempt"])
    if not archive["archive_checked"]:
        raise RuntimeError("Backup archive check failed")
    LOG.info("Prepare phase: isolated restore")
    archive["restore_tested"] = restore(archive, current[0])
    if archive["restore_tested"] is not True:
        raise RuntimeError("Backup restore validation failed")
    if plan(directory, image) != deployment:
        raise RuntimeError("Deployment changed during preparation")
    LOG.info("Prepare phase: retention")
    retain(target)
    result = ("Prepare passed. No deployment performed.\n"
            + "Current: " + deployment["previous_image"] + "\n"
            + "Candidate: " + image + "\n"
            + "Rollback tag: " + staged["rollback_tag"] + "\n"
            + "Alembic live/previous/candidate: " + "/".join([current[0], previous[0], candidate[0]]) + "\n"
            + "Migration required or inconsistent: " + str(not current == previous == candidate) + "\n"
            + f"Backup target: {FINANCE.database}.{FINANCE.schema}\n"
            + "Backup archive checked; isolated restore passed. SHA256: " + archive["sha256"])
    if state_db is not None:
        from agent.activation_policy import register
        from agent.migrations import require_no_migration
        revision = None
        if current == previous == candidate:
            revision = require_no_migration(current, candidate)
        register(state_db, request, result, deployment, staged, revision)
    return result
