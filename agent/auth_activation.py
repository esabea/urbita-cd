"""Start a disposable Auth candidate; never replace a production container."""
import re
import subprocess
import time
from pathlib import Path
from agent.auth_probe import isolated_network_id
from agent.auth_compatibility import PROBE, parse_probe, require_compatible
from agent.auth_prepare_state import load_preparation
from agent.auth_rollback import rollback_fixture


def activate_fixture(state_db, run_id, attempt, *, network, env_file, secrets_directory, approved_image, observation_seconds=5, previous_fixture_id=None, phase_hook=lambda phase: None, operation_label=None):
    if not re.fullmatch(r'urbita-cd-auth-test-[a-f0-9]{16}', network):
        raise ValueError('Fixture network required')
    if not 0 <= observation_seconds <= 60:
        raise ValueError('Invalid observation interval')
    env_file, secrets_directory = Path(env_file), Path(secrets_directory)
    if not env_file.is_absolute() or not secrets_directory.is_absolute():
        raise ValueError('Absolute fixture paths required')
    record = load_preparation(state_db, run_id, attempt)
    if not record or record['status'] != 'fixture_validated' or record['activation_enabled'] is not False:
        raise ValueError('Validated fixture record required')
    if approved_image != record['deployment']['candidate_image']:
        raise ValueError('Candidate approval mismatch')
    image_id = record['staged']['candidate_image_id']
    if not re.fullmatch(r'sha256:[a-f0-9]{64}', image_id):
        raise ValueError('Invalid staged image ID')
    network_id = isolated_network_id(network)
    labels = []
    if operation_label is not None:
        expected = f'{network_id}:{run_id}:{attempt}'
        if operation_label != expected:
            raise ValueError('Operation label mismatch')
        labels = ['--label', 'urbita.cd.auth.operation=' + expected]
    def run(*args):
        result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=90)
        if result.returncode:
            raise RuntimeError('Auth fixture activation command failed')
        return result.stdout.strip()
    if run('image', 'inspect', '--format', '{{.Id}}', approved_image) != image_id:
        raise RuntimeError('Candidate image mismatch')
    # Replacement is restricted to a disposable, explicitly labelled fixture.
    if previous_fixture_id is not None:
        import json
        if not re.fullmatch(r'[a-f0-9]{64}', previous_fixture_id):
            raise ValueError('Invalid previous fixture ID')
        previous = json.loads(run('inspect', previous_fixture_id))[0]
        if (previous['Id'] != previous_fixture_id
                or previous['Config']['Labels'].get('urbita.cd.auth.fixture') != network_id
                or previous['Image'] != record['staged']['previous_image_id']
                or not previous['State']['Running']
                or {n['NetworkID'] for n in previous['NetworkSettings']['Networks'].values()} != {network_id}):
            raise RuntimeError('Previous container is not the prepared isolated fixture')
        phase_hook('stopping')
        run('stop', previous_fixture_id)
    try:
        phase_hook('starting')
        cid = run('run', '-d', '--pull', 'never', '--network', network_id, *labels, '--read-only', '--tmpfs', '/tmp', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--memory', '512m', '--cpus', '1', '--env-file', str(env_file), '--mount', f'type=bind,src={secrets_directory},dst=/run/secrets,readonly', '--env', 'PYTHONDONTWRITEBYTECODE=1', image_id)
        if not re.fullmatch(r'[a-f0-9]{64}', cid):
            raise RuntimeError('Invalid fixture container ID')
        try:
            phase_hook('observing')
            health = "import json,urllib.request; assert json.load(urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=3)) == {'status':'ok'}"
            for _ in range(30):
                try:
                    run('exec', cid, 'python', '-c', health)
                    break
                except RuntimeError:
                    time.sleep(1)
            else:
                raise RuntimeError('Auth HTTP readiness failed')
            before = run('inspect', '--format', '{{.Image}} {{.State.Status}} {{.RestartCount}} {{.State.StartedAt}}', cid)
            if not before.startswith(image_id + ' running 0 '):
                raise RuntimeError('Unexpected candidate state')
            require_compatible(record['compatibility'], parse_probe(run('exec', cid, 'python', '-c', PROBE)))
            time.sleep(observation_seconds)
            run('exec', cid, 'python', '-c', health)
            if run('inspect', '--format', '{{.Image}} {{.State.Status}} {{.RestartCount}} {{.State.StartedAt}}', cid) != before:
                raise RuntimeError('Candidate changed during observation')
            if isolated_network_id(network) != network_id:
                raise RuntimeError('Fixture network changed')
            return {'status': 'fixture_activation_validated', 'http_ready': True, 'database_ready': True, 'identity_preserved': True, 'production_activation_enabled': False, 'fixture_replaced': previous_fixture_id is not None}
        finally:
            phase_hook('cleaning')
            run('rm', '-fv', cid)
    except Exception:
        if previous_fixture_id is not None and operation_label is None:
            try:
                rollback_fixture(state_db, run_id, attempt, network=network,
                                 previous_fixture_id=previous_fixture_id,
                                 approved_image=record['deployment']['previous_image'])
            except Exception as recovery_error:
                raise RuntimeError('Auth activation failed and rollback could not be validated') from recovery_error
        raise
