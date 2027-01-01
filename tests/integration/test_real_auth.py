"""Disposable Auth compatibility integration; explicit opt-in, local Docker only."""
import os
import secrets
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from agent.auth_activation import activate_fixture
from agent.auth_rollback import rollback_fixture
from agent.auth_prepare import prepare_auth
from agent.auth_prepare_state import load_preparation
from agent.auth_probe import compare_images, probe_image
from agent.auth_compatibility import require_compatible


@unittest.skipUnless(os.getenv("CD_REAL_AUTH_TEST") == "1", "Opt-in Auth integration")
class RealAuthIntegration(unittest.TestCase):
    def test_compatibility(self):
        def docker(*args):
            return subprocess.check_output(["docker", *args], text=True, timeout=180).strip()

        old, new = (docker("image", "inspect", "--format", "{{.Id}}", os.environ[k])
                    for k in ("PREVIOUS_IMAGE", "CANDIDATE_IMAGE"))
        self.assertNotEqual(old, new)
        suffix = secrets.token_hex(8)
        network = "urbita-cd-auth-test-" + suffix
        db = "auth-db-" + suffix
        docker("network", "create", "--internal", network)
        self.addCleanup(docker, "network", "rm", network)
        docker("run", "-d", "--pull", "never", "--name", db, "--network", network,
               "-e", "POSTGRES_PASSWORD=fixture", "-e", "POSTGRES_DB=urbita", "postgres:17")
        self.addCleanup(docker, "rm", "-fv", db)
        for _ in range(60):
            try:
                docker("exec", db, "pg_isready", "-h", "127.0.0.1", "-U", "postgres")
                break
            except subprocess.CalledProcessError:
                time.sleep(1)
        else:
            self.fail("Fixture database unavailable")
        # Verify a reachable control endpoint on another bridge is inaccessible
        # from the internal network, without contacting any external service.
        control = "auth-control-" + suffix
        outside = "auth-outside-" + suffix
        docker("network", "create", outside)
        self.addCleanup(docker, "network", "rm", outside)
        docker("run", "-d", "--pull", "never", "--name", control, "--network", outside,
               "--entrypoint", "python", old, "-m", "http.server", "8080")
        self.addCleanup(docker, "rm", "-fv", control)
        address = docker("inspect", "--format", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", control)
        connect = "import socket,sys; socket.create_connection((sys.argv[1],8080),2).close()"
        for _ in range(10):
            try:
                docker("run", "--rm", "--pull", "never", "--network", outside, "--entrypoint", "python", old, "-c", connect, address)
                break
            except subprocess.CalledProcessError:
                time.sleep(1)
        else:
            self.fail("Isolation control endpoint unavailable")
        with self.assertRaises(subprocess.CalledProcessError):
            docker("run", "--rm", "--pull", "never", "--network", network, "--entrypoint", "python", old, "-c", connect, address)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            keys = root / "keys"
            keys.mkdir()
            env = root / "auth.env"
            settings = dict(DATABASE_URL=f"postgresql+psycopg://postgres:fixture@{db}/urbita",
                            AUTH_SIGNING_PRIVATE_KEY_FILE="/run/secrets/key.pem",
                            AUTH_SIGNING_KEY_ID="fixture", AUTH_ISSUER="https://auth.invalid",
                            AUTH_AUDIENCE="fixture")
            def configure(**changes):
                env.write_text("".join(f"{k}={v}\n" for k,v in dict(settings, **changes).items()))
            configure()
            def generate_key():
                pem = docker("run", "--rm", "--pull", "never", "--network", "none", "--entrypoint", "python", old, "-c",
                    "from cryptography.hazmat.primitives.asymmetric import rsa; from cryptography.hazmat.primitives import serialization as s; print(rsa.generate_private_key(public_exponent=65537,key_size=2048).private_bytes(s.Encoding.PEM,s.PrivateFormat.PKCS8,s.NoEncryption()).decode())")
                (keys / "key.pem").write_text(pem + "\n")
                (keys / "key.pem").chmod(0o644)
            generate_key()
            docker("run", "--rm", "--pull", "never", "--network", network, "--env-file", str(env), "--entrypoint", "python", old, "-c",
                   "from urbita_auth.db import engine; from urbita_auth.models import Base; Base.metadata.create_all(engine)")
            docker("exec", db, "psql", "-U", "postgres", "-d", "urbita", "-v", "ON_ERROR_STOP=1", "-c", "INSERT INTO users (id) VALUES ('00000000-0000-0000-0000-000000000001')")
            fixture = dict(network=network, env_file=env, secrets_directory=keys)
            baseline = compare_images(old, new, **fixture)
            if os.getenv("CD_REAL_AUTH_SESSIONS") == "1":
                import json
                def start_session_service(image):
                    cid = docker("run", "-d", "--pull", "never", "--network", network, "--label", "urbita.cd.auth.fixture=" + docker("network", "inspect", "--format", "{{.Id}}", network), "--env-file", str(env), "--mount", f"type=bind,src={keys},dst=/run/secrets,readonly", image)
                    self.addCleanup(lambda: subprocess.run(["docker", "rm", "-fv", cid], capture_output=True, timeout=30))
                    for _ in range(30):
                        try:
                            docker("exec", cid, "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=2).close()")
                            return cid
                        except subprocess.CalledProcessError:
                            time.sleep(1)
                    self.fail("Session fixture not ready")
                previous = start_session_service(old)
                seed = """
import json,uuid
from datetime import datetime,timedelta,timezone
from sqlalchemy.orm import Session
from urbita_auth.db import engine
from urbita_auth.models import Device,RefreshToken
from urbita_auth.tokens import create_user_token,create_refresh_token
u=uuid.UUID('00000000-0000-0000-0000-000000000001')
d=uuid.uuid4(); sid=uuid.uuid4(); now=datetime.now(timezone.utc)
with Session(engine) as db:
    db.add(Device(id=d,user_id=u,device_key='cd-fixture',platform='android',app_version='1',is_active=True)); db.flush()
    mobile,mh,me=create_refresh_token(); web,wh,we=create_refresh_token()
    db.add(RefreshToken(user_id=u,device_id=d,token_hash=mh,expires_at=me))
    db.add(RefreshToken(id=sid,user_id=u,device_id=d,token_hash=wh,expires_at=we,web_session_id=sid,web_last_activity_at=now,web_expires_at=now+timedelta(hours=1)))
    db.commit()
print(json.dumps(dict(user=str(u),device=str(d),sid=str(sid),mobile=mobile,web=web,access=create_user_token(u,d,[])[0],web_access=create_user_token(u,d,[],sid)[0])))
"""
                credentials = docker("exec", previous, "python", "-c", seed)
                verify = """
import json,sys,urllib.request
from http.cookies import SimpleCookie
from urbita_auth.config import settings
c=json.load(sys.stdin); base='http://127.0.0.1:8000'
def call(path,headers=None,data=None):
    req=urllib.request.Request(base+path,data=data,headers=headers or {})
    with urllib.request.urlopen(req,timeout=10) as r:
        result=json.load(r)
        if path.endswith("/web/refresh"):
            cookies=SimpleCookie()
            for header in r.headers.get_all("Set-Cookie",[]): cookies.load(header)
            result["rotated_web"]=cookies[settings.web_refresh_cookie_name].value
        return result
def check(token,sid):
    v=call('/api/v1/internal/auth/session',{'Authorization':'Bearer '+token}); assert v['user_id']==c['user'] and v['device_id']==c['device'] and v['web_session_id']==sid
check(c['access'],None); check(c['web_access'],c['sid'])
if sys.argv[1]=='rotate':
    m=call('/api/v1/users/token/refresh',{'Content-Type':'application/json'},json.dumps({'refresh_token':c['mobile']}).encode()); check(m['access_token'],None)
    csrf='fixture-csrf'; headers={'Cookie':settings.web_refresh_cookie_name+'='+c['web']+'; '+settings.web_csrf_cookie_name+'='+csrf,'X-CSRF-Token':csrf}
    call('/api/v1/users/auth/web/activity',headers,b'')
    w=call('/api/v1/users/auth/web/refresh',headers,b''); check(w['access_token'],c['sid'])
    c.update(mobile=m['refresh_token'],web=w['rotated_web'],access=m['access_token'],web_access=w['access_token'])
    print(json.dumps(c))
else:
    print('session continuity verified')
"""
                def session(container, payload, mode):
                    result = subprocess.run(
                        ["docker", "exec", "-i", container, "python", "-c", verify, mode],
                        input=payload, text=True, capture_output=True, timeout=60)
                    if result.returncode:
                        raise RuntimeError("Isolated Auth session verification failed")
                    return result.stdout.strip()
                self.assertEqual(session(previous, credentials, "check"), "session continuity verified")
                docker("stop", previous)
                if os.getenv("CD_REAL_AUTH_COMPOSE") == "1":
                    from unittest.mock import patch
                    from agent import auth_release
                    import agent.auth_local_executor as local
                    project_name = "urbita-cd-auth-test-" + suffix
                    (root / ".env").write_text(env.read_text())
                    (root / "compose.yaml").write_text(
                        "services:\n  auth:\n    image: ${IMAGE:?required}\n"
                        "    env_file: .env\n    volumes: ['./keys:/run/secrets:ro']\n"
                        "networks:\n  default:\n    external: true\n    name: " + network + "\n")
                    with patch.multiple(local, DIRECTORY=root, PROJECT=project_name), \
                            patch.multiple(auth_release, DIRECTORY=root, PROJECT=project_name):
                        try:
                            for name, image_id in (("PREVIOUS_IMAGE", old), ("CANDIDATE_IMAGE", new),
                                                   ("PREVIOUS_IMAGE", old)):
                                auth_release._replace(os.environ[name])
                                cid = docker("ps", "-q", "--filter",
                                             "label=com.docker.compose.project=" + project_name)
                                self.assertEqual(docker("inspect", "--format", "{{.Image}}", cid), image_id)
                                self.assertEqual(session(cid, credentials, "check"),
                                                 "session continuity verified")
                        finally:
                            subprocess.run(["docker", "compose", "-p", project_name, "-f", "compose.yaml",
                                            "down", "--timeout", "5"], cwd=root, capture_output=True,
                                           env=dict(os.environ, IMAGE=os.environ["PREVIOUS_IMAGE"]),
                                           check=True, timeout=60)
                if os.getenv("CD_REAL_AUTH_SHARED") == "1":
                    self.shared_transition(root, suffix, network, old, new, session, credentials)
                    # Use a separate device for the independent rotation test.
                    helper = start_session_service(old)
                    credentials = docker("exec", helper, "python", "-c",
                                         seed.replace("cd-fixture", "cd-shared-second"))
                    docker("rm", "-fv", helper)
                candidate = start_session_service(new)
                rotated_credentials = session(candidate, credentials, "rotate")
                self.assertIn("mobile", json.loads(rotated_credentials))
                docker("rm", "-fv", candidate)
                if os.getenv("CD_REAL_AUTH_ROLLBACK") != "1":
                    docker("rm", "-fv", previous)
                    restored = start_session_service(old)
                    self.assertEqual(session(restored, rotated_credentials, "check"), "session continuity verified")
                    renewed = json.loads(session(restored, rotated_credentials, "rotate"))
                    for field in ("mobile", "web"):
                        self.assertTrue(renewed[field] and renewed[field] != json.loads(rotated_credentials)[field])
                    docker("rm", "-fv", restored)

            if os.environ.get("CD_REAL_AUTH_PREPARE") == "1":
                project = "urbita-auth"
                service = "auth-prepare-" + suffix
                run_id = int(suffix[:12], 16)
                tag = f"urbita-cd-rollback/auth:{run_id}-1"
                # Refuse to interfere with any existing Auth Compose service.
                self.assertFalse(docker("ps", "-q", "--filter", "label=com.docker.compose.project=" + project, "--filter", "label=com.docker.compose.service=auth"))
                docker("run", "-d", "--pull", "never", "--name", service,
                       "--network", network, "--label", "com.docker.compose.project=" + project,
                       "--label", "com.docker.compose.service=auth", "--label", "com.docker.compose.project.working_dir=" + str(root),
                       "--health-cmd", "python -c 'pass'", "--health-interval", "1s",
                       "--entrypoint", "python", os.environ["PREVIOUS_IMAGE"], "-c", "import time; time.sleep(600)")
                self.addCleanup(docker, "rm", "-fv", service)
                for _ in range(30):
                    if docker("inspect", "--format", "{{.State.Health.Status}}", service) == "healthy":
                        break
                    time.sleep(1)
                else:
                    self.fail("Planning fixture not healthy")
                self.addCleanup(lambda: subprocess.run(["docker", "image", "rm", tag], capture_output=True, timeout=30))
                state = root / "prepare.db"
                request = dict(service="urbita-auth", image=os.environ["CANDIDATE_IMAGE"], run_id=run_id, attempt=1)
                before = docker("inspect", "--format", "{{.Id}} {{.State.StartedAt}} {{.Image}}", service)
                result = prepare_auth(root, request, project=project, state_db=state, **fixture)
                self.assertEqual(result["compatibility"], baseline)
                self.assertEqual(load_preparation(state, run_id, 1), result)
                self.assertFalse(result["activation_enabled"])
                if os.environ.get("CD_REAL_AUTH_ACTIVATE") == "1":
                    activated = activate_fixture(state, run_id, 1, approved_image=request["image"], **fixture)
                    self.assertTrue(activated["http_ready"])
                    self.assertTrue(activated["database_ready"])
                    self.assertTrue(activated["identity_preserved"])
                    self.assertFalse(activated["production_activation_enabled"])

                if os.getenv("CD_REAL_AUTH_EXECUTE_LINUX") == "1":
                    direct_id = run_id + 1
                    direct = prepare_auth(root, dict(request, run_id=direct_id), project=project, state_db=state, **fixture)
                    self.addCleanup(lambda: subprocess.run(["docker", "image", "rm", direct["staged"]["rollback_tag"]], capture_output=True, timeout=30))
                    nid = docker("network", "inspect", "--format", "{{.Id}}", network)
                    previous_direct = docker("run", "-d", "--pull", "never", "--network", network, "--label", "urbita.cd.auth.fixture=" + nid, "--env-file", str(env), "--mount", f"type=bind,src={keys},dst=/run/secrets,readonly", old)
                    self.addCleanup(docker, "rm", "-fv", previous_direct)
                    linux_root = "/run/desktop/mnt/host/" + root.drive[0].lower() + root.as_posix()[2:]
                    runner = """import sys,tempfile,pathlib
from agent.auth_execution import execute_fixture
from agent.auth_operation_state import load_operation
from agent.auth_candidates import discover_candidates
from agent.auth_rollback import rollback_fixture
with tempfile.TemporaryDirectory() as tmp:
    p=pathlib.Path(tmp)/'state.db'
    p.write_bytes(sys.stdin.buffer.read())
    n,r,previous,image,old,root=sys.argv[1:]
    r=int(r)
    result=execute_fixture(p,r,1,network=n,previous_fixture_id=previous,approved_image=image,env_file=pathlib.Path(root)/'auth.env',secrets_directory=pathlib.Path(root)/'keys')
    assert all(result[k] for k in ('http_ready','database_ready','identity_preserved','fixture_replaced'))
    op=load_operation(p,r,1)
    assert op['phase']=='validated',op
    assert not discover_candidates(op['identity'],r,1)
    assert rollback_fixture(p,r,1,network=n,previous_fixture_id=previous,approved_image=old)['status']=='fixture_rollback_validated'
    print('Direct execute_fixture validated and rollback verified',flush=True)
    from agent.auth_prepare_state import load_preparation,persist_preparation
    from agent.auth_reconcile import reconcile_fixture
    from unittest.mock import patch
    import subprocess,time
    base=load_preparation(p,r,1)
    for attempt in (2,3):
        persist_preparation(p,dict(base,attempt=attempt))
    kwargs=dict(network=n,previous_fixture_id=previous,approved_image=image,env_file=pathlib.Path(root)/'auth.env',secrets_directory=pathlib.Path(root)/'keys')
    with patch('agent.auth_activation.require_compatible',side_effect=RuntimeError('injected observation failure')):
        try:
            execute_fixture(p,r,2,**kwargs)
        except RuntimeError as exc:
            assert str(exc)=='injected observation failure',exc
        else:
            raise AssertionError('Failure not propagated')
    op=load_operation(p,r,2)
    assert op['phase']=='recovered',op
    assert not discover_candidates(op['identity'],r,2)
    print('Real candidate failure recovered',flush=True)
    child_code = '''import sys,time,pathlib
from unittest.mock import patch
from agent.auth_execution import execute_fixture
from agent.auth_activation import require_compatible
p,r,n,previous,image,root=sys.argv[1:]
def pause(*args):
    print("OBSERVING",flush=True)
    time.sleep(120)
    return require_compatible(*args)
with patch("agent.auth_activation.require_compatible",side_effect=pause):
    execute_fixture(pathlib.Path(p),int(r),3,network=n,previous_fixture_id=previous,approved_image=image,env_file=pathlib.Path(root)/"auth.env",secrets_directory=pathlib.Path(root)/"keys")
'''
    child=subprocess.Popen([sys.executable,'-c',child_code,str(p),str(r),n,previous,image,root],stdout=subprocess.PIPE,text=True)
    try:
        assert child.stdout.readline().strip()=='OBSERVING'
        op=load_operation(p,r,3)
        assert op['phase']=='observing',op
        assert len(discover_candidates(op['identity'],r,3))==1
        try:
            reconcile_fixture(p,r,3,network=n)
        except BlockingIOError:
            pass
        else:
            raise AssertionError('Concurrent reconciliation allowed')
        child.kill()
        child.wait(timeout=10)
        assert child.returncode<0
        assert reconcile_fixture(p,r,3,network=n)=='recovered'
        assert load_operation(p,r,3)['phase']=='recovered'
        assert not discover_candidates(op['identity'],r,3)
        print('Real executor interruption recovered',flush=True)
    finally:
        if child.poll() is None:
            child.kill(); child.wait(timeout=10)
        child.stdout.close()

"""
                    with tempfile.TemporaryDirectory() as cli_dir:
                        cli_container = docker("create", "docker:cli")
                        try:
                            docker("cp", cli_container + ":/usr/local/bin/docker", str(Path(cli_dir)/"docker"))
                            subprocess.run(["docker","run","--rm","-i","--network","none","--mount","type=bind,source=/var/run/docker.sock,target=/var/run/docker.sock","--mount",f"type=bind,source={Path.cwd()},target=/src,readonly","--mount",f"type=bind,source={cli_dir},target=/cli,readonly","--mount",f"type=bind,source={root},target={linux_root},readonly","-w","/src","-e","PYTHONDONTWRITEBYTECODE=1","python:3.14-slim","sh","-c",'cp /cli/docker /usr/local/bin/docker && chmod +x /usr/local/bin/docker && exec python -c "$0" "$@"',runner,network,str(direct_id),previous_direct,request["image"],os.environ["PREVIOUS_IMAGE"],linux_root],input=state.read_bytes(),check=True,timeout=240)
                        finally:
                            docker("rm",cli_container)
                    self.assertEqual(docker("inspect","--format","{{.State.Status}}",previous_direct),"running")


                self.assertEqual(docker("inspect", "--format", "{{.Id}} {{.State.StartedAt}} {{.Image}}", service), before)
                if os.getenv("CD_REAL_AUTH_ACTIVATE") == "1":
                    nid = docker("network", "inspect", "--format", "{{.Id}}", network)
                    previous_id = docker("run", "-d", "--pull", "never", "--network", network, "--label", "urbita.cd.auth.fixture=" + nid, "--entrypoint", "python", old, "-c", "import time; time.sleep(600)")
                    self.addCleanup(docker, "rm", "-fv", previous_id)
                    replaced = activate_fixture(state, run_id, 1, approved_image=request["image"], previous_fixture_id=previous_id, **fixture)
                    self.assertTrue(replaced["fixture_replaced"])
                    self.assertEqual(docker("inspect", "--format", "{{.State.Status}}", previous_id), "exited")
                    if os.getenv("CD_REAL_AUTH_ROLLBACK") == "1":
                        rollback_id = docker("run", "-d", "--pull", "never", "--network", network, "--label", "urbita.cd.auth.fixture=" + nid, "--env-file", str(env), "--mount", f"type=bind,src={keys},dst=/run/secrets,readonly", old)
                        self.addCleanup(docker, "rm", "-fv", rollback_id)
                        docker("stop", rollback_id)
                        recovered = rollback_fixture(state, run_id, 1, network=network, previous_fixture_id=rollback_id, approved_image=os.environ["PREVIOUS_IMAGE"])
                        self.assertEqual(recovered["status"], "fixture_rollback_validated")
                        if os.getenv("CD_REAL_AUTH_RECONCILE") == "1":
                            from agent.auth_operation_state import claim, transition
                            from agent.auth_candidates import discover_candidates
                            nid = docker("network", "inspect", "--format", "{{.Id}}", network)
                            identity = dict(network_id=nid, previous_id=rollback_id, candidate_image_id=result["staged"]["candidate_image_id"])
                            claim(state, run_id, 1, **identity)
                            transition(state, run_id, 1, "planned", "stopping")
                            docker("stop", rollback_id)
                            transition(state, run_id, 1, "stopping", "starting")
                            orphan = docker("run", "-d", "--pull", "never", "--network", nid, "--label", f"urbita.cd.auth.operation={nid}:{run_id}:1", "--entrypoint", "python", identity["candidate_image_id"], "-c", "import time; time.sleep(600)")
                            self.addCleanup(lambda: subprocess.run(["docker", "rm", "-fv", orphan], capture_output=True, timeout=30))
                            self.assertEqual(discover_candidates(identity, run_id, 1), [orphan])
                            if os.getenv("CD_REAL_AUTH_RECONCILE_LINUX") == "1":
                                runner = """import sys,tempfile,pathlib,subprocess
from agent.auth_reconcile import reconcile_fixture
from agent.auth_operation_state import load_operation
from agent.operation_lock import deployment_lock
from agent.auth_candidates import discover_candidates
d=tempfile.TemporaryDirectory()
p=pathlib.Path(d.name)/'state.db'
p.write_bytes(sys.stdin.buffer.read())
n,r=sys.argv[1:]; r=int(r)
identity=load_operation(p,r,1)['identity']
assert len(discover_candidates(identity,r,1))==1
child_code="import sys,time\\nfrom pathlib import Path\\nfrom agent.operation_lock import deployment_lock\\nfrom agent.auth_operation_state import transition\\np=Path(sys.argv[1]); r=int(sys.argv[2])\\nwith deployment_lock(Path(str(p)+'.lock')):\\n    transition(p,r,1,'starting','observing')\\n    print('R',flush=True)\\n    time.sleep(60)\\n"
child=subprocess.Popen([sys.executable,'-c',child_code,str(p),str(r)],stdout=subprocess.PIPE,text=True)
try:
    assert child.stdout.readline().strip()=='R'
    try:
        reconcile_fixture(p,r,1,network=n)
    except BlockingIOError:
        pass
    else:
        raise AssertionError('Concurrent reconciliation allowed')
    child.kill(); child.wait(timeout=10)
    assert child.returncode<0
    assert load_operation(p,r,1)['phase']=='observing'
    assert reconcile_fixture(p,r,1,network=n)=='recovered'
    assert load_operation(p,r,1)['phase']=='recovered'
    print('Full Auth reconciliation after process kill verified')
finally:
    if child.poll() is None:
        child.kill(); child.wait(timeout=10)
    child.stdout.close()
"""
                                with tempfile.TemporaryDirectory() as cli_dir:
                                    cli_container = docker("create", "docker:cli")
                                    try:
                                        docker("cp", cli_container + ":/usr/local/bin/docker", str(Path(cli_dir)/"docker"))
                                        subprocess.run(["docker","run","--rm","-i","--network","none","--mount","type=bind,source=/var/run/docker.sock,target=/var/run/docker.sock","--mount",f"type=bind,source={Path.cwd()},target=/src,readonly","--mount",f"type=bind,source={cli_dir},target=/cli,readonly","-w","/src","-e","PYTHONDONTWRITEBYTECODE=1","python:3.14-slim","sh","-c",'cp /cli/docker /usr/local/bin/docker && chmod +x /usr/local/bin/docker && exec python -c "$0" "$@"',runner,network,str(run_id)],input=state.read_bytes(),check=True,timeout=180)
                                    finally:
                                        docker("rm",cli_container)
                                self.assertEqual(discover_candidates(identity, run_id, 1), [])
                                self.assertEqual(docker("inspect", "--format", "{{.State.Status}}", rollback_id), "running")
                            else:
                                docker("rm", "-fv", orphan)
                                self.assertEqual(discover_candidates(identity, run_id, 1), [])
                                rollback_fixture(state, run_id, 1, network=network, previous_fixture_id=rollback_id, approved_image=os.environ["PREVIOUS_IMAGE"])
                        self.assertFalse(recovered["database_restored"])
                        from unittest.mock import patch
                        with patch("agent.auth_activation.require_compatible", side_effect=RuntimeError("injected compatibility failure")):
                            with self.assertRaisesRegex(RuntimeError, "injected compatibility failure"):
                                activate_fixture(state, run_id, 1, approved_image=request["image"], previous_fixture_id=rollback_id, observation_seconds=0, **fixture)
                        self.assertEqual(docker("inspect", "--format", "{{.State.Status}}", rollback_id), "running")
                        docker("exec", rollback_id, "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=3).close()")

                        if os.getenv("CD_REAL_AUTH_SESSIONS") == "1":
                            restored = rollback_fixture(state, run_id, 1, network=network, previous_fixture_id=previous, approved_image=os.environ["PREVIOUS_IMAGE"])
                            self.assertEqual(restored["status"], "fixture_rollback_validated")
                            self.assertEqual(session(previous, credentials, "check"), "session continuity verified")
                            renewed = json.loads(session(previous, rotated_credentials, "rotate"))
                            self.assertTrue(renewed["mobile"] != json.loads(rotated_credentials)["mobile"])
                            self.assertTrue(renewed["web"] != json.loads(rotated_credentials)["web"])
                            docker("rm", "-fv", previous)

            for field, value in (("AUTH_SIGNING_KEY_ID", "changed"), ("AUTH_ISSUER", "https://other.invalid"), ("AUTH_AUDIENCE", "changed")):
                with self.subTest(field=field):
                    configure(**{field: value})
                    with self.assertRaises(RuntimeError):
                        require_compatible(baseline, probe_image(new, **fixture))
            configure()
            generate_key()
            with self.assertRaises(RuntimeError):
                require_compatible(baseline, probe_image(new, **fixture))
            configure(DATABASE_URL="postgresql+psycopg://postgres:fixture@127.0.0.1:1/urbita")
            with self.assertRaises(RuntimeError):
                probe_image(new, **fixture)
            configure()
            docker("exec", db, "psql", "-U", "postgres", "-d", "urbita", "-v", "ON_ERROR_STOP=1", "-c", "ALTER TABLE users DROP COLUMN profile_photo_key")
            with self.assertRaises(RuntimeError):
                probe_image(new, **fixture)


    def shared_transition(self, root, suffix, network, old, new, session, credentials):
        import json
        from agent.auth_shared import SERVICE, SERVICES
        project = "urbita-cd-auth-test-" + suffix
        primary = root / "preview.compose.yaml"
        overlay = root / "api-update.compose.json"
        siblings = sorted(SERVICES - {SERVICE})
        services = {name: {"image": old, "entrypoint": ["python", "-c", "import time; time.sleep(900)"],
                           "healthcheck": {"disable": True}} for name in siblings}
        services[SERVICE] = {"image": os.environ["PREVIOUS_IMAGE"], "env_file": ["auth.env"],
                             "volumes": ["./keys:/run/secrets:ro"],
                             "depends_on": siblings, "healthcheck": {"interval": "2s", "retries": 30}}
        primary.write_text(json.dumps({"services": services, "networks": {
            "default": {"external": True, "name": network}}}))
        overlay.write_text(json.dumps({"services": {"api-internal": {"image": old}}}))
        common = ["docker", "compose", "-p", project, "-f", primary.name, "-f", overlay.name]

        def run(*args):
            result = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=150)
            if result.returncode:
                raise RuntimeError("Shared fixture command failed: " + args[1] + " " + args[2])
            return result.stdout.strip()

        def snapshot(name):
            cid = run(*common, "ps", "-q", name)
            self.assertRegex(cid, r"^[a-f0-9]{12,64}$")
            data = run("docker", "inspect", "--format",
                       "{{.Image}} {{.State.Status}} {{.State.StartedAt}} {{.RestartCount}}", cid)
            self.assertEqual(data.split()[1], "running")
            return cid, data

        self.assertFalse(run("docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=" + project))
        try:
            run(*common, "up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "90")
            from agent import auth_shared
            from unittest.mock import patch
            with patch.multiple(auth_shared, DIRECTORY=root, PROJECT=project):
                self.assertEqual(set(auth_shared.running_contract()), SERVICES)
            before = {name: snapshot(name) for name in siblings}
            initial, state = snapshot(SERVICE)
            self.assertEqual(state.split()[0], old)
            current = credentials
            from agent.auth_shared_release import transition, runtime_check
            phases = []
            def observe(image, container):
                nonlocal current, initial
                cid, state = snapshot(SERVICE)
                self.assertEqual(cid, container)
                self.assertNotEqual(cid, initial)
                self.assertEqual(state.split()[0], new if image == os.environ["CANDIDATE_IMAGE"] else old)
                self.assertEqual(before, {name: snapshot(name) for name in siblings})
                self.assertEqual(session(cid, current, "check"), "session continuity verified")
                renewed = session(cid, current, "rotate")
                for field in ("mobile", "web"):
                    self.assertTrue(json.loads(renewed)[field] != json.loads(current)[field])
                current, initial = renewed, cid
                if image == os.environ["CANDIDATE_IMAGE"] and "injected" not in phases:
                    phases.append("injected")
                    raise RuntimeError("Injected failure after candidate rotation")
            original = primary.read_bytes()
            with patch.multiple(auth_shared, DIRECTORY=root, PROJECT=project):
                runtime_check(os.environ["PREVIOUS_IMAGE"], os.environ["CANDIDATE_IMAGE"])
                result = transition(os.environ["PREVIOUS_IMAGE"], os.environ["CANDIDATE_IMAGE"],
                                    observe, phases.append, lambda: None)
            self.assertEqual(result, "rolled_back")
            self.assertEqual(phases, ["activating", "injected", "rolling_back", "rolled_back"])
            self.assertEqual(primary.read_bytes(), original)
            with patch.multiple(auth_shared, DIRECTORY=root, PROJECT=project):
                self.assertEqual(transition(os.environ["PREVIOUS_IMAGE"], os.environ["CANDIDATE_IMAGE"],
                                            observe, phases.append, lambda: None), "active")
                self.assertEqual(transition(os.environ["CANDIDATE_IMAGE"], os.environ["PREVIOUS_IMAGE"],
                                            observe, phases.append, lambda: None, manual_rollback=True), "rolled_back")
            self.assertEqual(phases[-4:], ["activating", "active", "rolling_back", "rolled_back"])
            self.assertEqual(primary.read_bytes(), original)
        finally:
            run(*common, "down", "--timeout", "5")
