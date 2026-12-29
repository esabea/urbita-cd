"""Local read-only Finance preflight. No remote command execution."""
import argparse
import re
import subprocess
from pathlib import Path
import os

IMAGE = re.compile(r"ghcr\.io/esabea/urbita-finance@sha256:[a-f0-9]{64}")

def inspect(directory: Path, image: str):
    if not IMAGE.fullmatch(image):
        raise ValueError("Invalid Finance digest")
    if not directory.is_absolute():
        raise ValueError("Absolute Compose directory required")
    def run(args):
        result = subprocess.run(args, capture_output=True,
                                text=True, timeout=60, check=False)
        if result.returncode:
            raise RuntimeError("Docker inspection failed")
        return result.stdout.strip()
    for service in ("finance", "importer"):
        cid = run(["docker", "ps", "-q", "--filter", "label=com.docker.compose.project=urbita-finance", "--filter", "label=com.docker.compose.service=" + service])
        if not re.fullmatch(r"[a-f0-9]{12,64}", cid):
            raise ValueError("Expected one running container: " + service)
        working_dir = run(["docker", "inspect", "--format", '{{index .Config.Labels "com.docker.compose.project.working_dir"}}', cid])
        if working_dir != str(directory):
            raise ValueError("Unexpected Compose working directory")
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
