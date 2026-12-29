# Urbita CD

Production-only pull-based deployment agent for Contabo. Pilot: Finance. No SSH from Actions. Dry-run only.

## Flow

validate.yml checks immutable Finance release metadata from successful main CI. deploy.yml publishes a signed issue after validation. The agent polls GitHub every 30 seconds, verifies HMAC and successful manual main workflow provenance, checks expiry and claims each run/attempt in SQLite before local Compose inspection. It posts a result comment. No automatic replay.

## Installation (not yet validated on Contabo)

Confirm the actual Compose directory and project name first. From a trusted separate checkout, run sudo bash deploy/install.sh /opt/apps/urbita-cd (or /opt/urbita-cd, according to actual layout). The installer does not start or enable the service. Configure /etc/urbita-cd/agent.env as root (0600). Set CD_QUEUE_TOKEN (Issues read/write and Actions read on urbita-cd), CD_REQUEST_KEY (same high-entropy secret as the protected GitHub production environment), CD_FINANCE_DIRECTORY and CD_STATE_DB. Configure CD_FINANCE_READ_TOKEN in GitHub with Finance Contents and Actions read. Restrict production environment and main branch access. Verify service user permissions to read required Compose files without broadening secret access. Docker group membership is effectively root-equivalent; systemd hardening is not a security boundary against Docker access.

After explicit review, systemctl enable --now urbita-cd.service. Inspect journalctl -u urbita-cd.service. Do not start before configuration is verified.

## Pending

Durable result delivery, issue closure, recovery of interrupted claims, GHCR verification, importer functional health, migration safety, rollback, metrics, Telegram and integration tests. No real deployment is enabled. Existing Finance CI still has its legacy SSH preparation step.
