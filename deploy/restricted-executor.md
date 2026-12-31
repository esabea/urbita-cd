# Single service account deployment boundary

This is a staged replacement. Do not install while the old worker is live.
The only deployment account is urbita-cd. The existing OS root identity runs a
small systemd socket service with access to the Docker API. Treat the executor,
its Python imports and Docker credentials as root-equivalent trusted code.

The dispatcher has only a read-only GitHub Issues token. It sends a decimal
issue number to /run/urbita-cd-executor.sock. The executor checks the peer UID,
reads that issue again from the fixed repository, verifies the signed request,
checks the workflow and stores replay protection in a private SQLite database.
No client command, image path, Compose file, environment or SQL is accepted.
An empty response or retry means delivery has not been confirmed.

## Cutover checklist

1. Drain pending results. Freeze new requests. Preserve the old unit, code,
   environment, database and backups. Review unresolved operations before
   proceeding. Do not import writable service-account state into a root process.
2. Use the same highest existing issue or PR number as CD_FIRST_ISSUE_AFTER in
   both new files. Preserve that floor across restarts. Stop the old service.
   Check the account has no docker, wheel, sudo, socket ACL or sudoers access,
   no SSH login and no writable Python imports or Compose definitions.
3. Provision discovery.env and executor.env under /etc/urbita-cd, root:root
   mode 0600, from their separate examples. Rotate keys previously accessible
   to the old worker. Provision read-only registry authentication separately in
   /etc/urbita-cd/docker. Never reuse a user-writable Docker config.
4. Use a reviewed checkout and run deploy/install.sh as root with the approved
   installation path /opt/apps/urbita/urbita-cd. Validate all three installed
   units with systemd-analyze verify. Start the socket and dispatcher only after
   confirming the account can traverse the installation path.
5. Verify the dispatcher cannot open the Docker socket. Run a fresh Finance
   dry-run. Enable Finance PREPARE separately after checking backup space and
   registry access. Inspect the result, journal and service logs. Private state
   and backups live under /var/lib/urbita-cd-executor, mode 0700. Old backups
   are not automatically deleted.
6. If validation fails, stop discovery, wait for in-flight work to finish and
   stop the socket and executor. Preserve journals. Never replay requests or
   run both workers concurrently. Review before restoring the old installation.

Finance dry-run and explicitly enabled Finance prepare are admitted.
CD_AUTH_DRY_RUN_ENABLED=1 permits a read-only comparison of the shared
Compose model. The candidate must change only the auth-internal image.
Auth currently shares urbita-internal with API and photo-worker on this host.
Do not use the standalone Auth project definition or enable mutations.
No write access to the Finance Compose directory is granted by this rollout.

## Finance activation preflight

The default unit cannot write to the Finance directory. Keep it that way until
the validated service list, the exact old and new digest references, the host
layout and the signed one-use approval have been reviewed. The environment
alone cannot authorize activation. For a future approved rollout the executor
alone needs an explicit writable Finance directory in its systemd namespace.
Keep the dispatcher isolated. Do not change directory ownership or grant
the dispatcher Docker access. Verify the current Compose image for both
services and test atomic replacement before any container is stopped.
A failed preflight consumes the approval. Prepare a new request after review.
