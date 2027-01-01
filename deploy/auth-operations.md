# Auth operations

## Current boundary

The manual workflow validates a production build tag from urbita-auth. Use
dry-run first, then prepare. A successful PREPARE records images_staged in
auth_production_staging. It never grants activation. Both compatibility_validated
and activation_enabled remain false. Never edit these fields to authorize a run.

The offline probe loads a temporary RSA key from container tmpfs through Auth's
native settings. It uses no production mounts or network. A matching schema,
JWT exchange in both directions and refresh hash checks do not certify live
credentials or the deployment environment. Only image IDs, algorithm, direction
count and a success flag are retained from this probe.

## Shared Auth manual recovery

These operations require the matching workflow on main and the matching
restricted executor on the VPS. Both are disabled by default. Do not use
the standalone Auth project or its fixture recovery scripts for urbita-internal.

For either operation, select urbita-auth, supply the original candidate CI
tag, PREPARE run ID and attempt. Start a fresh manual workflow. The executor
rejects retries. Use the result comment and the private shared_auth_events
journal to confirm the outcome.

### RECONCILE

Enable CD_AUTH_SHARED_RECONCILE_ENABLED=1 for a signed version 2 reconcile
request. Leave the confirmation and approved image fields empty. The agent
checks the delivered preparation, latest journal history, local image IDs,
rollback pin, schema contract, sibling inventory, current Compose model,
Auth identity and HTTP endpoints. It never writes Compose files or replays
a transition. It can start isolated offline schema probes. A manual review
result is not permission to proceed. Investigate interrupted, superseded
or ambiguous states without altering journal rows.

### ROLLBACK

Only a confirmed active release is eligible. Inspect the active Auth container
and record its full 64-character ID. Independently confirm the PREPARE
identity, original ACTIVATE run ID and both immutable image references.
Keep both activation gates off. Require CD_FINANCE_ACTIVATE_ENABLED=0.
Set these temporary values on the restricted executor only.

- CD_AUTH_SHARED_ROLLBACK_ENABLED=1
- CD_AUTH_PREPARE_ID=PREPARE_RUN-ATTEMPT
- CD_AUTH_ROLLBACK_ACTIVATION=ACTIVATE_RUN
- CD_AUTH_ROLLBACK_CONTAINER=FULL_CURRENT_CONTAINER_ID
- CD_AUTH_VERIFIED_PREVIOUS and CD_AUTH_VERIFIED_CANDIDATE matching the release

Grant temporary write access for atomic replacement of preview.compose.yaml
under the VPS operations lock. Leave the API override and Finance protected.
Choose rollback and enter the full previous repository@sha256 reference in
approved_image. The signed version 3 payload binds the validated candidate
and the explicit rollback target. The executor verifies both against the
journal. It replaces only auth-internal and checks the restored identity and
sibling containers. A manual rollback failure blocks further transitions
without reactivating the rejected image. Never restore the identity database.

After delivery and once idle, remove the temporary settings and write access,
reload systemd and restart only the idle executor. Verify both gates are
closed, the recorded phase is rolled_back and the previous image is pinned
in the rendered project. A timeout requires manual inspection.

## Reproduce with disposable local Docker resources

Set PREVIOUS_IMAGE and CANDIDATE_IMAGE to two distinct locally available
urbita-auth digest references. Use a disposable local Docker engine with
postgres:17, python:3.14-slim and docker:cli. Linux execution and reconciliation
tests mount the Docker socket. Never run these tests against a production engine.

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
'TEST','PREPARE','ACTIVATE','SESSIONS','ROLLBACK','RECONCILE','RECONCILE_LINUX','EXECUTE_LINUX','COMPOSE' |
  ForEach-Object { Set-Item "Env:CD_REAL_AUTH_$_" 1 }
python -B -m unittest discover -s tests/integration -p 'test_real_auth*.py'
```

The Compose fixture uses an internal network and a temporary project. Its
session tests use synthetic fixture material. The separate offline crypto probe
does not write its signing key to a host file.
