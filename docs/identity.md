# Identity and isolation

## One owner, multiple accounts and servers

The configured Compose project identifies a deployment. Its single Letta `agent-local-…` ID identifies the durable memory. A reader name identifies a credential issued to one device, account/runtime combination, or OpenAI tunnel. Example labels are `laptop-personal`, `workstation-secondary`, `build-server-01`, and `chatgpt-private`. Codex and ChatGPT logins stay with the products. The owner explicitly enrolls each authorized client and records its label, purpose, account and SSH key fingerprint in their private inventory. The gateway's log records reader labels. A tunnel label identifies the integration, and individual user attribution requires the relevant OpenAI account/workspace logs.

Codex on multiple machines can read the same VPS over separately enrolled SSH keys and MCP tokens. Two accounts using the same Codex host and configuration share the configured MCP capability unless you launch them with separate OS users or separate `CODEX_HOME` directories, secret sources and reader labels. Keep personal and work material in separate hub deployments when it differs in audience. Swap a lost token by enrolling a new label, testing it, and revoking the old label. For a lost device, also remove its SSH public key and end any existing SSH sessions. The gateway checks the registry on every request.

Within a deployment the operator grants each reader an explicit set of published document IDs. The gateway applies the grants to both search and fetch. These grants are useful for limiting a device or a workspace plugin to selected memory. Holders of the same tunnel credential share those grants. The isolation boundary for another person or untrusted tenant is a separate deployment.

In [cloud mode](cloud.md), an account is identified by the trusted OAuth issuer and stable subject. The same account authorizing the Hub from multiple devices receives the same explicit document, MCP configuration, and Skills catalog grants. These grants are independent. Only enabled catalog items are served. This lets a new client enroll through the provider without transferring a static secret. Withdraw access in the console for every session belonging to that subject. The owner console has a separate credential and can revoke Agent access without changing the owner's management login.

Use one writable primary per hub. Other servers can be readers or cold recovery targets. Take a backup, restore to a new deployment, verify the recorded Letta ID and context revision, and explicitly turn off publishing and tunnel service on the old primary before opening reads on the promoted one. Re-enroll credentials at the recovery target. The MVP has no automatic replication, distributed coordination, or failover.

## Operating roles

- **Owner/operator** enrolls devices, reviews effective diffs, approves publication, selects backup recipients, and authorizes restore. Docker access is administrator-equivalent. Keep it on a dedicated operator account.
- **Codex or ChatGPT** uses local or product-approved tools for its own work and reads the published context when needed. It can draft a memory update for review.
- **Letta** owns the memory agent and the Git-backed context repository. The MVP creates that agent without running model turns or exposing Letta's shell, tool or provider surfaces. Secrets and full chats belong in their existing systems.
- **MCP gateway** reads approved documents within the caller’s grants. It rejects unauthenticated requests, ungranted document identifiers, and unrecognized methods. It holds reader token hashes and the approved snapshot. The outbound OpenAI tunnel, when enabled, holds a separately scoped Platform key and a single tunnel reader token.

## Adding another person later

Use a separate VPS or VM per untrusted tenant. Each tenant gets a private checkout, unique Compose project, dedicated host account and reader group, private state path, unique Letta agent, separate backup recipient and distinct OpenAI tunnel credentials. A shared Docker daemon and its operators are a common trust boundary. Use separate stacks on the same host only where tenants already trust the host and operator. Label and account names, or filing memories under different sections, do not enforce isolation.

A future shared service should use an established OAuth/OIDC provider and MCP resource-server validation. Resolve the tenant from verified issuer and subject, validate audience and scopes, route to the tenant's own storage and tool set, and audit the verified principal. Never route using a client-supplied Letta agent ID or an unverified tenant header. Test cross-tenant reads, writes, revocation and restore boundaries before opening a shared endpoint.
