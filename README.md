# Urbita CD

Production-only pull-based deployment agent for Contabo. Pilot: Finance. No SSH from Actions, no production mutation enabled.

## Current implementation

- validate.yml checks immutable Finance release metadata from successful main CI.
- deploy.yml only invokes release validation; it does not yet enqueue requests.
- agent/preflight.py performs local read-only Compose checks.
- agent-ci.yml runs initial unit tests.

Run locally with python -m agent.preflight --directory ABSOLUTE_COMPOSE_DIRECTORY --image VERIFIED_DIGEST. Confirm the real directory and Compose project before use. The project name currently follows the existing Finance repository contract (urbita-finance-production).

## Next steps

Authenticated pull queue with independently verified workflow provenance, expiry and replay protection; persistent state; systemd installation with configurable path; GHCR verification; functional importer checks; migration safety and rollback. No deployment until these controls are validated. Docker access is privileged. Do not expose a public listener or accept arbitrary commands.
