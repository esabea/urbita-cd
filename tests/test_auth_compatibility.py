import json
import unittest
from agent.auth_compatibility import parse_probe, require_compatible, PROBE

GOOD = {"schema_readable": True, "identity_fingerprint": "a"*64}

class AuthCompatibilityTests(unittest.TestCase):
    def test_match(self):
        self.assertTrue(require_compatible(GOOD,GOOD))
    def test_changed_identity(self):
        with self.assertRaises(RuntimeError):
            require_compatible(GOOD,dict(GOOD,identity_fingerprint="b"*64))
    def test_unreadable_schema(self):
        with self.assertRaises(ValueError):
            require_compatible(GOOD,dict(GOOD,schema_readable=False))
    def test_invalid_fingerprint(self):
        with self.assertRaises(ValueError):
            parse_probe(json.dumps(dict(GOOD,identity_fingerprint="z"*64)))
    def test_unexpected_fields(self):
        with self.assertRaises(ValueError):
            parse_probe(json.dumps(dict(GOOD,extra="unexpected")))
    def test_probe_syntax(self):
        compile(PROBE,"auth_probe","exec")
