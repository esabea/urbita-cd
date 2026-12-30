"""Root-operated Finance executor. Inspection only until activation is approved."""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import subprocess
from agent.deployment import REFERENCE

DIRECTORY = Path("/opt/apps/urbita/urbita-finance")
LOCK = Path("/run/lock/urbita-finance-cd.lock")

@contextlib.contextmanager
def deployment_lock(path=LOCK):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)

def inspect_compose(directory=DIRECTORY):
    args = ["/usr/bin/docker", "compose", "--project-name", "urbita-finance",
            "--profile", "prepared", "--env-file", ".env", "-f", "compose.yaml"]
    override = directory / "cd-image.compose.yaml"
    if override.exists():
        args += ["-f", str(override)]
    result = subprocess.run(args + ["config", "--format", "json"], cwd=directory,
                            env={"PATH": "/usr/bin:/bin", "HOME": "/root"},
                            capture_output=True, text=True, timeout=60, check=False)
    if result.returncode:
        raise RuntimeError("Finance Compose validation failed")
    services = json.loads(result.stdout)["services"]
    if set(services) != {"finance", "importer"}:
        raise RuntimeError("Unexpected Finance services")
    images = {name: service["image"] for name, service in services.items()}
    if not all(REFERENCE.fullmatch(image) for image in images.values()) or len(set(images.values())) != 1:
        raise RuntimeError("Finance images must share one immutable reference")
    return {"images": images, "override_present": override.exists(), "activation_enabled": False}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["inspect"])
    parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit("Local executor requires root")
    with deployment_lock():
        print(json.dumps(inspect_compose(), sort_keys=True))

if __name__ == "__main__":
    main()
