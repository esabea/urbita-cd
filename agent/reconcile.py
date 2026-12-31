"""Reconcile journal only; never activate or roll back containers."""
import json
import sqlite3
from pathlib import Path
from agent.local_executor import deployment_lock, inspect_compose
from agent.deployment import plan
from agent.revisions import probe
from agent.migrations import require_no_migration
from agent.health import check
from agent.journal import require_single_transition

def reconcile(directory, journal, run_id, attempt):
    if not Path(journal).is_absolute() or not Path(journal).is_file():
        raise ValueError("Existing absolute journal required")
    with deployment_lock(Path(str(journal) + ".lock")):
        with sqlite3.connect(journal) as db:
            row = db.execute("SELECT phase,details FROM deployments WHERE run_id=? AND attempt=?", (run_id,attempt)).fetchone()
            if not row or row[0] not in ("activating","checking","rollback_pending","manual_recovery"):
                raise RuntimeError("No eligible interrupted deployment")
            details = json.loads(row[1])
            if details["backup"]["restore_tested"] is not True:
                raise RuntimeError("Verified restore required")
            candidate = details["candidate_image"]
            actual = plan(directory,candidate)
            image = actual["previous_image"]
            image_id = actual["previous_image_id"]
            if (image,image_id) == (candidate,details["candidate_image_id"]):
                terminal = "completed"
            elif (image,image_id) == (details["previous_image"],details["previous_image_id"]):
                terminal = "rolled_back"
            else:
                raise RuntimeError("Unexpected running release")
            expected = {"finance":image,"importer":image}
            if inspect_compose(directory)["images"] != expected:
                raise RuntimeError("Persisted release mismatch")
            current, previous, target = probe(directory,details,details)
            for revision in (previous,target,details["revision"]):
                require_no_migration(current,revision)
            details["reconciliation_health"] = check(directory,image,image_id)
            if plan(directory,candidate) != actual or inspect_compose(directory)["images"] != expected:
                raise RuntimeError("Release changed during reconciliation")
            current, previous, target = probe(directory,details,details)
            for revision in (previous,target,details["revision"]):
                require_no_migration(current,revision)
            require_single_transition(db.execute("UPDATE deployments SET phase=?,details=? WHERE run_id=? AND attempt=? AND phase=?", (terminal,json.dumps(details),run_id,attempt,row[0])))
            return terminal
