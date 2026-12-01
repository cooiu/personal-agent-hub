# VPS operator runbook

This runbook covers internal Letta and the SSH-only installation. For the public HTTPS endpoint and browser console, use the [cloud deployment guide](cloud.md).

## Install and initialize

Use a patched Linux VPS with at least 2 GiB RAM and local persistent storage. Install Docker Engine and Compose from official packages or the pinned Compose release, and verify `docker compose version`. Install Git, Python 3.12+, and OpenSSH. Use an operator account with local Docker access. Keep the checkout on an owner-controlled path with no writable ancestor for other accounts. Do not use a remote Docker context or mount the Docker socket into a container. If you need private repository hosting, create it separately and push only tracked files.

Set the VPS security group and host firewall to allow SSH from your admin addresses or a management VPN. Disable root and password-based SSH after verifying key-based access in a separate session. Keep 4500, 8765, 9967 and the optional connector health listener closed to the internet. There are no published container ports. The stack does not install packages, alter SSH or the firewall, or write outside the checkout during initialization. [Docker Engine installation](https://docs.docker.com/engine/install/) · [Docker Compose installation](https://docs.docker.com/compose/install/linux/)

Run `python3 scripts/hub.py prepare`, review the generated `.env`, then run `python3 scripts/hub.py deploy`. `prepare` creates the ignored runtime tree, mode-protected credentials and empty reader registry. `deploy` verifies the Compose configuration, starts and checks Letta, creates or reuses the tagged memory agent, commits the initial sample on first run, and starts the gateway. On repeated deploys it requires the existing agent and confirms the publication still matches the recorded commit. Runtime App Server access requires the separate token mounted from `runtime/admin/letta-token` and a process inside its container namespace.

To protect data at rest, use encrypted VPS storage where available and age-encrypted offsite backups. Keep the repository and infrastructure inventory private. A VPS operator, Docker administrator, or hosting provider with disk access can read unencrypted running state. Local Compose logs are rotated. Log access is privileged and current reader names can reveal device or account associations. Keep logging free of chat bodies, transcripts, tokens, and debug header dumps.

## SSH access

For a separately enrolled read-only SSH account, place just that account and the operator in a dedicated group, for example `hub-readers`. Set `HUB_SOCKET_GID` to its numeric GID, start a fresh operator login to pick up group membership, then rerun `prepare` and `deploy` before enrolling clients. Give the group directory traversal on parent paths to the checkout, for example with a narrow POSIX ACL. It needs traverse access through `runtime` and `runtime/socket`, and the gateway socket grants it read/write connection access. Letta data, the admin directory and the reader registry remain owner-only. Restart the gateway after changing its group and verify the socket ownership. For a single operator Unix account, the default GID works as provided.

If you administer sshd, you can confine a dedicated reader account to local Unix-socket forwarding. Put a tailored `Match` block in your sshd configuration. On systems with a global `DisableForwarding` setting, check the effective configuration for this user.

```sshconfig
Match User hub-reader
    AuthenticationMethods publickey
    AllowTcpForwarding no
    AllowStreamLocalForwarding local
    AllowAgentForwarding no
    X11Forwarding no
    PermitTunnel no
    PermitTTY no
    MaxSessions 0
```

Validate with `sshd -t` and check the effective rule with `sshd -T -C user=hub-reader,host=your-vps,addr=192.0.2.10` using your real test source IP. Apply configuration manually with an operator session kept open. `MaxSessions 0` blocks shell, login and subsystem sessions while allowing forwarding. Unix socket forwarding relies on the account's filesystem permissions. Protect other host sockets independently, keep this user out of Docker, and avoid unrelated group memberships. Use a distinct public key per host. [OpenSSH client forwarding](https://man.openbsd.org/ssh.1) · [OpenSSH server settings](https://man.openbsd.org/sshd_config)

## Publish and manage access

Write reviewed Markdown files of up to 8,192 UTF-8 bytes. Store drafts outside the tracked source tree. `publish FILE` still publishes the default `personal-context` document at `hub-context.md` in Letta MemFS. `publish FILE --id project-alpha` publishes a separate document at `hub-notes/project-alpha.md`. IDs use lowercase letters, digits and hyphens, and must start with a letter. The catalog supports 32 published documents. Use `notes` to view each ID and its Letta revision.

```bash
python3 scripts/hub.py publish /private/handoff.md --id project-handoff
python3 scripts/hub.py enroll build-server --allow project-handoff
python3 scripts/hub.py scope laptop-personal --allow personal-context --allow project-handoff
python3 scripts/hub.py readers
```

Publishing shows the recipient labels and proposed diff before asking for confirmation. On a publication interruption, rerun with the same file and ID. The gateway keeps the previous publication until the approved content is projected. A Git commit made separately in MemFS does not publish a draft. Each reader can search and fetch only granted documents. `scope` replaces the entire grant list after approval and `scope READER --none` clears it. A new topic starts with zero grants. Existing credentials from the first release and new credentials enrolled without `--allow` retain access to `personal-context` only.

`withdraw ID` removes a topic from the gateway and removes its grants, after confirmation. Reusing the ID requires explicit grants again. The default `personal-context` stays in the catalog. Use `revoke NAME` to invalidate the whole credential. Existing responses, Git history and backups can retain earlier text. A full purge is a separate manual retention operation. For a lost SSH key, remove the public key on the host and end its existing sessions.

### Upgrade a single-document installation

Take a backup with your existing release before changing the checkout. Switch to the new reviewed revision and run `python3 scripts/hub.py deploy` to rebuild the gateway before publishing topics or changing grants. The new gateway can read the original snapshot and registry in place. The first new publication or grant edit writes the corresponding updated format. To return to the first release after that point, use the pre-upgrade archive in a fresh deployment. Old archives can also be restored with the new release.

## Back up and recover

1. Generate an age identity on a trusted separate machine using `age-keygen -o /private/recovery-identity.txt`. Put only its public recipient on the VPS and keep the private identity separately in the recovery vault. An age recipient is public and can be used by anyone to encrypt, so keep independent record of archive provenance and checksums.
2. Create a private backup directory and run `python3 scripts/hub.py backup <age-public-recipient> backups/hub-YYYY-MM-DD.tar.gz.age`. It verifies the publication, stops Letta for a consistent disk snapshot, streams the archive through age, and starts Letta again when it was running. The gateway can serve the last verified publication during the backup. Upload the encrypted archive to separate storage and record its checksum, the checked-out Git revision and the source host. The archive includes Letta state, the publication with each document’s revision, and the private cloud management catalog (classifications, source links, and MCP and Skills configuration). It excludes the reader registry, admin token, SSH keys, runtime API keys, cloud OAuth grants and management credentials, and `.env`.
3. On a recovery target, use a fresh checkout at the same code pin and a unique Compose project name. Run `prepare` and configure the operator UID/GID and socket group. Do not run `deploy` before restore. Bring the private age identity to the trusted recovery host only for the recovery window.
4. Run `python3 scripts/hub.py restore /private/hub-YYYY-MM-DD.tar.gz.age /private/recovery-identity.txt`. Verify the archive source and approve the named empty destination in the terminal. It validates the encrypted archive, recorded Letta commit, and any management catalog before adopting the state. Then run `deploy`, compare the Letta revision, issue fresh credentials and perform the client smoke test. Existing Docker containers or populated destination state cause restore to refuse. If a test archive fails validation the target remains recoverable.
5. Rehearse restore before depending on the first backup. Pick an interval that meets your recovery point objective, keep backups off-host and rotate them using your chosen retention policy. When migrating the primary, follow [the server identity plan](identity.md#one-owner-multiple-accounts-and-servers).

## Verify and troubleshoot

With a valid holder's credential in `PERSONAL_AGENT_HUB_TOKEN`, run on the VPS as the operator or reader:

```bash
python3 scripts/hub.py status   # operator only
python3 tests/smoke.py runtime/socket/mcp.sock --id personal-context --expect 'Personal Agent Hub is ready.'
```

The live smoke checks gateway readiness, rejects an unauthenticated request, initializes MCP, verifies the read-only tool list and fetches a known document. Use a current harmless marker after replacing the sample. Test from each actual client execution environment. In Codex, `/mcp` should list the hub and a fetch should return the same revision. In a permitted ChatGPT web account, confirm plugin discovery, fetch a harmless fixture and inspect the integration's reader label in gateway logs. When checking exposure, verify that Compose publishes no ports and that unapproved remote addresses cannot access the VPS SSH port. Keep archive restore, reader revocation, and a service restart in your acceptance checklist.

For local development use Python 3.12 and the hashed requirements:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: --require-hashes -r gateway/requirements.lock
.venv/bin/python -m unittest discover -s tests -v
# Optional integration with the installed, pinned npm package and Node.js 22.23.4
bash tests/local-letta.sh /absolute/node-bin-dir /absolute/node_modules "$PWD/.venv/bin/python"
# Optional disposable project on a local Docker Engine only
bash tests/compose-local.sh
```

For Docker diagnostics, use `docker compose ps` and `docker compose logs --tail 100 letta gateway` inside the deployment checkout. A missing socket usually means the gateway failed startup, the directory permissions are wrong, or the host path is too long. A 401 means the credential is absent, mismatched, or revoked. A 421 means the caller's host header is outside the loopback allowlist. Use the documented SSH or tunnel route. If Letta is unhealthy, inspect `/readyz` from inside the container and confirm the user, token file and writable state path. If an upgrade fails, recover using the prior pin and a verified backup on a fresh target.
