# Personal Agent Hub

A single-owner hub for bringing reviewed preferences, decisions, and handoffs to Codex and eligible ChatGPT clients. One VPS is the primary. Each enrolled device or integration receives its own revocable reader credential. The owner publishes memory from the VPS after reviewing the proposed change.

## Cloud deployment

The optional [cloud mode](docs/cloud.md) adds a browser workbench for MCP services, Skills, memory, documents, sources, and per-account grants. It provides a public HTTPS connection page and an OAuth MCP endpoint. Compose runs Caddy as the only public ingress. A compatible OAuth provider handles login and client registration. New Codex devices can connect by URL, complete the first OAuth login, and retrieve their approved memory, documents, and client configuration. The local operations below also support SSH-only installations.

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

Save the reader token shown once in your password manager. Use the [portable client profile](docs/clients.md#portable-codex-profile) to reuse Codex, OpenSSH, and Skills configuration on each machine. See [ChatGPT eligibility and setup](docs/clients.md#chatgpt-web) for the optional private tunnel. Your client uses its existing model and account and reads committed context when requested. The default stack requires no model provider key.

## Share a topic

Publish a reviewed Markdown file and grant the intended reader access:

```bash
python3 scripts/hub.py publish /private/handoff.md --id project-handoff
python3 scripts/hub.py scope laptop-personal --allow personal-context --allow project-handoff
python3 scripts/hub.py notes
python3 scripts/hub.py readers
```

The catalog holds up to 32 documents of up to 8 KiB each. Search and fetch use each reader's grants. New topics start with no readers. Clients can use `search` with `*` to list documents they can access. See [publishing and reader access](docs/operations.md#publish-and-manage-access) for approval, withdrawal and upgrading from the single-document release.

```text
Codex host ── OpenSSH ────────────────────────┐
                                              ├─ VPS Unix socket → read-only MCP → published context
Eligible ChatGPT / API ── OpenAI TLS tunnel ──┘                                       ↑
                                                                               owner approves
                                                                                      ↑
Operator → private Letta App Server → Letta MemFS Git repository ──────────────────────┘
```

In SSH-only mode, Letta App Server and the MCP process each run with no container network. Letta listens only on its own container loopback and uses a separate admin token. The MCP gateway serves only `search` and `fetch` over a permissioned Unix socket. It reads a publication whose documents are each tied to a MemFS Git revision and has no mount of Letta state or administrative credentials. There is no public HTTP listener, reverse proxy, database service, or generic tool execution surface. The optional connector uses outbound TLS to OpenAI and does not add an inbound port. Letta upstream supplies App Server, the local store, and MemFS. The hub supplies only the publication and tool boundary. [Letta self-hosting](https://docs.letta.com/self-hosting) · [OpenAI Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)

## Repository layout

```text
compose.yaml, .env.example     Container topology and per-host settings
client.example.toml            Portable Codex, OpenSSH, MCP, and Skills profile
compose.cloud.yaml, cloud/     Optional Caddy HTTPS and cloud deployment topology
web/                           Owner console and Agent connection page
letta/                         Pinned-App-Server bootstrap and initial sample
gateway/                      Read-only MCP server, base image, hashed Python lock
scripts/                       Operator CLI, Codex adapter, optional OpenAI tunnel launcher
skills/                        Portable hub-context skill
tests/                        Local integration checks and deployed smoke test
docs/                         Client setup, operating instructions, identity design, versions
```

Admin responsibilities, SSH restrictions, approvals, recovery, and revocation are in the [operator runbook](docs/operations.md). The [identity design](docs/identity.md) explains account enrollment, multiple servers, and the boundary for adding another person.

## License

Personal Agent Hub is available under the [MIT License](LICENSE).
