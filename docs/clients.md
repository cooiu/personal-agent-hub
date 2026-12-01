# Connect clients

For URL-based onboarding and per-account OAuth, use the [cloud deployment guide](cloud.md). This page covers the original SSH and Secure MCP Tunnel profiles.

## Local Codex

1. Enroll a reader with `python3 scripts/hub.py enroll laptop-personal` on the VPS. Save its token. Verify the VPS SSH host key out of band and install your device's SSH public key. For a read-only SSH account, see [SSH access](operations.md#ssh-access).
2. On the Codex host, keep this SSH session open. Adjust the VPS user, host, and absolute path to match your checkout.

   ```bash
   ssh -NT -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes \
     -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
     -L 127.0.0.1:8765:/srv/personal-agent-hub/runtime/socket/mcp.sock hub-reader@your-vps
   ```

3. On that same host, run `python3 scripts/configure-codex.py`. Review its output and merge the table into `${CODEX_HOME:-$HOME/.codex}/config.toml`. Use `--name`, `--port` and `--token-env` for another hub. Keep a single table per name. If you already manage dotfiles with chezmoi `2.74.2`, update its source, review `chezmoi diff`, and apply the Codex file. Git stores the environment variable name and local URL. The token stays in a local secret manager.
4. Supply the token to the Codex process. For example, from a private shell with tracing off, paste it at a hidden prompt and start the CLI:

   ```bash
   read -rsp 'Hub reader token: ' PERSONAL_AGENT_HUB_TOKEN
   printf '\n'
   export PERSONAL_AGENT_HUB_TOKEN
   codex mcp list
   codex
   unset PERSONAL_AGENT_HUB_TOKEN
   ```

5. In Codex, check `/mcp` and ask it to fetch document `personal-context` or search for a granted topic. Approve the prompted read. The CLI, IDE extension, and desktop Codex surface share MCP configuration on the same Codex host. Launch a GUI client with the appropriate environment if its normal launcher does not inherit it. Hosted Codex sessions need an independent supported connection because their `127.0.0.1` is a different machine. [Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp)

Optional skill installation from an already reviewed revision of this repository:

```bash
npx --yes skills@1.9.1 add . --list
npx --yes skills@1.9.1 add . --skill hub-context --agent codex --global --copy
```

