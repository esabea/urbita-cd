# Urbita CD

Production-only pull-based deployment agent for Contabo. Pilot: Finance. No SSH from Actions. Dry-run only.

## Flow

validate.yml checks immutable Finance release metadata from successful main CI. deploy.yml publishes a signed issue after validation. The agent polls GitHub every 30 seconds, verifies HMAC and successful manual main workflow provenance, checks expiry and claims each run/attempt in SQLite before local Compose inspection. It posts a result comment. No automatic replay.

## Installation (not yet validated on Contabo)

Confirm the actual Compose directory and project name first. From a trusted separate checkout, run sudo bash deploy/install.sh /opt/apps/urbita-cd (or /opt/urbita-cd, according to actual layout). The installer does not start or enable the service. Configure /etc/urbita-cd/agent.env as root (0600). Set CD_QUEUE_TOKEN (Issues read/write and Actions read on urbita-cd), CD_REQUEST_KEY (same high-entropy secret as the protected GitHub production environment), CD_FINANCE_DIRECTORY and CD_STATE_DB. Configure CD_FINANCE_READ_TOKEN in GitHub with Finance Contents and Actions read. Restrict production environment and main branch access. Verify service user permissions to read required Compose files without broadening secret access. Docker group membership is effectively root-equivalent; systemd hardening is not a security boundary against Docker access.

After explicit review, systemctl enable --now urbita-cd.service. Inspect journalctl -u urbita-cd.service. Do not start before configuration is verified.

## Pending

Durable result delivery, issue closure, recovery of interrupted claims, GHCR verification, importer functional health, migration safety, rollback, metrics, Telegram and integration tests. No real deployment is enabled. Existing Finance CI still has its legacy SSH preparation step.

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

Set `CD_REAL_AUTH_ACTIVATE=1` and `CD_REAL_AUTH_SESSIONS=1` in addition to the real Auth PREPARE test flags to exercise candidate HTTP readiness, schema and signing compatibility, stable container identity, isolated replacement, and mobile/web session renewal across official images. The fixture uses synthetic sessions and does not contact Firebase. Replacement requires an explicitly labelled previous container on the exact internal network. The candidate is removed after observation; the previous fixture remains stopped. This is not a production Compose deployment. Failure recovery, durable activation records, reconciliation and queue integration remain disabled pending later blocks. No shared identity schema is restored.

### Auth ROLLBACK (isolated fixture only)

Set `CD_REAL_AUTH_ROLLBACK=1` together with the PREPARE, ACTIVATE and SESSIONS integration flags. The rollback validates the approved previous image, local rollback tag, container identity and isolated network before restarting the retained fixture. HTTP readiness and the read-only database/JWKS compatibility probe must pass. Activation failures after stopping the previous fixture trigger recovery; the original activation error remains a failure even if recovery succeeds. Recovery failure is reported separately. Real-image tests inject a compatibility failure and verify recovery, and rotate mobile and web refresh tokens across candidate activation and rollback. No database restoration or shared identity migration is performed.

This is not production Compose rollback. Recovery requires the retained container; deletion, interrupted operations, ambiguous Docker command outcomes, durable recovery state and queue reconciliation are not covered by this block. Production execution remains disabled.

### Auth isolated operation journal and reconciliation (block 6)

`agent.auth_execution.execute_fixture` uses a POSIX exclusive journal lock and a durable SQLite operation claim. Phases are persisted before stop, start, observation and cleanup. Duplicate claims and unresolved operations for the same previous container are rejected. `agent.auth_reconcile.reconcile_fixture` uses the same lock, verifies the isolated network and candidate identity, removes only a uniquely labelled matching candidate, and validates rollback without restoring shared identity tables. Ambiguous or failed recovery is blocked for manual review. Finance retains its existing schema and service-specific reconciliation; lock and compare-and-set validation primitives are shared.

