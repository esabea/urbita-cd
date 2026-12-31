import json
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from agent.auth_rollback import rollback_fixture

class RollbackTests(unittest.TestCase):
    def setUp(self):
        self.nid='a'*64; self.cid='b'*64; self.image='sha256:'+'c'*64
        self.record=dict(status='fixture_validated',activation_enabled=False,deployment=dict(previous_image='approved'),staged=dict(previous_image_id=self.image,rollback_tag='rollback'),compatibility={})
        self.running=False; self.calls=[]; self.label=self.nid; self.tag=self.image
        for name,value in [('load_preparation',self.record),('isolated_network_id',self.nid),('parse_probe',{}),('require_compatible',None),('time.sleep',None)]:
            p=patch('agent.auth_rollback.'+name,return_value=value); p.start(); self.addCleanup(p.stop)
        p=patch('agent.auth_rollback.subprocess.run',side_effect=self.docker); p.start(); self.addCleanup(p.stop)
    def docker(self,args,**kw):
        a=args[1:]; self.calls.append(a); out=''
        if a[0]=='image': out=self.tag
        elif a[0]=='inspect': out=json.dumps([dict(Id=self.cid,Image=self.image,Config=dict(Labels={'urbita.cd.auth.fixture':self.label}),State=dict(Running=self.running,Status='running' if self.running else 'exited'),NetworkSettings=dict(Networks={'fixture':dict(NetworkID=self.nid)}))])
        elif a[0]=='start': self.running=True
        return SimpleNamespace(returncode=0,stdout=out)
    def recover(self,**changes):
        return rollback_fixture('state.db',1,1,**dict(dict(network='urbita-cd-auth-test-'+'d'*16,previous_fixture_id=self.cid,approved_image='approved'),**changes))
    def test_recover(self):
        self.assertFalse(self.recover()['database_restored']); self.assertTrue(self.running)
    def test_idempotent(self):
        self.running=True; self.recover(); self.assertFalse(any(a[0]=='start' for a in self.calls))
    def test_wrong_tag(self):
        self.tag='wrong'
        with self.assertRaisesRegex(RuntimeError,'tag mismatch'): self.recover()
        self.assertFalse(self.running)
    def test_wrong_label(self):
        self.label='wrong'
        with self.assertRaisesRegex(RuntimeError,'identity mismatch'): self.recover()
        self.assertFalse(self.running)
    def test_production_rejected(self):
        with self.assertRaises(ValueError): self.recover(network='production')
        self.assertFalse(self.calls)
    def test_wrong_approval(self):
        with self.assertRaises(ValueError): self.recover(approved_image='other')
        self.assertFalse(self.calls)
    def test_incompatible(self):
        with patch('agent.auth_rollback.require_compatible',side_effect=RuntimeError('incompatible')):
            with self.assertRaisesRegex(RuntimeError,'incompatible'): self.recover()
