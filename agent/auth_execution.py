"""Journalled isolated Auth replacement, with explicit recovery on interruption."""
from pathlib import Path
from agent.auth_operation_state import claim, transition, load_operation
from agent.auth_prepare_state import load_preparation
from agent.auth_probe import isolated_network_id
from agent.auth_activation import activate_fixture
from agent.auth_rollback import rollback_fixture
from agent.auth_candidates import discover_candidates


def execute_fixture(state_db, run_id, attempt, *, network, previous_fixture_id, approved_image, env_file, secrets_directory):
    from agent.operation_lock import deployment_lock
    with deployment_lock(Path(str(state_db) + '.lock')):
        record = load_preparation(state_db, run_id, attempt)
        if not record or record['deployment']['candidate_image'] != approved_image:
            raise ValueError('Prepared candidate approval required')
        nid = isolated_network_id(network)
        claim(state_db, run_id, attempt, network_id=nid, previous_id=previous_fixture_id,
              candidate_image_id=record['staged']['candidate_image_id'])
        phase = 'planned'
        def advance(target):
            nonlocal phase
            transition(state_db, run_id, attempt, phase, target)
            phase = target
        try:
            result = activate_fixture(state_db, run_id, attempt, network=network,
                                      previous_fixture_id=previous_fixture_id, approved_image=approved_image,
                                      env_file=env_file, secrets_directory=secrets_directory, phase_hook=advance, operation_label=f'{nid}:{run_id}:{attempt}')
        except Exception:
            if phase == 'planned':
                advance('blocked')
                raise
            advance('recovering')
            try:
                identity = load_operation(state_db, run_id, attempt)['identity']
                if isolated_network_id(network) != identity['network_id'] or discover_candidates(identity, run_id, attempt):
                    raise RuntimeError('Unresolved candidate; manual recovery required')
                rollback_fixture(state_db, run_id, attempt, network=network,
                                 previous_fixture_id=previous_fixture_id,
                                 approved_image=record['deployment']['previous_image'])
            except Exception:
                transition(state_db, run_id, attempt, 'recovering', 'blocked')
                raise
            transition(state_db, run_id, attempt, 'recovering', 'recovered')
            raise
        advance('validated')
        return result
