"""Read-only baseline for the running production Auth container."""
import re
import subprocess
from agent.auth_compatibility import PROBE, parse_probe
from agent.auth_planning import plan_auth


def baseline(directory, project, candidate):
    if (str(directory), project) == ("/opt/apps/urbita", "urbita-internal"):
        service = "auth-internal"
    elif (str(directory), project) == ("/opt/urbita-auth/production", "urbita-auth-production"):
        service = "auth"
    else:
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
                  "--filter", "label=com.docker.compose.service=" + service)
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


def candidate_schema_contract(image_id):
    """Extract candidate ORM requirements offline; no production mounts or env."""
    import json
    from agent.auth_compatibility import SCHEMA_CONTRACT
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
        raise ValueError("Immutable candidate image ID required")
    result = subprocess.run(["docker", "run", "--rm", "--pull", "never",
                             "--network", "none", "--read-only", "--cap-drop", "ALL",
                             "--security-opt", "no-new-privileges", "--memory", "256m",
                             "--cpus", "1", "--env", "PYTHONDONTWRITEBYTECODE=1",
                             "--entrypoint", "python", image_id, "-c", SCHEMA_CONTRACT],
                            capture_output=True, text=True, timeout=90, check=False)
    if result.returncode:
        raise RuntimeError("Candidate schema extraction failed")
    try:
        queries = json.loads(result.stdout)
        if not isinstance(queries, list) or not 0 < len(queries) <= 100:
            raise ValueError
        if any(not isinstance(q, str) or not q.startswith("SELECT ") or len(q)>20000 for q in queries):
            raise ValueError
    except (ValueError, TypeError):
        raise RuntimeError("Invalid candidate schema contract") from None
    # Evidence only. Never execute candidate-generated SQL in production.
    import hashlib
    return {"query_count": len(queries),
            "schema_fingerprint": hashlib.sha256(json.dumps(queries, sort_keys=True).encode()).hexdigest()}
