"""Offline bidirectional Auth crypto compatibility with ephemeral synthetic keys."""
import json
import re
import subprocess

PROBE = r'''
import sys, json, uuid, hashlib, time
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization as s
import os
data = json.load(sys.stdin)
key = (s.load_pem_private_key(data["key"].encode(), password=None)
       if "key" in data else rsa.generate_private_key(public_exponent=65537,key_size=2048))
pem = key.private_bytes(s.Encoding.PEM,s.PrivateFormat.PKCS8,s.NoEncryption())
path = "/probe/key.pem"
os.umask(0o077)
with open(path, "xb") as stream:
    stream.write(pem)
os.environ.update(AUTH_SIGNING_PRIVATE_KEY_FILE=path, AUTH_SIGNING_KEY_ID="fixture",
                  AUTH_ISSUER="https://fixture.invalid", AUTH_AUDIENCE="fixture")
from urbita_auth import tokens as t
if t.signing_key().public_key().public_numbers() != key.public_key().public_numbers():
    raise RuntimeError("Native key mismatch")
u,d,sid = (uuid.UUID(int=i) for i in (1,2,3))
roles = ["citizen","fixture"]
def require(ok):
    if not ok:
        raise RuntimeError("Crypto compatibility failed")
def verify(bundle):
    require(bundle["jwks"] == t.jwks())
    require(t.hash_refresh_token(bundle["refresh"]) == bundle["hash"])
    for token, session in zip(bundle["tokens"], (None,sid), strict=True):
        require(jwt.get_unverified_header(token) == {"alg":"RS256","kid":"fixture","typ":"JWT"})
        claims = jwt.decode(token,key.public_key(),algorithms=["RS256"],
                            issuer=t.settings.auth_issuer,audience=t.settings.auth_audience)
        require(claims["iss"] == "https://fixture.invalid" and claims["aud"] == "fixture")
        require(claims.get("sid") == (str(session) if session else None))
        identity = t.decode_user_token(token)
        require((identity.user_id,identity.device_id,identity.roles,identity.web_session_id)
                == (u,d,frozenset(roles),session))
        public = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(bundle["jwks"]["keys"][0]))
        require(public.public_numbers() == key.public_key().public_numbers())
        def reject(bad):
            try:
                t.decode_user_token(bad)
            except jwt.InvalidTokenError:
                return
            raise RuntimeError("Invalid token accepted")
        parts = token.split(".")
        parts[2] = ("A" if parts[2][0] != "A" else "B") + parts[2][1:]
        reject(".".join(parts))
        reject(jwt.encode(claims,rsa.generate_private_key(public_exponent=65537,key_size=2048),algorithm="RS256",headers={"kid":"fixture"}))
        for change in ({"iss":"wrong"},{"aud":"wrong"},{"exp":int(time.time())-60}):
            reject(jwt.encode(dict(claims,**change),key,algorithm="RS256",headers={"kid":"fixture"}))
if "bundle" in data:
    verify(data["bundle"])
if data.get("verify_only"):
    print(json.dumps({"verified":True}))
else:
    refresh,digest,_ = t.create_refresh_token()
    require(digest == hashlib.sha256(refresh.encode()).hexdigest())
    print(json.dumps({"key":pem.decode(), "verified": "bundle" in data,
        "bundle":{"tokens":[t.create_user_token(u,d,roles,x)[0] for x in (None,sid)],
                  "refresh":refresh,"hash":digest,"jwks":t.jwks()}}))
'''

def _unique(items):
    if len(dict(items)) != len(items):
        raise ValueError
    return dict(items)


def _run(image, payload):
    try:
        result = subprocess.run([
            "docker", "run", "--rm", "-i", "--pull", "never", "--log-driver", "none",
            "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--tmpfs", "/probe:rw,noexec,nosuid,nodev,size=1m,mode=1777",
            "--security-opt", "no-new-privileges", "--memory", "256m",
            "--memory-swap", "256m", "--cpus", "1", "--pids-limit", "32",
            "--ulimit", "core=0", "--env", "PYTHONDONTWRITEBYTECODE=1",
            "--entrypoint", "python", image, "-c", PROBE],
            input=json.dumps(payload).encode(), capture_output=True, timeout=90)
        if not result.returncode and not result.stderr and len(result.stdout) <= 32768:
            return json.loads(result.stdout.decode("ascii"), object_pairs_hook=_unique)
    except (OSError, ValueError, subprocess.SubprocessError, RecursionError):
        pass
    raise RuntimeError("Offline Auth crypto probe failed")


def _valid(reply, verified):
    import hashlib
    if type(reply) is not dict or set(reply) != {"verified", "key", "bundle"}:
        return False
    if reply["verified"] is not verified or not isinstance(reply["key"], str):
        return False
    if not re.fullmatch(r"-----BEGIN PRIVATE KEY-----\n[A-Za-z0-9+/=\n]+-----END PRIVATE KEY-----\n", reply["key"]):
        return False
    b = reply["bundle"]
    if type(b) is not dict or set(b) != {"refresh", "hash", "jwks", "tokens"}:
        return False
    if not isinstance(b["refresh"], str) or not re.fullmatch("[a-zA-Z0-9_-]{32,512}", b["refresh"]):
        return False
    if b["hash"] != hashlib.sha256(b["refresh"].encode()).hexdigest():
        return False
    tokens = b["tokens"]
    if type(tokens) is not list or len(tokens) != 2 or tokens[0] == tokens[1]:
        return False
    if not all(isinstance(t, str) and re.fullmatch(r"[\w-]+\.[\w-]+\.[\w-]+", t, re.ASCII) for t in tokens):
        return False
    keys = b["jwks"]
    if type(keys) is not dict or set(keys) != {"keys"} or type(keys["keys"]) is not list or len(keys["keys"]) != 1:
        return False
    k = keys["keys"][0]
    return (type(k) is dict and isinstance(k.get("n"), str)
            and bool(re.fullmatch("[a-zA-Z0-9_-]{342}", k["n"]))
            and k == dict(kty="RSA", key_ops=["verify"], kid="fixture", use="sig", alg="RS256", e="AQAB", n=k["n"]))


def evidence(previous, candidate):
    return dict(previous_image_id=previous, candidate_image_id=candidate,
                synthetic_crypto_verified=True, directions=2, algorithm="RS256")


def compare_crypto(previous, candidate):
    if not all(isinstance(i, str) and re.fullmatch("sha256:[a-f0-9]{64}", i)
               for i in (previous, candidate)) or previous == candidate:
        raise ValueError("Distinct immutable Auth image IDs required")
    first = _run(previous, {})
    if not _valid(first, False):
        raise RuntimeError("Invalid initial Auth response")
    second = _run(candidate, first)
    if (not _valid(second, True) or second["key"] != first["key"]
            or second["bundle"]["jwks"] != first["bundle"]["jwks"]
            or second["bundle"]["refresh"] == first["bundle"]["refresh"]):
        raise RuntimeError("Invalid candidate Auth response")
    final = _run(previous, dict(second, verify_only=True))
    if type(final) is not dict or set(final) != {"verified"} or final["verified"] is not True:
        raise RuntimeError("Reverse Auth crypto verification failed")
    return evidence(previous, candidate)
