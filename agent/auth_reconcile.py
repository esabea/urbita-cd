"""Conservative reconciliation of interrupted isolated Auth operations."""
from pathlib import Path
import subprocess
import re
from agent.auth_candidates import discover_candidates
from agent.auth_operation_state import load_operation, transition
from agent.auth_prepare_state import load_preparation
from agent.auth_probe import isolated_network_id
from agent.auth_rollback import rollback_fixture


def reconcile_fixture(state_db, run_id, attempt, *, network):
    if not re.fullmatch(r'urbita-cd-auth-test-[a-f0-9]{16}', network):
        raise ValueError('Fixture network required')
    from agent.operation_lock import deployment_lock
    with deployment_lock(Path(str(state_db) + '.lock')):
        operation = load_operation(state_db, run_id, attempt)
        record = load_preparation(state_db, run_id, attempt)
        if not operation or not record:
            raise RuntimeError('Missing operation evidence')
        phase = operation['phase']
        identity = operation['identity']
        if phase not in ('planned', 'stopping', 'starting', 'observing', 'cleaning', 'recovering'):
            raise RuntimeError('Operation not eligible for reconciliation')
        if isolated_network_id(network) != identity['network_id'] or record['staged']['candidate_image_id'] != identity['candidate_image_id']:
            raise RuntimeError('Operation identity mismatch')
        if phase == 'planned':
            transition(state_db, run_id, attempt, phase, 'blocked')
            return 'blocked'
        if phase != 'recovering':
            transition(state_db, run_id, attempt, phase, 'recovering')
        try:
            candidates = discover_candidates(identity, run_id, attempt)
            if isolated_network_id(network) != identity['network_id']:
                raise RuntimeError('Fixture network changed')
            for cid in candidates:
                if discover_candidates(identity, run_id, attempt) != [cid]:
                    raise RuntimeError('Candidate changed during recovery')
                subprocess.run(['docker', 'rm', '-fv', cid], capture_output=True, timeout=90, check=True)
            if discover_candidates(identity, run_id, attempt):
                raise RuntimeError('Candidate remains after cleanup')
        except Exception:
            transition(state_db, run_id, attempt, 'recovering', 'blocked')
            raise
        try:
            rollback_fixture(state_db, run_id, attempt, network=network,
                             previous_fixture_id=identity['previous_id'],
                             approved_image=record['deployment']['previous_image'])
        except Exception:
            transition(state_db, run_id, attempt, 'recovering', 'blocked')
            raise
        transition(state_db, run_id, attempt, 'recovering', 'recovered')
        return 'recovered'
