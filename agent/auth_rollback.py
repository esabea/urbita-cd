"""Recover an explicitly isolated Auth fixture without database restoration."""
import json
import re
import subprocess
import time
from agent.auth_probe import isolated_network_id
from agent.auth_prepare_state import load_preparation
from agent.auth_compatibility import PROBE, parse_probe, require_compatible


def rollback_fixture(state_db, run_id, attempt, *, network, previous_fixture_id, approved_image):
    if not re.fullmatch(r'urbita-cd-auth-test-[a-f0-9]{16}', network) or not re.fullmatch(r'[a-f0-9]{64}', previous_fixture_id):
        raise ValueError('Isolated fixture required')
    record = load_preparation(state_db, run_id, attempt)
    if not record or record['status'] != 'fixture_validated' or record['activation_enabled'] is not False:
        raise ValueError('Validated fixture record required')
    staged = record['staged']
    if approved_image != record['deployment']['previous_image']:
        raise ValueError('Rollback approval mismatch')
    nid = isolated_network_id(network)
    def run(*args):
        result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=90)
        if result.returncode:
            raise RuntimeError('Auth fixture rollback command failed')
        return result.stdout.strip()
    def inspect():
        p = json.loads(run('inspect', previous_fixture_id))[0]
        if (p['Id'] != previous_fixture_id or p['Image'] != staged['previous_image_id']
                or (p['Config'].get('Labels') or {}).get('urbita.cd.auth.fixture') != nid
                or {n['NetworkID'] for n in p['NetworkSettings']['Networks'].values()} != {nid}):
            raise RuntimeError('Rollback fixture identity mismatch')
        return p
    if run('image','inspect','--format','{{.Id}}',staged['rollback_tag']) != staged['previous_image_id']:
        raise RuntimeError('Rollback tag mismatch')
    previous = inspect()
    if previous['State']['Status'] not in ('running','exited'):
        raise RuntimeError('Unexpected rollback fixture state')
    if isolated_network_id(network) != nid:
        raise RuntimeError('Fixture network changed')
    if not previous['State']['Running']:
        run('start',previous_fixture_id)
    health = "import json,urllib.request; assert json.load(urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=3)) == {'status':'ok'}"
    for _ in range(30):
        try:
            run('exec',previous_fixture_id,'python','-c',health)
            break
        except RuntimeError:
            time.sleep(1)
    else:
        raise RuntimeError('Rollback HTTP readiness failed')
    require_compatible(record['compatibility'],parse_probe(run('exec',previous_fixture_id,'python','-c',PROBE)))
    if not inspect()['State']['Running'] or isolated_network_id(network) != nid:
        raise RuntimeError('Rollback fixture changed')
    return dict(status='fixture_rollback_validated', database_restored=False, production_rollback_enabled=False)
