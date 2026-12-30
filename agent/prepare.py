"""Prepare Finance without changing running containers or database schema."""
from pathlib import Path
import re
import stat
from agent.deployment import plan
from agent.registry import verify_available
from agent.staging import prepare as stage
from agent.revisions import probe
from agent.backup import backup

def retain(directory, keep=10):
    files = [p for p in directory.iterdir()
             if re.fullmatch(r"finance-[1-9][0-9]*-[1-9][0-9]*\.dump", p.name)
             and stat.S_ISREG(p.lstat().st_mode)]
    files.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
    for path in files[keep:]:
        path.unlink()

def prepare(directory, request):
    image = request["image"]
    verify_available(image)
    deployment = plan(directory, image)
    staged = stage(deployment["previous_image"], image,
                   deployment["previous_image_id"], request["run_id"], request["attempt"])
    current, previous, candidate = probe(directory, deployment, staged)
    target = Path("/var/lib/urbita-cd/backups/finance")
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    archive = backup(target, "finance", "finance", request["run_id"], request["attempt"])
    if not archive["archive_checked"]:
        raise RuntimeError("Backup archive check failed")
    if plan(directory, image) != deployment:
        raise RuntimeError("Deployment changed during preparation")
    retain(target)
    return ("Prepare passed. No deployment performed.\n"
            + "Current: " + deployment["previous_image"] + "\n"
            + "Candidate: " + image + "\n"
            + "Rollback tag: " + staged["rollback_tag"] + "\n"
            + "Alembic live/previous/candidate: " + "/".join([current[0], previous[0], candidate[0]]) + "\n"
            + "Migration required or inconsistent: " + str(not current == previous == candidate) + "\n"
            + "Backup archive checked; restore not tested. SHA256: " + archive["sha256"])
