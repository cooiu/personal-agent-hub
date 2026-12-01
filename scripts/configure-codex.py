#!/usr/bin/env python3
"""Print a secret-free Codex MCP table to review and merge into config.toml."""

import argparse
import re


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="personal_agent_hub")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--token-env", default="PERSONAL_AGENT_HUB_TOKEN")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", args.name):
        parser.error("--name must be a simple TOML table key")
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535")
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", args.token_env):
        parser.error("--token-env must be an uppercase environment variable name")
    print(f'''[mcp_servers.{args.name}]
url = "http://127.0.0.1:{args.port}/mcp"
bearer_token_env_var = "{args.token_env}"
enabled_tools = ["search", "fetch"]
default_tools_approval_mode = "prompt"
startup_timeout_sec = 10
tool_timeout_sec = 15''')


if __name__ == "__main__":
    main()
