import hashlib
import hmac
import unittest
from agent.auth import verify

class AuthTests(unittest.TestCase):
    def test_signature(self):
        key = b"x"*32
        body = b'{"mode":"dry-run"}'
        signature = hmac.new(key, body, hashlib.sha256).hexdigest()
        verify(body, signature, key)
        with self.assertRaises(ValueError):
            verify(body+b" ", signature, key)
    def test_short_key(self):
        with self.assertRaises(ValueError):
            verify(b"x", "a"*64, b"x")
