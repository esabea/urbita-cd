"""Queue discovery without access to the Docker socket or release credentials."""
import os
import socket
import time

from agent import metrics
from agent.poller import api

SOCKET = "/run/urbita-cd-executor.sock"


def notify(number):
    if type(number) is not int or not 0 < number < 2**63:
        raise ValueError("Invalid issue")
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(3600)
        client.connect(SOCKET)
        client.sendall(str(number).encode("ascii"))
        client.shutdown(socket.SHUT_WR)
        return client.recv(16) == b"done"


def scan(token, floor, seen):
    for page in range(1, 21):
        issues = api(f"/issues?state=open&per_page=100&page={page}", token)
        for issue in issues:
            number = issue["number"]
            if number <= floor:
                return
            if number in seen or "pull_request" in issue or not issue["title"].startswith("CD "):
                continue
            if notify(number):
                seen.add(number)
        if len(issues) < 100:
            return


def main():
    if os.geteuid() == 0 or os.access("/var/run/docker.sock", os.W_OK):
        raise SystemExit("Unprivileged dispatcher required")
    token = os.environ.pop("CD_DISCOVERY_TOKEN")
    floor = int(os.environ["CD_FIRST_ISSUE_AFTER"])
    if floor <= 0 or not token:
        raise SystemExit("Invalid dispatcher configuration")
    port = int(os.getenv("CD_METRICS_PORT", "0"))
    if port:
        metrics.start(port)
    seen = set()
    while True:
        try:
            scan(token, floor, seen)
            metrics.poll_success()
        except Exception:
            metrics.increment("urbita_cd_github_errors_total")
        time.sleep(30)


if __name__ == "__main__":
    main()
