"""Read-only Auth compatibility probe, executed inside an Auth container.
No credentials, tokens or private key material are returned.
"""
import hashlib
import json

PROBE = """
import hashlib
import json
from sqlalchemy import select, text
from urbita_auth.db import engine
from urbita_auth.models import Base
from urbita_auth.config import settings
from urbita_auth.tokens import jwks
with engine.connect() as conn:
    with conn.begin():
        conn.execute(text('SET TRANSACTION READ ONLY'))
        for table in Base.metadata.sorted_tables:
            conn.execute(select(table).limit(0))
keys = jwks()
assert len(keys['keys']) == 1
key = keys['keys'][0]
assert key['kty'] == 'RSA' and key['alg'] == 'RS256'
assert all(isinstance(key.get(k), str) and key[k] for k in ('n','e','kid'))
contract = {'key': {k:key[k] for k in ('n','e','kid','alg','kty')},
            'issuer': settings.auth_issuer, 'audience': settings.auth_audience}
print(json.dumps({'schema_readable': True, 'identity_fingerprint': hashlib.sha256(json.dumps(contract,sort_keys=True).encode()).hexdigest()}))
"""

def parse_probe(output):
    result = json.loads(output)
    if not isinstance(result, dict) or set(result) != {"schema_readable", "identity_fingerprint"}:
        raise ValueError("Invalid Auth probe output")
    fingerprint = result["identity_fingerprint"]
    if result["schema_readable"] is not True or not isinstance(fingerprint,str) or len(fingerprint)!=64 or any(c not in "0123456789abcdef" for c in fingerprint):
        raise ValueError("Auth compatibility probe failed")
    return result

def require_compatible(previous, candidate):
    old, new = (parse_probe(json.dumps(v)) for v in (previous,candidate))
    if old != new:
        raise RuntimeError("Auth signing identity changed; manual review required")
    return True

# Extract only the SQL required by the candidate ORM, without connecting to a
# database or loading production configuration or signing keys.
SCHEMA_CONTRACT = """
import json
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from urbita_auth.models import Base
print(json.dumps([str(select(t).limit(0).compile(
    dialect=postgresql.dialect(), compile_kwargs={'literal_binds': True}))
    for t in Base.metadata.sorted_tables]))
"""
