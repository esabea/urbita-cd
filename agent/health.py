"""Post-activation checks; no bank data access or import side effects."""
import json
import os
import re
import subprocess
import time
from pathlib import Path
from agent.deployment import REFERENCE

API_PROBE = "import json,urllib.request; assert json.load(urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=5)) == {'status':'ok'}"
DB_PROBE = "from sqlalchemy import text; from urbita_finance.db import engine; c=engine.connect(); assert c.execute(text('SELECT 1')).scalar_one()==1; c.close()"

def check(directory: Path, image: str, image_id: str, observation_seconds=30):
    if not directory.is_absolute() or not REFERENCE.fullmatch(image) or not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
        raise ValueError("Invalid health check target")
    if not 0 <= observation_seconds <= 300:
        raise ValueError("Invalid observation interval")
    env = dict(os.environ, IMAGE=image)
    compose = ["docker", "compose", "--project-name", "urbita-finance",
               "--profile", "prepared", "--env-file", ".env", "-f", "compose.yaml"]
    override = directory / "cd-image.compose.yaml"
    if override.is_file():
        compose += ["-f", str(override)]
    def run(args):
        result = subprocess.run(args, cwd=directory, env=env, capture_output=True,
                                text=True, timeout=30, check=False)
        if result.returncode:
            raise RuntimeError("Finance readiness check failed")
        return result.stdout.strip()
    def snapshot():
        result = {}
        for service in ("finance", "importer"):
            cid = run(compose + ["ps", "-q", service])
            if not re.fullmatch(r"[a-f0-9]{12,64}", cid):
                raise RuntimeError("Missing or ambiguous container")
            state = json.loads(run(["docker", "inspect", "--format", "{{json .}}", cid]))
            if state["Image"] != image_id or state["State"]["Status"] != "running":
                raise RuntimeError("Unexpected container image or state")
            if service == "finance" and state["State"].get("Health", {}).get("Status") != "healthy":
                raise RuntimeError("Finance Docker health check failed")
            result[service] = (cid, state["RestartCount"], state["State"]["StartedAt"])
        return result
    before = snapshot()
    run(compose + ["exec", "-T", "finance", "python", "-c", API_PROBE])
    for service in ("finance", "importer"):
        run(compose + ["exec", "-T", service, "python", "-c", DB_PROBE])
    time.sleep(observation_seconds)
    if snapshot() != before:
        raise RuntimeError("Container restarted or changed during observation")
    run(compose + ["exec", "-T", "finance", "python", "-c", API_PROBE])
    return {"api_ready": True, "database_ready": True,
            "importer_database_ready": True, "stable_during_observation": True,
            "import_cycle_verified": False}
