import os, subprocess, tempfile, uuid, unittest
from pathlib import Path
from unittest.mock import patch
from agent.auth_operation_state import claim, transition, load_operation
from agent.auth_reconcile import reconcile_fixture

@unittest.skipUnless(os.getenv('CD_REAL_RECONCILE') == '1', 'opt-in Docker test')
class RealReconcile(unittest.TestCase):
    def test_real_cleanup_under_posix_lock(self):
        def docker(*args):
            return subprocess.check_output(['docker', *args], text=True, timeout=60).strip()
        suffix = uuid.uuid4().hex[:16]
        network = 'urbita-cd-auth-test-' + suffix
        nid = docker('network', 'create', '--internal', network)
        self.addCleanup(docker, 'network', 'rm', nid)
        image = docker('image', 'inspect', '--format', '{{.Id}}', os.environ['CANDIDATE_IMAGE'])
        previous = docker('run', '-d', '--pull', 'never', '--network', nid, '--entrypoint', 'python', image, '-c', 'import time; time.sleep(600)')
        self.addCleanup(docker, 'rm', '-fv', previous)
        docker('stop', previous)
        candidate = docker('run', '-d', '--pull', 'never', '--network', nid, '--label', f'urbita.cd.auth.operation={nid}:1:1', '--entrypoint', 'python', image, '-c', 'import time; time.sleep(600)')
        self.addCleanup(lambda: subprocess.run(['docker','rm','-fv',candidate], capture_output=True, timeout=30))
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/'journal.db'
            claim(db, 1, 1, network_id=nid, previous_id=previous, candidate_image_id=image)
            transition(db, 1, 1, 'planned', 'stopping')
            transition(db, 1, 1, 'stopping', 'starting')
            record = {'staged': {'candidate_image_id': image}, 'deployment': {'previous_image': 'fixture'}}
            def recover(*args, **kwargs):
                self.assertEqual(docker('ps','-aq','--no-trunc','--filter','id='+candidate), '')
                docker('start', previous)
            with patch('agent.auth_reconcile.load_preparation', return_value=record), patch('agent.auth_reconcile.rollback_fixture', side_effect=recover):
                self.assertEqual(reconcile_fixture(db, 1, 1, network=network), 'recovered')
            self.assertEqual(load_operation(db,1,1)['phase'], 'recovered')
            self.assertEqual(docker('inspect','--format','{{.State.Status}}',previous),'running')
