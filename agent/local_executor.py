"""Root-operated Finance executor. Inspection only until activation is approved."""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import subprocess
import stat
import pwd
import tempfile
from agent.deployment import REFERENCE

DIRECTORY = Path("/opt/apps/urbita/urbita-finance")
LOCK = Path("/run/lock/urbita-finance-cd.lock")

@contextlib.contextmanager
def deployment_lock(path=LOCK):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise RuntimeError('Unsafe deployment lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)

def inspect_compose(directory=DIRECTORY, *, candidate_override=None):
    args = ["/usr/bin/docker", "compose", "--project-name", "urbita-finance",
            "--profile", "prepared", "--env-file", ".env", "-f", "compose.yaml"]
    override = directory / "cd-image.compose.yaml"
    selected = candidate_override if candidate_override is not None else override
    if selected.exists():
        args += ["-f", str(selected)]
    result = subprocess.run(args + ["config", "--format", "json"], cwd=directory,
                            env={"PATH": "/usr/bin:/bin", "HOME": pwd.getpwuid(os.geteuid()).pw_dir},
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

def persist_image(directory, image):
    """Internal primitive; caller must hold deployment_lock and authorize release."""
    if not REFERENCE.fullmatch(image):
        raise ValueError("Immutable Finance image required")
    fd, temporary = tempfile.mkstemp(prefix=".cd-image-", suffix=".yaml", dir=directory)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump({"services": {s: {"image": image} for s in ("finance", "importer")}}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        rendered = inspect_compose(directory, candidate_override=Path(temporary))
        if rendered["images"] != {s: image for s in ("finance", "importer")}:
            raise RuntimeError("Rendered image mismatch")
        os.replace(temporary, directory / "cd-image.compose.yaml")
        directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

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
