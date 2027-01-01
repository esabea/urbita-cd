"""Root-owned systemd socket service. Accept one decimal GitHub issue ID only."""
import os
from pathlib import Path
import pwd
import re
import socket
import struct
import time

from agent.operation_lock import deployment_lock
from agent.finance_host import permitted
from agent.poller import api, authorize, process_issue, flush_results
from agent.requests import initialize, recover, known_issue, pending

STATE = Path("/var/lib/urbita-cd-executor")
DB = STATE / "state.db"
FINANCE = Path("/opt/apps/urbita/urbita-finance")


def read_number(client, uid):
    _, peer, _ = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if peer != uid:
        raise PermissionError("Unexpected peer")
    data = b""
    deadline = time.monotonic() + 3
    while len(data) < 20:
        client.settimeout(max(0, deadline - time.monotonic()))
        chunk = client.recv(20-len(data))
        if not chunk:
            break
        data += chunk
    if not re.fullmatch(rb"[1-9][0-9]{0,18}", data) or int(data) >= 2**63:
        raise ValueError("Invalid issue ID")
    return int(data)


def shared_allowed(mode):
    if mode in ("rollback", "reconcile"):
        from agent.auth_shared_recovery import allowed
        return allowed(mode)
    if mode == "activate":
        from agent.auth_shared_release import permitted as auth_permitted
        return auth_permitted()
    return ((mode == "dry-run" and os.getenv("CD_AUTH_DRY_RUN_ENABLED") == "1")
            or (mode == "prepare" and os.getenv("CD_AUTH_SHARED_PREPARE_ENABLED") == "1"))


def handle(number, token, key, floor):
    if number <= floor:
        raise ValueError("Pre-cutover issue")
    if not known_issue(DB, number):
        issue = api(f"/issues/{number}", token)
        if (issue.get("number") != number or "pull_request" in issue
                or issue.get("state") != "open"):
            raise ValueError("Open issue required")
        request = authorize(issue, token, key)
        if issue.get("title") != "CD {mode} {run_id}-{attempt}".format(**request):
            raise ValueError("Request title mismatch")
        allowed = request["mode"] in ("dry-run", "prepare") or (
            request["mode"] == "activate" and permitted())
        allowed = (request["service"] == "urbita-finance" and allowed) or (
            request["service"] == "urbita-auth" and shared_allowed(request["mode"]))
        if not allowed:
            from agent.requests import claim_with_issue, finish
            if claim_with_issue(DB, request, number):
                finish(DB, request, "Operation disabled on this host. No deployment performed.")
            flush_results(token, DB)
            return known_issue(DB, number) and not any(row[2] == number for row in pending(DB))
        process_issue(issue, request, FINANCE, DB, shared_auth=True)
    flush_results(token, DB)
    return known_issue(DB, number) and not any(row[2] == number for row in pending(DB))


def main():
    if (os.geteuid() != 0 or os.environ.get("LISTEN_PID") != str(os.getpid())
            or os.environ.get("LISTEN_FDS") != "1"):
        raise SystemExit("Expected privileged socket activation")
    uid = pwd.getpwnam("urbita-cd").pw_uid
    token = os.environ.pop("CD_QUEUE_TOKEN")
    key = os.environ.pop("CD_REQUEST_KEY").encode()
    floor = int(os.environ["CD_FIRST_ISSUE_AFTER"])
    info = STATE.lstat()
    if (not token or len(key) < 32 or floor <= 0 or info.st_uid != 0
            or info.st_mode & 0o077 or STATE.is_symlink() or not STATE.is_dir()):
        raise SystemExit("Invalid executor configuration")
    os.umask(0o077)
    with deployment_lock(STATE / "executor.lock"), socket.socket(fileno=3) as listener:
        initialize(DB)
        recover(DB)
        while True:
            client, _ = listener.accept()
            with client:
                try:
                    number = read_number(client, uid)
                    done = handle(number, token, key, floor)
                    client.sendall(b"done" if done else b"retry")
                except Exception:
                    # No exception text, process output or credentials cross this boundary.
                    pass
            time.sleep(1)


if __name__ == "__main__":
    main()
