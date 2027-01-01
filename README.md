# Urbita CD

The restricted executor deploys Finance and shared Auth on Contabo.
GitHub Actions publishes signed requests without SSH. Production changes
require explicit host approval. Use the [executor runbook](deploy/restricted-executor.md)
and [shared Auth recovery instructions](deploy/auth-operations.md).

## Flow

The manual workflow validates an immutable production CI tag. The dispatcher
polls GitHub Issues and forwards issue numbers. The privileged executor
independently checks the signature, workflow provenance and expiry, claims
each request once in SQLite, and reports the result on its issue. Never
infer deployment success from publication alone or replay interrupted work.

## Installation

Follow the cutover checklist before starting the socket and dispatcher.
Check the installed executor revision before using new operations. Shipping
a workflow does not update the VPS, and installing an executor does not
publish a workflow.

## Isolated tests

### Auth compatibility integration test (local Docker)

Run from the repository root in PowerShell with Docker Desktop in Linux container mode. Authenticate to GHCR using `docker login ghcr.io -u esabea` and a classic PAT with read:packages if required. Never put the token in the repository.

```powershell
$env:CD_REAL_AUTH_TEST='1'
$env:PREVIOUS_IMAGE='ghcr.io/esabea/urbita-auth@sha256:92e5f1d7e27d330a8cdea4c6940fbd9b4b08a94dc1e9b5d70ef9a27c8a98e83b'
$env:CANDIDATE_IMAGE='ghcr.io/esabea/urbita-auth@sha256:91ad12bc0b14307371ab7ff3a5dd6d41be45209f3fee93f60651a909498af55f'
docker pull $env:PREVIOUS_IMAGE
docker pull $env:CANDIDATE_IMAGE
docker pull postgres:17
python -m unittest discover -s tests/integration -p test_real_auth.py -v
```

The digests above are the two production publications used for the initial validation; substitute the relevant immutable digests for subsequent releases. The test creates a disposable PostgreSQL instance, synthetic schema and data, test-only RSA keys and an internal Docker bridge. It verifies connectivity to a control endpoint from a separate bridge and rejects connectivity from the internal bridge. A network-unreachable error during this negative test is expected. It checks compatibility and rejects missing columns, unreachable PostgreSQL and changes to RSA, kid, issuer or audience. Temporary containers and networks are removed on completion. The schema fixture is generated from Auth models, not the actual API migration history; session continuity and the full activation/rollback cycle require separate tests. No production database or VPS is contacted.

### Auth PREPARE (fixture validation only)

`agent.auth_prepare.prepare_auth` accepts an Auth request, an absolute deployment directory, the Compose project, an isolated fixture network, an environment file and a test secrets directory. Optionally supply `state_db` to persist the result in SQLite.

The sequence is: inspect the healthy running Auth container and its immutable image; inspect the internal bridge; verify the candidate manifest in GHCR; stage the previous image under a request-specific rollback tag and pull the candidate by digest; compare the two images against the fixture; recheck the deployment and network identity; persist the result if requested.

The `auth_preparations` table stores a JSON record keyed by workflow run ID and attempt. Identical writes are idempotent; conflicting records are rejected. The status is `fixture_validated` and `activation_enabled` is always false. These records are not production activation authorizations. Use a protected local database path; the caller owns filesystem access controls and request authorization.

To exercise PREPARE with the official images, use the preceding integration test instructions and additionally set:

```powershell
$env:CD_REAL_AUTH_PREPARE='1'
python -m unittest discover -s tests/integration -p test_real_auth.py -v
```

The integration test creates a disposable healthy container labelled as the Auth Compose service, stages both official images, verifies the persisted result and checks that container ID, start time and image remain unchanged. It refuses to run if an existing matching Auth service is running. The fixture uses synthetic PostgreSQL data and test RSA material; it does not start the actual Auth HTTP service or validate the real production configuration. The test removes its temporary containers, networks and rollback tag. Downloaded images remain cached.

PREPARE does not execute migrations, restore shared identity tables, change running containers or enable queue execution. Production configuration validation, authorization, exclusive activation, session continuity and reconciliation remain separate implementation stages.

Initial local validation: 103 unit tests passed; the opt-in integration test with the two official GHCR digests passed in 26.797 seconds.

### Auth ACTIVATE (isolated fixture only)

Set `CD_REAL_AUTH_ACTIVATE=1` and `CD_REAL_AUTH_SESSIONS=1` in addition to the real Auth PREPARE test flags to exercise candidate HTTP readiness, schema and signing compatibility, stable container identity, isolated replacement, and mobile/web session renewal across official images. The fixture uses synthetic sessions and does not contact Firebase. Replacement requires an explicitly labelled previous container on the exact internal network. The candidate is removed after observation; the previous fixture remains stopped. This is not a production Compose deployment. See the shared release runbook for production controls. No shared identity schema is restored.

