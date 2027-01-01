"""One-shot shared Auth releases, with explicit recovery for interrupted operations."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import tempfile
import time

from agent import auth_shared as shared
from agent.auth_planning import AUTH_IMAGE
from agent.auth_production_probe import baseline

STATE = Path("/var/lib/urbita-cd-executor/state.db")


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def permitted():
    return (os.getenv("CD_AUTH_SHARED_ACTIVATE_ENABLED") == "1"
            and os.getenv("CD_AUTH_SHARED_ROLLBACK_ENABLED", "0") == "0"
            and os.getenv("CD_AUTH_SHARED_PREPARE_ENABLED") == "1"
            and os.getenv("CD_FINANCE_ACTIVATE_ENABLED") == "0"
            and os.geteuid() == 0)


def source():
    return shared.DIRECTORY / "preview.compose.yaml"


def trusted():
    for path in (shared.DIRECTORY, *shared.DIRECTORY.parents):
        s = path.lstat()
        require(stat.S_ISDIR(s.st_mode) and not s.st_uid and not s.st_mode & 0o022, "Unsafe directory")
    for path in (source(), shared.DIRECTORY / "api-update.compose.json"):
        s = path.lstat()
        require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and not s.st_uid
                and not s.st_mode & 0o022, "Unsafe Compose file")
    require(stat.S_IMODE(source().stat().st_mode) == 0o600, "Unexpected Compose permissions")


def persist(original, replacement):
    path = source()
    meta = path.lstat()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            if os.name == "posix":
                if os.fstat(tmp.fileno()).st_gid != meta.st_gid:
                    os.fchown(tmp.fileno(), -1, meta.st_gid)
                os.fchmod(tmp.fileno(), stat.S_IMODE(meta.st_mode))
            tmp.write(replacement)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            name.unlink(missing_ok=True)
            raise
    try:
        require(path.read_bytes() == original and os.path.samestat(meta, path.lstat()), "Compose drift")
        os.replace(name, path)
        if os.name == "posix":
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        name.unlink(missing_ok=True)


def up():
    result = subprocess.run(["docker", "compose", "--project-name", shared.PROJECT,
                             "-f", "preview.compose.yaml", "-f", "api-update.compose.json",
                             "up", "-d", "--no-deps", "--no-build", "--pull", "never",
                             "--wait", "--wait-timeout", "150", shared.SERVICE],
                            cwd=shared.DIRECTORY, capture_output=True, timeout=310)
    require(result.returncode == 0, "Auth replacement failed")


def others(inventory):
    return {k: v for k, v in inventory.items() if k != shared.SERVICE}


def transition(previous, candidate, observe, phase, authorize, *, manual_rollback=False):
    require(all(AUTH_IMAGE.fullmatch(i) for i in (previous, candidate))
            and previous != candidate, "Invalid release pair")
    before = shared.running_contract()
    model = shared.render()
    require(model["services"][shared.SERVICE]["image"] == previous, "Unexpected current image")
    original = source().read_bytes()
    require(original.count(previous.encode()) == 1, "Ambiguous image declaration")
    changed = original.replace(previous.encode(), candidate.encode())
    expected = shared.render(candidate)
    model["services"][shared.SERVICE]["image"] = candidate
    require(model == expected, "Unexpected overlay")
    model["services"][shared.SERVICE]["image"] = previous

    def verify(image, desired):
        require(shared.render() == desired, "Unexpected persisted Compose model")
        up()
        after = shared.running_contract()
        require(others(after) == others(before), "Shared service changed")
        observe(image, after[shared.SERVICE][0])
        require(shared.running_contract() == after, "Unstable services")
        return after[shared.SERVICE][0]

    authorize()
    phase("rolling_back" if manual_rollback else "activating")
    try:
        persist(original, changed)
        cid = verify(candidate, expected)
        require(cid != before[shared.SERVICE][0], "Auth was not replaced")
    except subprocess.TimeoutExpired:
        phase("blocked")
        raise
    except Exception:
        if manual_rollback:
            phase("blocked")
            raise
        try:
            phase("rolling_back")
            require(source().read_bytes() == changed and shared.render() == expected, "Ambiguous rollback")
            persist(changed, original)
            verify(previous, model)
        except Exception:
            phase("blocked")
            raise
        phase("rolled_back")
        return "rolled_back"
    final = "rolled_back" if manual_rollback else "active"
    phase(final)
    return final


def observe(record, image, cid):
    from agent.auth_compatibility import require_compatible
    ref = record["deployment"]
    side = "previous" if image == ref["previous_image"] else "candidate"
    for delay in (0, 20):
        if delay:
            time.sleep(delay)
        live = baseline(shared.DIRECTORY, shared.PROJECT, image)
        require(live["container_id"] == cid and live["image_id"] == record["staged"][side + "_image_id"],
                "Unexpected Auth container")
        require_compatible(record["production_baseline"]["compatibility"], live["compatibility"])
        probe = """import json,urllib.request
from urbita_auth.tokens import jwks
def get(path):
    with urllib.request.urlopen("http://127.0.0.1:8000"+path, timeout=5) as r:
        return json.load(r)
