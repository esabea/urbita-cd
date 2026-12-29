"""Minimal Prometheus exposition, local-only by default."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
import time

_lock = Lock()
_values = {
    "urbita_cd_last_poll_timestamp_seconds": 0,
    "urbita_cd_github_errors_total": 0,
    "urbita_cd_dry_runs_success_total": 0,
    "urbita_cd_dry_runs_failure_total": 0,
}

def increment(name):
    with _lock:
        _values[name] += 1

def poll_success():
    with _lock:
        _values["urbita_cd_last_poll_timestamp_seconds"] = time.time()

def render():
    with _lock:
        return "".join("# TYPE " + name + (" counter" if name.endswith("_total") else " gauge") + "\n" + name + " " + str(value) + "\n" for name, value in _values.items())

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/metrics":
            self.send_error(404)
            return
        body = render().encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

def start(port):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server
