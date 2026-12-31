import hashlib
import subprocess
import unittest
from unittest.mock import Mock, patch

from agent.auth_crypto_probe import compare_crypto, evidence

IDS = ("sha256:" + "a"*64, "sha256:" + "b"*64)


def reply(verified):
    refresh = ("x" if verified else "y") * 64
    key = dict(kty="RSA", key_ops=["verify"], kid="fixture", use="sig",
               alg="RS256", e="AQAB", n="a"*342)
    return dict(verified=verified,
                key="-----BEGIN PRIVATE KEY-----\nAA==\n-----END PRIVATE KEY-----\n",
                bundle=dict(tokens=["a.b.c", "a.b.d"], refresh=refresh,
                            hash=hashlib.sha256(refresh.encode()).hexdigest(),
                            jwks={"keys": [key]}))


class CryptoTests(unittest.TestCase):
    @patch("agent.auth_crypto_probe._run")
    def test_roundtrip(self, run):
        run.side_effect = [reply(False), reply(True), {"verified": True}]
        self.assertEqual(compare_crypto(*IDS), evidence(*IDS))
        self.assertEqual([c.args[0] for c in run.call_args_list], [*IDS, IDS[0]])

    @patch("agent.auth_crypto_probe._run")
    def test_incomplete_or_inconsistent(self, run):
        for field, value in (("hash", "bad"), ("jwks", {}), ("tokens", ["a.b.c"]),
                             ("refresh", None), ("tokens", ["a.b.c"]*2)):
            bad = reply(True)
            bad["bundle"][field] = value
            run.side_effect = [reply(False), bad, {"verified": True}]
            with self.assertRaises(RuntimeError):
                compare_crypto(*IDS)
        for bad in (None, {}, {"verified": 1}, {"verified": True, "extra": 1}):
            run.side_effect = [reply(False), reply(True), bad]
            with self.assertRaises(RuntimeError):
                compare_crypto(*IDS)

    @patch("agent.auth_crypto_probe.subprocess.run")
    def test_no_leaks(self, run):
        for bad in (Mock(returncode=1, stderr=b"sensitive"),
                    Mock(returncode=0, stderr=b"sensitive", stdout=b"{}"),
                    Mock(returncode=0, stderr=b"", stdout=b'{"a":1,"a":"sensitive"}'),
                    subprocess.TimeoutExpired("sensitive", 90, output=b"sensitive")):
            run.side_effect = [bad]
            with self.assertRaises(RuntimeError) as error:
                compare_crypto(*IDS)
            self.assertNotIn("sensitive", str(error.exception))
            self.assertIsNone(error.exception.__context__)
        self.assertIn("--log-driver", run.call_args.args[0])

    @patch("agent.auth_crypto_probe.subprocess.run")
    def test_reject_tags_before_execution(self, run):
        for other in (IDS[0], None, "latest"):
            with self.assertRaises(ValueError):
                compare_crypto(IDS[0], other)
        run.assert_not_called()
