"""Read-only registry availability check using existing Docker credentials."""
from agent.staging import REFERENCES
import subprocess

def verify_available(image, *, service="urbita-finance"):
    if service not in REFERENCES or not REFERENCES[service].fullmatch(image):
        raise ValueError("Invalid service image reference")
    result = subprocess.run(
        ["docker", "manifest", "inspect", image],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=60, check=False)
    if result.returncode != 0:
        raise RuntimeError("Registry manifest unavailable or access denied")
