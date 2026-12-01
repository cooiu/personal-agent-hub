#!/usr/bin/env python3
"""Operate the optional HTTPS deployment on an explicitly chosen VPS."""

import argparse
import fcntl
import getpass
import json
import os
import re
import stat
import subprocess
import sys
from urllib.parse import urlsplit
from urllib.request import urlopen

import hub
from cloud_auth import CloudSettings, https_url, load_identities

CLOUD_ENV = hub.ROOT / "cloud.env"
WEB = hub.RUNTIME / "cloud"
OWNER = WEB / "basic-auth" / "owner.caddy"
CADDY = "mirror.gcr.io/library/caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0"
REQUIRED = {"HUB_CLOUD_HOST", "HUB_TLS_EMAIL", "HUB_OIDC_ISSUER", "HUB_OIDC_JWKS_URL"}
ALLOWED = REQUIRED | {"HUB_OIDC_SCOPE"}


def configuration():
    values = {}
    for line in CLOUD_ENV.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            name, sep, value = line.partition("=")
            if not sep or name not in ALLOWED or name in values or not value:
                raise ValueError("Use only the distinct literal settings in cloud.env.example.")
            values[name] = value
    if not REQUIRED <= values.keys():
        raise ValueError("Set the HTTPS host, TLS email and issuer settings in cloud.env.")
    hostname = values["HUB_CLOUD_HOST"]
    labels = hostname.split(".")
    if (len(hostname) > 253 or len(labels) < 2 or labels[-1].isdigit()
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)):
        raise ValueError("HUB_CLOUD_HOST must be a lowercase public DNS name without a port.")
    if not re.fullmatch(r"[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}", values["HUB_TLS_EMAIL"]):
        raise ValueError("Invalid ACME account email.")
    values.setdefault("HUB_OIDC_SCOPE", "hub:read")
    return values, CloudSettings("https://" + hostname, values["HUB_OIDC_ISSUER"],
                                 values["HUB_OIDC_JWKS_URL"], values["HUB_OIDC_SCOPE"])


def prepare(settings):
    hub.prepare()
    hub.owned_dir(WEB, 0o700)
    for directory in ("console", "mcp", "basic-auth", "caddy-data", "caddy-config"):
        hub.owned_dir(WEB / directory, 0o700)
    hub.owned_dir(hub.IDENTITIES.parent, 0o700)
    if not hub.IDENTITIES.exists():
        hub.save_json(hub.IDENTITIES, {"issuer": settings.issuer, "subjects": {}})
    load_identities(hub.IDENTITIES, settings.issuer)


def compose(values, *args):
    base = hub.get_config()
    subprocess.run(["docker", "compose", "--env-file", str(hub.CONFIG), "--env-file", str(CLOUD_ENV),
                    "--project-directory", str(hub.ROOT), "-f", str(hub.ROOT / "compose.yaml"),
                    "-f", str(hub.ROOT / "compose.cloud.yaml"), "-p", base["COMPOSE_PROJECT_NAME"], *args],
                   cwd=hub.ROOT, env=os.environ | base | values, check=True)


def password():
    if not sys.stdin.isatty():
        raise ValueError("Set the owner password in a private interactive terminal.")
    entered = getpass.getpass("New console password: ")
    if not 20 <= len(entered.encode()) <= 72 or "\r" in entered or "\n" in entered:
        raise ValueError("Use a unique password of 20 to 72 UTF-8 bytes.")
    if entered != getpass.getpass("Repeat console password: "):
        raise ValueError("Passwords did not match.")
    result = subprocess.run(["docker", "run", "--rm", "-i", "--network", "none", "--entrypoint", "caddy",
                             CADDY, "hash-password", "--algorithm", "bcrypt"], text=True,
                            input=entered + "\n", stdout=subprocess.PIPE, check=True)
    hashed = result.stdout.strip()
    if not re.fullmatch(r"\$2[aby]\$[0-9]{2}\$[A-Za-z0-9./]{53}", hashed):
        raise ValueError("Caddy did not generate the expected bcrypt hash.")
    hub.atomic_write(OWNER, f"owner {hashed}\n".encode())
    print("Saved the password hash for browser user 'owner'. Run cloud.py deploy to apply it.")


def doctor(settings):
    issuer = urlsplit(settings.issuer)
    base = f"{issuer.scheme}://{issuer.netloc}"
    endpoints = (settings.issuer.rstrip("/") + "/.well-known/openid-configuration",
                 base + "/.well-known/oauth-authorization-server" + issuer.path.rstrip("/"))
    for endpoint in endpoints:
        try:
            with urlopen(endpoint, timeout=5) as response:
                data = response.read(65_537)
                if response.geturl() != endpoint or len(data) > 65_536:
                    raise ValueError("Unexpected redirect or oversized authorization metadata.")
                metadata = json.loads(data)
                break
        except OSError:
            continue
    else:
        raise ValueError("Unable to read HTTPS authorization metadata from the configured issuer.")
    if not isinstance(metadata, dict) or metadata.get("issuer") != settings.issuer or metadata.get("jwks_uri") != settings.jwks_url:
        raise ValueError("Issuer or JWKS URL does not match authorization metadata.")
    for field in ("authorization_endpoint", "token_endpoint"):
        https_url(metadata.get(field))
    methods = metadata.get("code_challenge_methods_supported")
    if not isinstance(methods, list) or "S256" not in methods:
        raise ValueError("The issuer must advertise S256 PKCE.")
    client_methods = metadata.get("token_endpoint_auth_methods_supported")
    if metadata.get("registration_endpoint"):
        https_url(metadata["registration_endpoint"])
    elif not (metadata.get("client_id_metadata_document_supported") is True
              and isinstance(client_methods, list) and "none" in client_methods):
        raise ValueError("URL-only Codex setup requires DCR or public-client CIMD at the issuer.")
    print("Authorization discovery, JWKS URL, PKCE and client-registration metadata match the cloud configuration.")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "password", "doctor", "deploy", "status"))
    command = parser.parse_args().command
    values, settings = configuration()
    if command == "doctor":
        doctor(settings)
        return
    if not os.getuid() or hub.RUNTIME.is_symlink():
        raise ValueError("Use a dedicated non-root operator and an operator-owned runtime directory.")
    if command in {"password", "deploy", "status"}:
        hub.require_local_docker()
    hub.RUNTIME.mkdir(mode=0o700, exist_ok=True)
    with (hub.RUNTIME / "operator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prepare(settings)
        if command == "prepare":
            print("Cloud runtime prepared. Configure the owner password before deploying.")
        elif command == "password":
            password()
        elif command == "status":
            compose(values, "ps")
        else:
            info = OWNER.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("Create a private owner password file with cloud.py password.")
            compose(values, "config", "--quiet")
            hub.deploy()
            compose(values, "up", "-d", "--build", "--wait", "--wait-timeout", "120", "console", "cloud_mcp", "edge")
            compose(values, "restart", "edge")
            print(f"Console: {settings.origin}/admin\nAgent setup: {settings.origin}/connect")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"cloud: {error}")
