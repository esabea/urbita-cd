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
Shared Auth PREPARE is disabled by default. Before setting
CD_AUTH_SHARED_PREPARE_ENABLED=1, verify /var/lib/vps-operations/operation.lock is the
shared deployment lock. The executor requires the existing root:root 0700
directory and root:root 0644 single-link regular file. It takes an exclusive
nonblocking flock without creating or changing any file. The separate
standalone Auth locks are unchanged. Never run independent deployment or
image cleanup tools that do not coordinate with the VPS lock during PREPARE.
The executor compares the shared Compose model throughout staging, checks
the running Auth baseline and compares offline schema contracts and synthetic
tokens. No activation approval is issued. Review interrupted staging manually.
The standalone Auth definition must never be applied to this project.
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

Finance requires CD_FINANCE_PREPARE_ID=RUN-ATTEMPT matching the delivered
one-use preparation and both verified image references. The VPS operations
lock covers revalidation, activation, observation and any immediate rollback.
Remove temporary write access and activation settings after the operation.

## Shared Auth rehearsal

On a disposable Docker host, pull postgres:17 and the two immutable Auth
images. Set PREVIOUS_IMAGE and CANDIDATE_IMAGE to their digest references.
Set CD_REAL_AUTH_TEST=1, CD_REAL_AUTH_SESSIONS=1 and CD_REAL_AUTH_SHARED=1.
Leave the standalone activation, rollback and preparation switches unset.
Run python -B -m unittest discover -s tests/integration -p test_real_auth.py.

The test uses a private network, synthetic credentials, a temporary key
and a disposable PostgreSQL instance. It replaces only auth-internal and
then restores the original image with Compose. It checks access tokens,
rotates mobile and web refresh tokens across both transitions and verifies
the two placeholder containers retain their IDs, start times and restart
counts. These placeholders do not exercise API or worker business logic.
Passing this rehearsal never grants production activation.


## Shared Auth release procedure

The restricted executor uses agent.auth_shared_release. Keep the following
settings absent by default. Never enable Finance and Auth activation together.

1. Rehearse the exact pair as above. Verify the running identity, immutable
   images, current Compose hashes, signing key mount and rollback pin. Keep
   the existing VPS operations lock and the executor private state.
2. Enable CD_AUTH_SHARED_APPROVAL=1 for a fresh signed PREPARE with shared
   preparation enabled. Check its delivered result and verified image pair.
   An older staging record without a shared inventory is insufficient.
3. Remove the approval switch. Only for the approved release, bind
   CD_AUTH_PREPARE_ID to RUN-ATTEMPT and set CD_AUTH_VERIFIED_PREVIOUS and
   CD_AUTH_VERIFIED_CANDIDATE to the two exact digest references. Require
   CD_FINANCE_ACTIVATE_ENABLED=0. Enable CD_AUTH_SHARED_ACTIVATE_ENABLED=1
   in a temporary executor override. Keep the dispatcher read-only.
4. Send a separate ACTIVATE with the exact image and receipt within 30
   minutes of PREPARE. The executor checks the current baseline again and
   updates only the single literal digest in preview.compose.yaml. Compose
   runs only auth-internal with --no-deps, --no-build and --pull never.
5. Check the delivered result and shared_auth_events in the private SQLite
   state. A successful release ends in active. A verified automatic recovery
   ends in rolled_back. A timeout, blocked state or unfinished transition
   requires manual review. Do not retry or edit the journal to bypass it.
   Inspect both image IDs, rendered configuration, live public identity
   and sibling container IDs before choosing a recovery action.
6. After the operation has stopped, remove temporary write access and
   activation settings, reload systemd, restart only the idle executor and
   verify the closed gate. Preserve the journal and rollback pin. No step
   runs a database migration or restores the shared identity database.
