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

## Manual reconciliation

Use service urbita-auth, mode reconcile, the same candidate build tag, and
the original CD PREPARE run ID and attempt. The worker must separately allow
CD_AUTH_RECONCILE_ENABLED=1. Version 2 signs the PREPARE identity together with
the new request identity, expiry, mode and digest. Finance stays on version 1.

Inspect auth_production_staging and auth_release_events locally. A started
preparation requires inspection of the original container, rollback pin and
candidate digest. Never replay a claimed request. Interrupted activating or
rolling_back phases become blocked on reconciliation. A blocked record prevents
further mutation. Preserve the journal and request a reviewed recovery plan.
Do not prune pins, restore PostgreSQL, migrate identity tables or rotate keys.

## Before any production cutover

- Confirm the actual Compose directory, project, auth-only service, effective
  environment, secrets mount, infrastructure network, running digest and health.
  Compare configuration with the approved deployment files. The new Auth CI
  no longer distributes compose.yaml or deploy.sh. Provision them separately.
- Verify access from inside the systemd sandbox. ProtectSystem=strict and
  StateDirectory do not by themselves allow writes to the legacy locks under
  /opt. Auth opens existing locks read-only and obtains exclusive nonblocking Linux flock. Missing locks fail closed. Verify both existing lock files are regular, owned by urbita-cd and
  mode 0600 with exactly one hard link. Keep the same inodes and lock order. Do not grant broad directory
  write access or bypass ownership validation.
- Require fresh independently approved evidence for the exact image pair,
  schema, baseline container, compatibility fingerprint and rollback pin.
  Verify session continuity and configuration stability before enabling any
  mutation. Activation requires a PREPARE less than 30 minutes old and a successful
  isolated probe for the staged pair. The worker checks freshness again before
  recording the transition. Older records without a timestamp require a new
  PREPARE. Rollback uses the current active journal entry and a new signed
  request, independently of the original PREPARE age. Unknown phases block
  operation. The production approval mechanism is intentionally unfinished.
- ACTIVATE would require the candidate digest. ROLLBACK would require the previous
  digest and the current successful activation. Both use only the auth service,
  no build, no pull and no dependencies. The hard gate remains closed even if
  environment flags are set. ACTIVATE is visible for request validation. ROLLBACK is not offered.
- Retiring the shared SSH job also stops automatic staging deployments.
  Arrange a staging replacement before adopting that branch if required.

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
