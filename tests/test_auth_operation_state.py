import tempfile
import unittest
from pathlib import Path
from agent.auth_operation_state import claim, transition, load_operation

class OperationStateTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.db=Path(t.name)/'state.db'
        self.identity=dict(network_id='a'*64,previous_id='b'*64,candidate_image_id='sha256:'+'c'*64)
    def claim(self,run=1): claim(self.db,run,1,**self.identity)
    def test_persistent_transition(self):
        self.claim(); transition(self.db,1,1,'planned','stopping'); self.assertEqual(load_operation(self.db,1,1)['phase'],'stopping')
    def test_duplicate(self):
        self.claim()
        with self.assertRaises(RuntimeError): self.claim()
    def test_conflicting_fixture(self):
        self.claim()
        with self.assertRaises(RuntimeError): self.claim(2)
    def test_invalid_transition(self):
        self.claim()
        with self.assertRaises(ValueError): transition(self.db,1,1,'planned','validated')
    def test_stale_transition(self):
        self.claim(); transition(self.db,1,1,'planned','stopping')
        with self.assertRaises(RuntimeError): transition(self.db,1,1,'planned','blocked')
    def test_recovered_allows_new_request(self):
        self.claim(); transition(self.db,1,1,'planned','stopping'); transition(self.db,1,1,'stopping','recovering'); transition(self.db,1,1,'recovering','recovered'); self.claim(2)
