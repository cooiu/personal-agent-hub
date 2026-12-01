"""Render a reviewed Streamable HTTP server for Codex."""

import json


def mcp_table(name: str, url: str, tools: list[str], token_env: str | None) -> str:
    rows = [f"[mcp_servers.{name}]", f"url = {json.dumps(url, ensure_ascii=False)}"]
    if token_env is not None:
        rows.append(f"bearer_token_env_var = {json.dumps(token_env)}")
    rows.extend((f"enabled_tools = {json.dumps(tools)}", 'default_tools_approval_mode = "prompt"',
                 "startup_timeout_sec = 10", "tool_timeout_sec = 15"))
    return "\n".join(rows)