Scope: disposable fixtures only. The queue and production activation remain disabled. The journal must be protected by the caller and all cooperating operations must use the same journal path. The real Docker/POSIX test exercises actual candidate cleanup and previous-container restart with a substituted rollback callback; full Auth HTTP, database, signing identity and session checks are covered separately by the real Auth integration test. Production Compose integration and queue authorization remain prerequisites for production enablement.

### Auth integral fixture validation (block 7)

With the immutable images above cached locally, also cache `python:3.14-slim` and `docker:cli`. On Windows with Docker Desktop Linux mode, enable all opt-in checks:

```powershell
foreach ($flag in @('TEST','PREPARE','ACTIVATE','SESSIONS','ROLLBACK','RECONCILE','RECONCILE_LINUX','EXECUTE_LINUX')) { Set-Item "Env:CD_REAL_AUTH_$flag" '1' }
$env:PYTHONDONTWRITEBYTECODE='1'
python -m unittest discover -s tests/integration -p test_real_auth.py -v
```

The Linux runner uses a native temporary SQLite journal and POSIX lock, with the Docker CLI and local daemon socket. Docker socket access is privileged; run only on a trusted disposable test host. The suite validates direct journalled execution, rollback, injected observation failure, forced executor termination, concurrent reconciliation rejection and actual recovery. Separate real-image checks validate synthetic web/mobile session renewal. No production database, migrations or VPS access is involved. Production queue and Compose activation remain disabled. Local validation on 2026-12-31: full opt-in integration passed in 104.568 seconds, 128 regression tests passed, and the queried fixture resource filters returned no leftovers. Downloaded images remain cached.

### Auth production request (preparation and reconciliation)

Select urbita-auth in the manual deploy workflow and provide the production CI tag.
Configure CD_AUTH_READ_TOKEN for release verification. Both CD_AUTH_DRY_RUN_ENABLED
and CD_AUTH_PREPARE_ENABLED default to zero. Preparation does not start Auth,
run migrations, or certify production compatibility.

The worker must acquire /opt/urbita-auth/production/.deploy.lock and
/opt/urbita-auth/.image-cleanup.lock in that order. Existing locks must satisfy
the worker ownership and mode checks; do not replace lock files while any
deployment process may hold them. The systemd filesystem restrictions and
actual VPS ownership must be reviewed before enabling preparation. No automatic
permission changes are made. Auth staging creates a stopped, networkless rollback container before pulling
the candidate. Never start it. It protects against image prune -a while retained,
but not container prune or system prune; exclude these containers from cleanup.
Activation remains disabled pending production compatibility validation.

See [Auth operations](deploy/auth-operations.md) for the manual request protocol,
local reproduction, interruption handling and host prerequisites.

## Manual ACTIVATE authorization for Finance and Auth

Production activation is disabled for both services. The workflow publishes a
request only. A successful workflow run does not mean the service was deployed.

1. Dispatch prepare for an immutable production build. Wait for the agent result
   to be delivered. A successful eligible preparation supplies an image reference
   and a public confirmation code. The code is a correlation value, not a secret.
2. Within 30 minutes start a new manual deploy.yml run on main. Select activate,
   the same service and build tag. Supply the CD PREPARE run ID and attempt,
   exact full image reference and confirmation code. A rerun is rejected.
3. Review the protected production environment and signed request. The worker
   requires a successful matching manual workflow and a local validated service
   plus the service-specific enable flag. The validated service list is empty.
4. The worker reserves each preparation once in SQLite. A newer completed
   PREPARE invalidates earlier approvals for that service. After interruption
   inspect the journal before preparing again. Never edit approval records.

Finance requires equal Alembic revisions, verified backup and isolated restore.
It repeats preparation and verifies the approved image pair and revision under
the orchestrator lock. Its journal is CD_STATE_DB with .finance appended.
Auth retains the independent production gate, existing locks, isolated evidence,
schema, key identity and rollback pin checks. Its PREPARE flags remain false.
The activation authorization is separate from those persisted staging facts.
Configure required reviewers and prevent self-review in GitHub before rollout.
Live environment protection and host privileges have not been verified here.
