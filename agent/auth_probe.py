"""Execute compatibility probes in isolated test containers."""
import re
import subprocess
from pathlib import Path
from agent.auth_compatibility import PROBE, parse_probe, require_compatible

def probe_image(image_id, *, network, env_file, secrets_directory):
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
        raise ValueError("Immutable local image ID required")
    if not re.fullmatch(r"urbita-cd-auth-test-[a-f0-9]{16}", network):
        raise ValueError("Isolated Auth test network required")
    env_file, secrets_directory = Path(env_file), Path(secrets_directory)
    if not env_file.is_absolute() or not secrets_directory.is_absolute():
        raise ValueError("Absolute fixture paths required")
    result = subprocess.run([
        "docker", "run", "--rm", "--pull", "never", "--network", network,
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
