"""Read-only baseline for the running production Auth container."""
import re
import subprocess
from agent.auth_compatibility import PROBE, parse_probe
from agent.auth_planning import plan_auth


def baseline(directory, project, candidate):
    if str(directory) != "/opt/urbita-auth/production" or project != "urbita-auth-production":
        raise ValueError("Unexpected production target")

    def run(*args):
        result = subprocess.run(["docker", *args], capture_output=True,
                                text=True, timeout=90, check=False)
        if result.returncode:
            raise RuntimeError("Production Auth baseline failed")
        return result.stdout.strip()

    def container():
        cid = run("ps", "--no-trunc", "-q", "--filter",
                  "label=com.docker.compose.project=" + project,
                  "--filter", "label=com.docker.compose.service=auth")
        if not re.fullmatch(r"[a-f0-9]{64}", cid):
            raise RuntimeError("Expected one production Auth container")
        return cid

    before = plan_auth(directory, candidate, project=project)
    cid = container()
    if run("inspect", "--format", "{{.Image}}", cid) != before["previous_image_id"]:
        raise RuntimeError("Production Auth image changed")
    if run("inspect", "--format", '{{index .Config.Labels "com.docker.compose.project.working_dir"}}', cid) != str(directory):
        raise RuntimeError("Production Auth directory changed")
    result = parse_probe(run("exec", "--env", "PYTHONDONTWRITEBYTECODE=1",
                             "--env", "PGOPTIONS=-c default_transaction_read_only=on",
                             cid, "python", "-c", PROBE))
    if container() != cid or plan_auth(directory, candidate, project=project) != before:
        raise RuntimeError("Production Auth changed during baseline")
    return {"container_id": cid, "image_id": before["previous_image_id"],
            "compatibility": result}
