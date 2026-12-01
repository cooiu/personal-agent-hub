# Personal Agent Hub

A single-owner hub for bringing reviewed preferences, decisions, and handoffs to Codex and eligible ChatGPT clients. One VPS is the primary. Each enrolled device or integration receives its own revocable reader credential. The owner publishes memory from the VPS after reviewing the proposed change.

## Start here

On a Linux VPS you control, use a non-root operator with access to the local Docker Engine. Install Python 3.12+, Git, OpenSSH, and Docker Compose **v5.8.1**. See the [version record](docs/versions.md) for release and installation links. Use a checkout with a short absolute path, such as `/srv/personal-agent-hub`, because Linux limits Unix socket paths to 107 bytes. Read the [operator runbook](docs/operations.md) before enrolling a second Unix user or connecting ChatGPT.

```bash
# In the hub checkout on your VPS
python3 scripts/hub.py prepare
# Review .env. For additional hub instances use a unique COMPOSE_PROJECT_NAME.
python3 scripts/hub.py deploy
python3 scripts/hub.py status
python3 scripts/hub.py enroll laptop-personal
```

Save the reader token shown once in your password manager. Transfer the reviewed repository to each client machine, then follow the [Codex setup](docs/clients.md#local-codex) or check [ChatGPT eligibility and setup](docs/clients.md#chatgpt-web). The default stack requires no model provider key. Your client uses its existing model and account, and reads the hub's committed context when requested.

```text
Codex host ── OpenSSH ────────────────────────┐
                                              ├─ VPS Unix socket → read-only MCP → published context
Eligible ChatGPT / API ── OpenAI TLS tunnel ──┘                                       ↑
                                                                               owner approves
                                                                                      ↑
Operator → private Letta App Server → Letta MemFS Git repository ──────────────────────┘
```

Letta App Server and the MCP process each run with no container network. Letta listens only on its own container loopback and uses a separate admin token. The MCP gateway serves only `search` and `fetch` over a permissioned Unix socket. It reads a publication tied to a specific MemFS Git revision and has no mount of Letta state or administrative credentials. There is no public HTTP listener, reverse proxy, database service, or generic tool execution surface. The optional connector uses outbound TLS to OpenAI and does not add an inbound port. Letta upstream supplies App Server, the local store, and MemFS. The hub supplies only the publication and tool boundary. [Letta self-hosting](https://docs.letta.com/self-hosting) · [OpenAI Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)

## Repository layout

```text
compose.yaml, .env.example     Container topology and per-host settings
letta/                         Pinned-App-Server bootstrap and initial sample
gateway/                      Read-only MCP server, base image, hashed Python lock
scripts/                       Operator CLI, Codex adapter, optional OpenAI tunnel launcher
skills/                        Portable hub-context skill
tests/                        Local integration checks and deployed smoke test
docs/                         Client setup, operating instructions, identity design, versions
```

Admin responsibilities, SSH restrictions, approvals, recovery, and revocation are in the [operator runbook](docs/operations.md). The [identity design](docs/identity.md) explains account enrollment, multiple servers, and the boundary for adding another person.
