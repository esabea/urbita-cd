"""Host-side guards for the restricted Finance executor only."""
import os
from pathlib import Path
import stat
import tempfile

from agent.deployment import REFERENCE
from agent.local_executor import DIRECTORY, inspect_compose

STATE = Path("/var/lib/urbita-cd-executor/state.db")


def permitted():
    return (os.getenv("CD_FINANCE_ACTIVATE_ENABLED") == "1"
            and os.getenv("CD_PREPARE_ENABLED") == "1"
            and os.geteuid() == 0)


def _trusted(path, directory=False):
    info = path.lstat()
    correct_type = stat.S_ISDIR if directory else stat.S_ISREG
    if (not correct_type(info.st_mode) or info.st_uid != 0
            or info.st_mode & 0o022 or (not directory and info.st_nlink != 1)):
        raise RuntimeError("Untrusted Finance deployment path")


def check_host(path, directory, request, approval):
    if (not permitted() or Path(path) != STATE or Path(directory) != DIRECTORY
            or request["service"] != "urbita-finance" or request["mode"] != "activate"):
        raise RuntimeError("Finance host activation disabled")
    identity = (request.get("prepare_run_id"), request.get("prepare_attempt"))
    if (any(type(n) is not int or n <= 0 for n in identity)
            or os.getenv("CD_FINANCE_PREPARE_ID") != "%d-%d" % identity
            or identity != (approval.get("run"), approval.get("attempt"))):
        raise RuntimeError("Finance PREPARE not authorized on this host")
    old = os.getenv("CD_FINANCE_VERIFIED_PREVIOUS", "")
    new = os.getenv("CD_FINANCE_VERIFIED_CANDIDATE", "")
    if (not REFERENCE.fullmatch(old) or not REFERENCE.fullmatch(new) or old == new
            or approval["previous"] != old or approval["image"] != new or request["image"] != new):
        raise RuntimeError("Finance image pair not validated for this host")
    for parent in (*reversed(DIRECTORY.parents), DIRECTORY):
        _trusted(parent, directory=True)
    for name in ("compose.yaml", ".env"):
        _trusted(DIRECTORY / name)
    override = DIRECTORY / "cd-image.compose.yaml"
    if os.path.lexists(override):
        _trusted(override)
    if inspect_compose(DIRECTORY)["images"] != {"finance":old, "importer":old}:
        raise RuntimeError("Persisted Finance image differs from PREPARE")
    # Verify both write and atomic replacement capability before any stop.
    with tempfile.TemporaryDirectory(prefix=".cd-check-", dir=DIRECTORY) as tmp:
        first = Path(tmp) / "first"
        second = Path(tmp) / "second"
        first.touch(mode=0o600)
        second.touch(mode=0o600)
        os.replace(first, second)
