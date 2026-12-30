import json
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.auth_activation import activate_fixture


class AuthActivationTests(unittest.TestCase):
    def setUp(self):
        self.network = 'urbita-cd-auth-test-' + 'a'*16
        self.nid = 'b'*64
        self.image = 'sha256:' + 'c'*64
        self.old = 'sha256:' + 'd'*64
        self.cid = 'e'*64
        self.record = dict(status='fixture_validated', activation_enabled=False, deployment=dict(candidate_image='approved'), staged=dict(candidate_image_id=self.image, previous_image_id=self.old), compatibility={})
        self.kw = dict(network=self.network, env_file=Path('env').resolve(), secrets_directory=Path('keys').resolve(), approved_image='approved', observation_seconds=0)
        self.calls = []
        for name, value in [('load_preparation',self.record),('isolated_network_id',self.nid),('parse_probe',{}),('require_compatible',None),('time.sleep',None)]:
            p=patch('agent.auth_activation.'+name,return_value=value); p.start(); self.addCleanup(p.stop)
        p=patch('agent.auth_activation.subprocess.run',side_effect=self.docker); self.mock=p.start(); self.addCleanup(p.stop)
        self.failure=None
    def docker(self,args,**kw):
        from types import SimpleNamespace
        a=args[1:]; self.calls.append(a)
        if a[0]==self.failure: return SimpleNamespace(returncode=1,stdout='')
        if a[0]=='image': out=self.image
        elif a[0]=='run': out=self.cid
        elif a[0]=='inspect' and a[1]=='--format': out=self.image+' running 0 started'
        elif a[0]=='inspect': out=json.dumps([dict(Id='f'*64,Config=dict(Labels={}),Image=self.old,State=dict(Running=True),NetworkSettings=dict(Networks={}))])
        else: out=''
        return SimpleNamespace(returncode=0,stdout=out)
    def activate(self,**changes):
        return activate_fixture('state.db',1,1,**dict(self.kw,**changes))
    def test_rejects_nonfixture_network(self):
        with self.assertRaises(ValueError): self.activate(network='production')
        self.mock.assert_not_called()
    def test_rejects_unapproved_image(self):
        with self.assertRaises(ValueError): self.activate(approved_image='other')
        self.mock.assert_not_called()
    def test_success_and_cleanup(self):
        self.assertTrue(self.activate()['http_ready'])
        self.assertEqual(self.calls[-1],['rm','-fv',self.cid])
    def test_rejects_unlabelled_previous(self):
        with self.assertRaises(RuntimeError): self.activate(previous_fixture_id='f'*64)
        self.assertFalse(any(a[0] in ('stop','run') for a in self.calls))
    def test_readiness_failure_cleans_candidate(self):
        self.failure='exec'
        with self.assertRaisesRegex(RuntimeError,'readiness'): self.activate()
        self.assertEqual(self.calls[-1],['rm','-fv',self.cid])
    def test_incompatible_candidate_cleans_up(self):
        with patch('agent.auth_activation.require_compatible',side_effect=RuntimeError('incompatible')):
            with self.assertRaisesRegex(RuntimeError,'incompatible'): self.activate()
        self.assertEqual(self.calls[-1],['rm','-fv',self.cid])
