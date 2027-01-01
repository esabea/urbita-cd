"""Build a signed issue envelope from validated workflow outputs."""
import os
import json
import hmac
import hashlib
from datetime import datetime, timezone, timedelta
from agent.requests import parse

def main():
    key = os.environ["CD_REQUEST_KEY"].encode()
    if len(key) < 32:
        raise ValueError("Request key too short")
    request = dict(version=1, service=os.environ.get("CD_SERVICE", "urbita-finance"), mode=os.environ.get("CD_MODE", "dry-run"),
                   image=os.environ["IMAGE"], run_id=int(os.environ["GITHUB_RUN_ID"]),
                   attempt=int(os.environ["GITHUB_RUN_ATTEMPT"]),
                   expires_at=(datetime.now(timezone.utc)+timedelta(minutes=30)).isoformat())
    if request["mode"] in ("activate", "rollback", "reconcile"):
        request.update(version=2, prepare_run_id=int(os.environ["CD_PREPARE_RUN"]),
                       prepare_attempt=int(os.environ["CD_PREPARE_ATTEMPT"]))
    if request["mode"] == "rollback":
        request.update(version=3, rollback_image=os.environ["CD_APPROVED_IMAGE"])
    if request["mode"] == "activate" and os.environ.get("CD_APPROVED_IMAGE") != request["image"]:
        raise ValueError("Type the exact prepared image reference")
    if request["mode"] == "activate":
        request["confirmation"] = os.environ["CD_CONFIRMATION"]
    body = json.dumps(request, separators=(",", ":"), sort_keys=True)
    parse(body)
    signature = hmac.new(key, body.encode(), hashlib.sha256).hexdigest()
    print(json.dumps({"body":body,"signature":signature}, separators=(",", ":")))

if __name__ == "__main__":
    main()