### Auth ROLLBACK (isolated fixture only)

Set `CD_REAL_AUTH_ROLLBACK=1` together with the PREPARE, ACTIVATE and SESSIONS integration flags. The rollback validates the approved previous image, local rollback tag, container identity and isolated network before restarting the retained fixture. HTTP readiness and the read-only database/JWKS compatibility probe must pass. Activation failures after stopping the previous fixture trigger recovery; the original activation error remains a failure even if recovery succeeds. Recovery failure is reported separately. Real-image tests inject a compatibility failure and verify recovery, and rotate mobile and web refresh tokens across candidate activation and rollback. No database restoration or shared identity migration is performed.

This is not production Compose rollback. Recovery requires the retained container; deletion, interrupted operations, ambiguous Docker command outcomes, durable recovery state and queue reconciliation are not covered by this block. This test does not grant production permissions.

### Auth isolated operation journal and reconciliation (block 6)

`agent.auth_execution.execute_fixture` uses a POSIX exclusive journal lock and a durable SQLite operation claim. Phases are persisted before stop, start, observation and cleanup. Duplicate claims and unresolved operations for the same previous container are rejected. `agent.auth_reconcile.reconcile_fixture` uses the same lock, verifies the isolated network and candidate identity, removes only a uniquely labelled matching candidate, and validates rollback without restoring shared identity tables. Ambiguous or failed recovery is blocked for manual review. Finance retains its existing schema and service-specific reconciliation; lock and compare-and-set validation primitives are shared.

Scope: disposable fixtures only. This fixture does not use the production queue. The journal must be protected by the caller and all cooperating operations must use the same journal path. The real Docker/POSIX test exercises actual candidate cleanup and previous-container restart with a substituted rollback callback; full Auth HTTP, database, signing identity and session checks are covered separately by the real Auth integration test.

### Auth integral fixture validation (block 7)

With the immutable images above cached locally, also cache `python:3.14-slim` and `docker:cli`. On Windows with Docker Desktop Linux mode, enable all opt-in checks:

```powershell
foreach ($flag in @('TEST','PREPARE','ACTIVATE','SESSIONS','ROLLBACK','RECONCILE','RECONCILE_LINUX','EXECUTE_LINUX')) { Set-Item "Env:CD_REAL_AUTH_$flag" '1' }
$env:PYTHONDONTWRITEBYTECODE='1'
python -m unittest discover -s tests/integration -p test_real_auth.py -v
```

The Linux runner uses a native temporary SQLite journal and POSIX lock, with the Docker CLI and local daemon socket. Docker socket access is privileged; run only on a trusted disposable test host. The suite validates direct journalled execution, rollback, injected observation failure, forced executor termination, concurrent reconciliation rejection and actual recovery. Separate real-image checks validate synthetic web/mobile session renewal. No production database, migrations or VPS access is involved.  Local validation on 2026-12-31: full opt-in integration passed in 104.568 seconds, 128 regression tests passed, and the queried fixture resource filters returned no leftovers. Downloaded images remain cached.

## Shared Auth production requests

Use the service urbita-auth. CD_AUTH_READ_TOKEN must have read access to
the source repository. Enable CD_AUTH_DRY_RUN_ENABLED for inspection and
CD_AUTH_SHARED_PREPARE_ENABLED for staging. The shared executor uses the
existing VPS operations lock. Stopped rollback containers protect images
from cleanup. Never start, remove or prune these pins during the release
window. See [Auth operations](deploy/auth-operations.md).

## Manual ACTIVATE authorization for Finance and Auth

Production activation is disabled by default. The workflow publishes a
request only. A successful workflow run does not mean the service was deployed.

1. Dispatch prepare for an immutable production build. Wait for the agent result
   to be delivered. A successful eligible preparation supplies an image reference
   and a public confirmation code. The code is a correlation value, not a secret.
2. Within 30 minutes start a new manual deploy.yml run on main. Select activate,
   the same service and build tag. Supply the CD PREPARE run ID and attempt,
   exact full image reference and confirmation code. A rerun is rejected.
3. Review the protected production environment and signed request. The worker
   requires a successful matching manual workflow and a local validated service
   plus the service-specific enable flag. Shared Auth has its own gate.
4. The worker reserves each preparation once in SQLite. A newer completed
   PREPARE invalidates earlier approvals for that service. After interruption
   inspect the journal before preparing again. Never edit approval records.

Finance requires equal Alembic revisions, verified backup and isolated restore.
It repeats preparation and verifies the approved image pair and revision under
the orchestrator lock. Its journal is CD_STATE_DB with .finance appended.
Auth retains the independent production gate, shared lock, isolated evidence,
schema, key identity and rollback pin checks. Its PREPARE flags remain false.
The activation authorization is separate from those persisted staging facts.
Configure required reviewers and prevent self-review in GitHub before rollout.
Live environment protection and host privileges have not been verified here.
