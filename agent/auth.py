"""Authenticate exact request bytes before parsing or claiming."""
import hashlib
import hmac
import re

def verify(body: bytes, signature: str, key: bytes):
    if len(key) < 32 or not re.fullmatch(r"[a-f0-9]{64}", signature):
        raise ValueError("Invalid authentication material")
    expected = hmac.new(key, body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise ValueError("Invalid request signature")
