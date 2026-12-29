"""Read-only registry availability check using existing Docker credentials."""
import re
import subprocess

def verify_available(image):
    if not re.fullmatch(r"ghcr\.io/esabea/urbita-finance@sha256:[a-f0-9]{64}", image):
        raise ValueError("Invalid Finance image reference")
    result = subprocess.run(
        ["docker", "manifest", "inspect", image],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=60, check=False)
    if result.returncode != 0:
        raise RuntimeError("Registry manifest unavailable or access denied")
