"""Local orchestration pilot. Queue remains dry-run only."""
import json
import sqlite3
from pathlib import Path
from agent.deployment import plan
from agent.registry import verify_available
from agent.staging import prepare
from agent.backup import backup
from agent.restore import restore
from agent.migrations import require_no_migration
from agent.activation import activate
from agent.health import check
from agent.rollback import rollback
from agent.revisions import probe
from agent.local_executor import deployment_lock

def execute(directory, candidate, run_id, attempt, *, journal, approved_image,
            backup_directory, pg_service, pg_database, revision_probe=probe, before_activate=None):
    """revision_probe must independently read live DB and image heads.
    Returns (database revisions, previous heads, candidate heads).
    No schema changes are allowed in this pilot.
    """
    if approved_image != candidate:
        raise ValueError("Explicit candidate approval required")
    if not Path(journal).is_absolute():
        raise ValueError("Absolute journal path required")
    if any(type(n) is not int or n <= 0 for n in (run_id, attempt)):
        raise ValueError("Invalid request identity")
    with deployment_lock(Path(str(journal)+".lock")):
        with sqlite3.connect(journal) as db:
            db.execute("CREATE TABLE IF NOT EXISTS deployments (run_id INTEGER, attempt INTEGER, phase TEXT, details TEXT, PRIMARY KEY(run_id,attempt))")
            # The journal lock proves no other orchestrator is still preparing.
            # Only phases preceding activation can be reconciled automatically.
            db.execute("UPDATE deployments SET phase='preparation_failed' WHERE phase IN ('planning','preparing','backup','restoring','restore_verified')")
            db.commit()
            if db.execute("SELECT 1 FROM deployments WHERE phase NOT IN ('completed','rolled_back','no_change','preparation_failed')").fetchone():
                raise RuntimeError("Unresolved deployment; manual reconciliation required")
            db.execute("INSERT INTO deployments VALUES (?,?,'planning','{}')",(run_id,attempt))
        details = {}
        def phase(name):
            with sqlite3.connect(journal) as db:
                db.execute("UPDATE deployments SET phase=?,details=? WHERE run_id=? AND attempt=?",
                           (name,json.dumps(details),run_id,attempt))
        try:
            verify_available(candidate)
            deployment = plan(directory,candidate)
            details.update(deployment)
            if not deployment["change_required"]:
                phase("no_change")
                return "no_change"
            phase("preparing")
            staged = prepare(deployment["previous_image"],candidate,deployment["previous_image_id"],run_id,attempt)
            details.update(staged)
            current, previous, target = revision_probe(directory,deployment,staged)
            require_no_migration(current,previous)
            require_no_migration(current,target)
            details["revision"] = current
            phase("backup")
            details["backup"] = backup(backup_directory,pg_service,pg_database,run_id,attempt)
            if details["backup"].get("archive_checked") is not True:
                raise RuntimeError("Backup archive check failed")
            phase("restoring")
            details["backup"]["restore_tested"] = restore(details["backup"], current[0])
            if details["backup"]["restore_tested"] is not True:
                raise RuntimeError("Backup restore validation failed")
            phase("restore_verified")
            if plan(directory,candidate) != deployment:
                raise RuntimeError("Deployment changed during preparation")
            current, previous, target = revision_probe(directory,deployment,staged)
            require_no_migration(current,previous)
            require_no_migration(current,target)
            if current != details["revision"]:
                raise RuntimeError("Database revision changed during preparation")
            if before_activate is not None:
                before_activate(details)
        except Exception:
            phase("preparation_failed")
            raise
        phase("activating")
        try:
            activate(directory,candidate,staged["candidate_image_id"],approved_image=approved_image)
            phase("checking")
            details["health"] = check(directory,candidate,staged["candidate_image_id"])
        except Exception:
            phase("rollback_pending")
            try:
                current, previous, target = revision_probe(directory,deployment,staged)
                require_no_migration(current,details["revision"])
                details["rollback_health"] = rollback(directory,deployment["previous_image"],deployment["previous_image_id"],database_revision=current,compatible_revision=previous)
            except Exception:
                phase("manual_recovery")
                raise
            phase("rolled_back")
            return "rolled_back"
        phase("completed")
        return "completed"
