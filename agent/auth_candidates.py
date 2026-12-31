"""Read-only discovery of operation-owned isolated candidate containers."""
import json
import re
import subprocess


def discover_candidates(identity, run_id, attempt):
    nid = identity['network_id']
    if not re.fullmatch(r'[a-f0-9]{64}', nid) or any(type(n) is not int or n <= 0 for n in (run_id, attempt)):
        raise ValueError('Invalid operation identity')
    label = f'{nid}:{run_id}:{attempt}'
    def run(*args):
        result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=30, check=True)
        return result.stdout.strip()
    ids = run('ps', '-aq', '--no-trunc', '--filter', 'label=urbita.cd.auth.operation='+label).splitlines()
    if len(ids) > 1:
        raise RuntimeError('Multiple operation candidates')
    for cid in ids:
        if not re.fullmatch(r'[a-f0-9]{64}', cid) or cid == identity['previous_id']:
            raise RuntimeError('Invalid candidate container')
        records = json.loads(run('inspect', cid))
        if len(records) != 1:
            raise RuntimeError('Ambiguous candidate inspection')
        p = records[0]
        if (p['Id'] != cid or p['Image'] != identity['candidate_image_id']
                or (p['Config'].get('Labels') or {}).get('urbita.cd.auth.operation') != label
                or {n['NetworkID'] for n in p['NetworkSettings']['Networks'].values()} != {nid}):
            raise RuntimeError('Candidate identity mismatch')
    return ids
