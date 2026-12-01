#!/usr/bin/env python3
"""Generate reviewed Codex and OpenSSH config from a portable client profile."""

import argparse
import ipaddress
import json
import os
import re
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
NAME = r"[A-Za-z][A-Za-z0-9_-]{0,63}"
TOKEN_ENV = r"[A-Z][A-Z0-9_]{0,63}"
DEFAULT_CODEX = {"name": "personal_agent_hub", "port": 8765, "token_env": "PERSONAL_AGENT_HUB_TOKEN"}


def checked(value, pattern: str, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(f"Invalid {label}.")
    return value


def port(value, minimum: int, label: str) -> int:
    if type(value) is not int or not minimum <= value <= 65535:
        raise ValueError(f"{label} must be between {minimum} and 65535.")
    return value


def fields(table, *, required: set[str], optional: set[str], label: str):
    if not isinstance(table, dict) or not required <= table.keys() or table.keys() - required - optional:
        raise ValueError(f"Invalid or unexpected fields in {label}.")


def codex_settings(settings: dict) -> dict:
    fields(settings, required=set(), optional=set(DEFAULT_CODEX), label="codex")
    result = DEFAULT_CODEX | settings
    checked(result["name"], NAME, "Codex MCP name")
    checked(result["token_env"], TOKEN_ENV, "token environment variable name")
    port(result["port"], 1024, "Local forward port")
    return result


def ssh_settings(settings: dict) -> dict:
    fields(settings, required={"alias", "host", "user", "remote_socket"}, optional={"port"}, label="ssh")
    checked(settings["alias"], NAME, "SSH host alias")
    hostname = checked(settings["host"], r"[A-Za-z0-9:.\-]{1,253}", "SSH hostname or IP address")
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        labels = hostname.removesuffix(".").split(".")
        if not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", part) for part in labels):
            raise ValueError("Invalid SSH hostname or IP address.") from None
    checked(settings["user"], r"[A-Za-z_][A-Za-z0-9_-]{0,63}", "SSH user")
    remote = checked(settings["remote_socket"], r"/[A-Za-z0-9_./-]{1,106}", "absolute remote Unix socket path")
    if PurePosixPath(remote).as_posix() != remote or ".." in PurePosixPath(remote).parts:
        raise ValueError("Use a normalized absolute path for the remote Unix socket.")
    return settings | {"port": port(settings.get("port", 22), 1, "SSH server port")}


def remote_servers(servers, hub: dict) -> dict:
    if not isinstance(servers, dict) or len(servers) > 20:
        raise ValueError("mcp_servers must be a table with at most 20 HTTPS servers.")
    token_envs = {hub["token_env"]}
    for name, entry in servers.items():
        checked(name, NAME, "MCP server name")
        if name == hub["name"]:
            raise ValueError("An extra MCP server conflicts with the hub name.")
        fields(entry, required={"url", "enabled_tools"}, optional={"token_env"}, label=f"mcp_servers.{name}")
        url = checked(entry["url"], r"https://[^\s?#]{1,1000}", f"HTTPS URL for {name}")
        try:
            parsed = urlsplit(url)
            remote_port = parsed.port
        except ValueError:
            raise ValueError(f"Invalid HTTPS MCP endpoint for {name}.") from None
        if (not parsed.hostname or parsed.username is not None or parsed.password is not None
                or "\\" in url or any(ord(char) < 32 or ord(char) == 127 for char in url)
                or remote_port == 0):
            raise ValueError(f"Use an HTTPS MCP endpoint without credentials, query, or fragment for {name}.")
        tools = entry["enabled_tools"]
        if not isinstance(tools, list) or not 1 <= len(tools) <= 64:
            raise ValueError(f"Provide an explicit tool allowlist for {name}.")
        for tool in tools:
            checked(tool, r"[A-Za-z0-9_.-]{1,128}", f"tool name for {name}")
        if len(set(tools)) != len(tools):
            raise ValueError(f"Duplicate enabled tool for {name}.")
        if "token_env" in entry:
            variable = checked(entry["token_env"], TOKEN_ENV, f"token environment variable name for {name}")
            if variable in token_envs:
                raise ValueError("Use a different token environment variable for each server.")
            token_envs.add(variable)
    return servers


def load_profile(path: Path) -> dict:
    with path.open("rb") as handle:
        contents = handle.read(65_537)
    if len(contents) > 65_536:
        raise ValueError("Client profile exceeds 64 KiB.")
    data = tomllib.loads(contents.decode())
    fields(data, required={"ssh"}, optional={"codex", "mcp_servers", "skills"}, label="client profile")
    hub = codex_settings(data.get("codex", {}))
    ssh = ssh_settings(data["ssh"])
    servers = remote_servers(data.get("mcp_servers", {}), hub)
    skills = data.get("skills", ["hub-context"])
    if not isinstance(skills, list) or not 1 <= len(skills) <= 20:
        raise ValueError("Specify one or more bundled skills.")
    for name in skills:
        checked(name, r"[a-z][a-z0-9-]{0,63}", "skill name")
        manifest = ROOT / "skills" / name / "SKILL.md"
        if manifest.resolve() != manifest or not manifest.is_file():
            raise ValueError(f"Unknown bundled skill {name}.")
    if len(set(skills)) != len(skills):
        raise ValueError("Duplicate skill in client profile.")
    return {"codex": hub, "ssh": ssh, "servers": servers, "skills": skills}


def mcp_table(name: str, url: str, tools: list[str], token_env: str | None) -> str:
    rows = [f"[mcp_servers.{name}]", f"url = {json.dumps(url, ensure_ascii=False)}"]
    if token_env is not None:
        rows.append(f"bearer_token_env_var = {json.dumps(token_env)}")
    rows.extend((f"enabled_tools = {json.dumps(tools)}", 'default_tools_approval_mode = "prompt"',
                 "startup_timeout_sec = 10", "tool_timeout_sec = 15"))
    return "\n".join(rows)


def render_codex(hub: dict, servers: dict) -> str:
    tables = [mcp_table(hub["name"], f"http://127.0.0.1:{hub['port']}/mcp", ["search", "fetch"], hub["token_env"])]
    for name, config in sorted(servers.items()):
        tables.append(mcp_table(name, config["url"], config["enabled_tools"], config.get("token_env")))
    return "\n\n".join(tables)


def render_ssh(hub: dict, ssh: dict) -> str:
    return f'''Host {ssh["alias"]}
    HostName {ssh["host"]}
    User {ssh["user"]}
    Port {ssh["port"]}
    StrictHostKeyChecking yes
    PreferredAuthentications publickey
    ExitOnForwardFailure yes
    ServerAliveInterval 30
    ServerAliveCountMax 3
    ForwardAgent no
    ForwardX11 no
    RequestTTY no
    LocalForward 127.0.0.1:{hub["port"]} {ssh["remote_socket"]}'''


def skills_command(names: list[str]) -> list[str]:
    return ["npx", "--yes", "skills@1.9.1", "add", str(ROOT), "--skill", *names,
            "--agent", "codex", "--global", "--copy", "--yes"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--format", choices=("codex", "ssh", "skills"), default="codex")
    action.add_argument("--install-skills", action="store_true", help="Install the selected bundled skills with Vercel Skills CLI")
    parser.add_argument("--name")
    parser.add_argument("--port", type=int)
    parser.add_argument("--token-env")
    args = parser.parse_args()
    overrides = {key: getattr(args, key) for key in DEFAULT_CODEX if getattr(args, key) is not None}
    try:
        if args.profile is None:
            if args.format != "codex" or args.install_skills:
                parser.error("--profile is required for SSH or Skills setup")
            print(render_codex(codex_settings(overrides), {}))
            return
        if overrides:
            parser.error("Put name, port, and token_env in the profile when using --profile")
        profile = load_profile(args.profile)
        if args.install_skills:
            subprocess.run(skills_command(profile["skills"]), check=True, env=os.environ | {"DISABLE_TELEMETRY": "1"})
        elif args.format == "ssh":
            print(render_ssh(profile["codex"], profile["ssh"]))
        elif args.format == "skills":
            print(shlex.join(skills_command(profile["skills"])))
        else:
            print(render_codex(profile["codex"], profile["servers"]))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"configure-codex: {error}")


if __name__ == "__main__":
    main()