if get("/health")!={"status":"ok"} or get("/.well-known/jwks.json")!=jwks():
    raise SystemExit(1)"""
        result = subprocess.run(["docker", "exec", "-e", "PYTHONDONTWRITEBYTECODE=1", cid,
                                 "python", "-c", probe], capture_output=True, timeout=25)
        require(result.returncode == 0, "Live Auth identity mismatch")


def runtime_check(previous, candidate):
    """Compare effective container settings without transmitting production credentials."""
    def inspect(kind, target):
        result = subprocess.run(["docker", "inspect", "--type", kind, target],
                                capture_output=True, timeout=30)
        require(not result.returncode, "Inspection failed")
        return json.loads(result.stdout)[0]

    def env(config):
        values = config.get("Env") or []
        data = dict(item.split("=", 1) for item in values)
        require(len(data) == len(values), "Duplicate environment entry")
        return data

    cid = shared.running_contract()[shared.SERVICE][0]
    spec = shared.render()["services"][shared.SERVICE]
    live = inspect("container", cid)
    old, new = (inspect("image", ref)["Config"] for ref in (previous, candidate))
    require(all(old.get(k) == new.get(k) for k in set(old) | set(new) if k not in ("Env", "Labels")),
            "Image startup settings changed")
    old_env, new_env = env(old), env(new)
    require(all(old_env.get(k) == new_env.get(k) for k in set(old_env) | set(new_env)
                if k != "APP_VERSION"), "Unexpected image defaults")
    actual = env(live["Config"])
    require(actual == {**old_env, **spec["environment"]}, "Running environment differs from Compose")
    require(not any(spec.get(k) for k in ("command","entrypoint","privileged","build","post_start","pre_stop")),
            "Unexpected startup configuration")
    key = actual["AUTH_SIGNING_PRIVATE_KEY_FILE"]
    require(key.startswith("/") and all(not mount["RW"] for mount in live["Mounts"])
            and any(key == m["Destination"] or key.startswith(m["Destination"] + "/")
                    for m in live["Mounts"]), "Signing key not read-only")
    # Only public identifiers enter the offline candidate. No production key or DB connection.
    fields = ("AUTH_SIGNING_KEY_ID", "AUTH_ISSUER", "AUTH_AUDIENCE")
    public = {k: actual[k] for k in fields}
    require(all(public.values()), "Missing public identity")
    code = """import os,json,sys
data=json.load(sys.stdin)
os.environ.update(data)
from urbita_auth.config import settings
if not all(getattr(settings,k.lower())==v for k,v in data.items()):
    raise SystemExit(1)
import urbita_auth.main"""
    result = subprocess.run(["docker","run","--rm","-i","--pull","never","--network","none",
                             "--read-only","--cap-drop","ALL","--security-opt","no-new-privileges",
                             "--memory","384m","--cpus","1","--entrypoint","python",candidate,"-c",code],
                            input=json.dumps(public).encode(),capture_output=True,timeout=60)
    require(not result.returncode, "Candidate identity configuration mismatch")


def execute(path, request):
    from agent.activation_policy import reserve, revalidate
    from agent.operation_lock import vps_operation_lock, deployment_lock
    from agent.auth_release import _verify_images
    from agent.auth_crypto_probe import evidence
    require(permitted() and Path(path) == STATE and request["service"] == "urbita-auth"
            and request["mode"] == "activate" and request["attempt"] == 1, "Disabled")
    key = request["prepare_run_id"], request["prepare_attempt"]
    require(os.getenv("CD_AUTH_PREPARE_ID") == "%d-%d" % key, "Wrong preparation")
    approval = reserve(path, request)
    previous, candidate = approval["previous"], approval["image"]
    require(previous == os.getenv("CD_AUTH_VERIFIED_PREVIOUS") and
            candidate == os.getenv("CD_AUTH_VERIFIED_CANDIDATE"), "Unverified pair")
    with vps_operation_lock(), deployment_lock(Path(str(path)+".auth-prepare.lock")), closing(sqlite3.connect(path)) as db:
        trusted()
        db.execute("CREATE TABLE IF NOT EXISTS shared_auth_events (run INTEGER, prep INTEGER, phase TEXT, recorded INTEGER, UNIQUE(run,phase))")
        last = db.execute("SELECT phase FROM shared_auth_events ORDER BY rowid DESC LIMIT 1").fetchone()
        require(not last or last[0] in ("active", "rolled_back"), "Manual review required")
        row = db.execute("SELECT payload FROM auth_production_staging WHERE run_id=? AND attempt=?", key).fetchone()
        r = json.loads(row[0])
        require(r["status"] == "images_staged" and r["activation_enabled"] is False
                and r["compatibility_validated"] is False and 0 <= time.time()-r["prepared_at"] < 1800,
                "Invalid staging")
        ids = approval["old_id"], approval["new_id"]
        require(r["deployment"]["previous_image"] == previous and
                (r["staged"]["previous_image_id"], r["staged"]["candidate_image_id"]) == ids
                and json.dumps(r["synthetic_crypto"], sort_keys=True) == json.dumps(evidence(*ids), sort_keys=True),
                "Inconsistent evidence")
        _verify_images(r)
        runtime_check(previous, candidate)

        def authorize():
            require(shared.validate_overlay(candidate) == r["deployment"], "Auth plan changed")
            require(baseline(shared.DIRECTORY, shared.PROJECT, candidate) == r["production_baseline"],
                    "Baseline changed")
            require(json.loads(json.dumps(shared.running_contract())) == r["shared_inventory"], "Inventory changed")
            trusted()
            revalidate(path, request, approval)

        def phase(value):
            with db:
                db.execute("INSERT INTO shared_auth_events VALUES (?,?,?,?)",
                           (request["run_id"], key[0], value, int(time.time())))
        return transition(previous, candidate, lambda image, cid: observe(r, image, cid), phase, authorize)
