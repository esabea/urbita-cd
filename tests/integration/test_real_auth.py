"""Disposable Auth compatibility integration; explicit opt-in, local Docker only."""
import os
import secrets
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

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
                self.assertEqual(docker("inspect", "--format", "{{.Id}} {{.State.StartedAt}} {{.Image}}", service), before)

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
