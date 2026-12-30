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
