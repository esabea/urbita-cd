"""Execute compatibility probes in isolated test containers."""
import json
import re
import subprocess
from pathlib import Path
from agent.auth_compatibility import PROBE, parse_probe, require_compatible

def isolated_network_id(network):
    result = subprocess.run(
        ["docker", "network", "inspect", network],
        capture_output=True, text=True, timeout=15, check=False,
    )
    try:
        data = json.loads(result.stdout)
        info = data[0] if isinstance(data, list) and len(data) == 1 else {}
        network_id = info.get("Id", "")
        if (result.returncode or info.get("Name") != network
                or info.get("Internal") is not True
                or info.get("Driver") != "bridge"
                or info.get("Scope") != "local"
                or not re.fullmatch(r"[a-f0-9]{64}", network_id)):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise RuntimeError("Auth test network is not an isolated local bridge") from None
    return network_id


def probe_image(image_id, *, network, env_file, secrets_directory):
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
        raise ValueError("Immutable local image ID required")
    if not re.fullmatch(r"urbita-cd-auth-test-[a-f0-9]{16}", network):
        raise ValueError("Isolated Auth test network required")
    env_file, secrets_directory = Path(env_file), Path(secrets_directory)
    if not env_file.is_absolute() or not secrets_directory.is_absolute():
        raise ValueError("Absolute fixture paths required")
    network_id = isolated_network_id(network)
    result = subprocess.run([
        "docker", "run", "--rm", "--pull", "never", "--network", network_id,
        "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--memory", "256m", "--cpus", "1", "--env-file", str(env_file),
        "--mount", f"type=bind,src={secrets_directory},dst=/run/secrets,readonly",
        "--env", "PYTHONDONTWRITEBYTECODE=1", "--entrypoint", "python",
        image_id, "-c", PROBE
    ], capture_output=True, text=True, timeout=90, check=False)
    if result.returncode:
        raise RuntimeError("Auth container compatibility probe failed")
    return parse_probe(result.stdout)

def compare_images(previous_id, candidate_id, **fixture):
    previous = probe_image(previous_id, **fixture)
    candidate = probe_image(candidate_id, **fixture)
    require_compatible(previous, candidate)
    return candidate