Pin the Git revision used on each client. Review any third-party `SKILL.md` and bundled scripts before installing. Each host enrolls its own credential; the skill is source-controlled and can be installed independently. [Vercel Skills CLI](https://github.com/vercel-labs/skills/blob/v1.9.1/docs/commands.md)

## Portable Codex profile

Copy `client.example.toml` to `client.local.toml` and enter the VPS host, Unix account and socket path. The profile holds settings and environment variable names. Store device-specific token values in a password manager. Keep distinct tokens for each device and optional MCP server.

```bash
cp client.example.toml client.local.toml
# Edit client.local.toml, then render the settings for review.
python3 scripts/configure-codex.py --profile client.local.toml --format codex
python3 scripts/configure-codex.py --profile client.local.toml --format ssh
python3 scripts/configure-codex.py --profile client.local.toml --format skills
```

Merge the rendered Codex tables and OpenSSH `Host` entry into your configurations. Put the SSH entry before broad `Host *` rules. Reuse the reviewed profile and rendered snippets in your private dotfiles or chezmoi source. Verify the SSH host key out of band and run `ssh -NT personal-hub`, using the alias from the profile. Load this device's token before starting Codex. To install the selected built-in skills, explicitly run `python3 scripts/configure-codex.py --profile client.local.toml --install-skills`. This delegates installation to Vercel Skills CLI. [OpenSSH configuration](https://man.openbsd.org/ssh_config.5) · [Vercel Skills CLI](https://github.com/vercel-labs/skills/blob/v1.9.1/docs/commands.md) · [chezmoi configuration management](https://www.chezmoi.io/user-guide/command-overview/)

Optional `[mcp_servers.NAME]` tables in the profile describe reviewed HTTPS Streamable HTTP services. Set the approved `enabled_tools` explicitly. Leave `token_env` absent to use the server's supported OAuth flow locally, where applicable. The adapter rejects inline URL credentials, query strings and shared token variable names and sets confirmation prompts for every configured server. The local Codex runtime connects to these services directly. Manage hosted ChatGPT plugins through ChatGPT. [Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp)

## ChatGPT web

The supported route for a private custom MCP connection is **ChatGPT web → Plugins → + → Add custom MCP server → Tunnel**, subject to account and workspace controls. OpenAI documents full custom MCP for Business and Enterprise/Edu and read/fetch custom MCP access for Pro. Check that your account can create the plugin and select the tunnel. OpenAI's guidance does not establish arbitrary personal custom MCP support across consumer plans. If your account doesn't offer the feature, use local Codex or paste only the specific context you want to share in the chat. This is on-demand tool retrieval. The private document has no clickable citation URL. Built-in Memory, chat history sync, and Company Knowledge remain separate product features. [ChatGPT support and plan restrictions](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt) · [Plugin setup](https://developers.openai.com/plugins/deploy/connect-chatgpt)

Once you have approved using OpenAI for this document, configure the optional private connection:

1. In OpenAI Platform, create or select a Secure MCP Tunnel. Associate it with only the intended Platform organization and ChatGPT workspace or account context. Creating it needs Tunnels Read + Manage. Give the runtime key and plugin creator Tunnels Read + Use. Restrict plugin access to the owner or an explicitly approved group. The tunnel identity is a routing identifier.
2. Install the pinned `tunnel-client-runtime` binary on the VPS as a separate unprivileged service account in the reader group. Give that account only Unix socket access and two private `0600`/`0400` files containing the Platform runtime key and the hub token from `python3 scripts/hub.py enroll openai-private --kind tunnel --allow project-handoff`. Select a topic you have published and approved for this workspace. Keep the latter out of the chat, plugin form, service argv, and source tree.
3. Start `scripts/run-openai-tunnel.sh TUNNEL_ID /absolute/mcp.sock /absolute/runtime-api-key /absolute/hub-reader-token` under that account. It polls OpenAI over verified outbound HTTPS and forwards only to the local Unix socket. `tunnel-client` supplies the dedicated upstream credential from the file. Check its loopback readiness endpoint at `127.0.0.1:9967/readyz`. For a persistent service, supervise the launcher as the same account with `Restart=on-failure` and a read-only service config. Restrict VPS egress for the service to DNS and the documented OpenAI HTTPS endpoint through your firewall or egress proxy.
4. In ChatGPT, add the private plugin with **Connection: Tunnel** and **Authentication: No authentication** for this owner-only setup. This selection refers to the app-level OAuth option. The route still depends on OpenAI tunnel/workspace permissions and the server's separate upstream credential. For a wider audience, introduce per-user OAuth before expanding access. Confirm discovery shows only read-only `search` and `fetch`. Start a new chat, choose the plugin by name, and request a harmless fixture. Confirm the returned value and the named reader log entry. Remove the plugin or revoke the tunnel token to disable access.

ChatGPT web is a hosted client. It cannot use a loopback URL on your laptop or the Codex config. A plugin published for public distribution has different requirements, including a public HTTPS endpoint. This private deployment uses no public endpoint. Tunnel and plugin access should be checked for each account; an association does not grant custom-MCP eligibility. [Secure MCP Tunnel permissions and transport](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) · [Tunnel static headers and socket binding](https://github.com/openai/tunnel-client/blob/v0.0.21/docs/configuration.md) · [ChatGPT plugin authentication](https://developers.openai.com/plugins/build/auth)

## OpenAI developer API

The Responses API is separate from ChatGPT subscriptions and Plugins. An authorized Platform application can use the Responses API MCP tool with `tunnel_id`. For a deliberately public, TLS-protected remote MCP server, `server_url` is the alternative. The hub ships only the private route. Your backend service uses its own authorized OpenAI API key and implements user approval for each `mcp_approval_request`. The following is the tool object within a Responses create request for a compatible model:

```json
{
  "type": "mcp",
  "server_label": "personal_agent_hub",
  "tunnel_id": "tunnel_0123456789abcdef0123456789abcdef",
  "allowed_tools": ["search", "fetch"],
  "require_approval": "always"
}
```

Use an associated Platform organization and verify access with a tool listing and a harmless approved `fetch` before sending real memory. The application's API key authenticates to OpenAI. The hub reader token belongs only to the tunnel runtime for this path. When building a different remote OAuth MCP integration, `authorization` is the resource server access token sent per request. [OpenAI Responses MCP guide](https://developers.openai.com/api/docs/guides/tools-connectors-mcp) · [Responses request schema](https://developers.openai.com/api/reference/resources/responses/methods/create)
