"""Local read-only Finance preflight. No remote command execution."""
import argparse
import re
import subprocess
from pathlib import Path
import os

IMAGE = re.compile(r"ghcr\.io/esabea/urbita-finance@sha256:[a-f0-9]{64}")

def verify_registry(image, directory):
    """Check remote manifest without pulling image layers or changing containers."""
    if not IMAGE.fullmatch(image):
        raise ValueError("Invalid Finance digest")
    result = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", "--raw", image],
        cwd=directory, capture_output=True, timeout=60, check=False,
    )
    if result.returncode:
        raise RuntimeError("GHCR manifest unavailable or registry authentication failed")
    import hashlib
    if hashlib.sha256(result.stdout).hexdigest() != image.rsplit(":", 1)[1]:
        raise RuntimeError("GHCR manifest digest mismatch")

def inspect(directory: Path, image: str):
    if not IMAGE.fullmatch(image):
        raise ValueError("Invalid Finance digest")
    if not directory.is_absolute():
        raise ValueError("Absolute Compose directory required")
    for name in (".env", "compose.yaml", "secrets/migration.env"):
        if not (directory / name).is_file():
            raise ValueError("Missing required file: " + name)
    env = dict(os.environ, IMAGE=image)
    compose = ["docker", "compose", "--project-name", "urbita-finance-production",
               "--env-file", ".env", "-f", "compose.yaml"]
    def run(args):
        result = subprocess.run(args, cwd=directory, env=env, capture_output=True,
                                text=True, timeout=60, check=False)
        if result.returncode:
            raise RuntimeError("Docker inspection failed")
        return result.stdout.strip()
    verify_registry(image, directory)
    run(compose + ["config", "--quiet"])
    services = run(compose + ["config", "--services"]).splitlines()
    for service in ("finance", "importer"):
        if service not in services:
            raise ValueError("Missing service: " + service)
        cid = run(compose + ["ps", "-q", service])
        if not re.fullmatch(r"[a-f0-9]{12,64}", cid):
            raise ValueError("Expected one running container: " + service)
        status = run(["docker", "inspect", "--format", "{{.State.Status}}", cid])
        if status != "running":
            raise ValueError("Container not running: " + service)
        if service == "finance":
            health = run(["docker", "inspect", "--format",
                          "{{if .State.Health}}{{.State.Health.Status}}{{end}}", cid])
            if health != "healthy":
                raise ValueError("Finance not healthy")
    return "Finance preflight passed; no deployment performed"

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    print(inspect(args.directory, args.image))

if __name__ == "__main__":
    main()
