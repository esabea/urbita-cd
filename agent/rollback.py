"""Application rollback only; never downgrade or restore a database automatically."""
from agent.activation import activate
from agent.health import check
from agent.migrations import require_no_migration
from agent.deployment import REFERENCE

def rollback(directory, previous, previous_id, *, database_revision,
             compatible_revision, migration_uncertain=False):
    if migration_uncertain is not False:
        raise RuntimeError("Database state uncertain; manual recovery required")
    require_no_migration(database_revision, compatible_revision)
    if not REFERENCE.fullmatch(previous):
        raise ValueError("Previous immutable image required")
    # activate verifies local image identity before stopping any service.
    activate(directory, previous, previous_id, approved_image=previous)
    return check(directory, previous, previous_id)
