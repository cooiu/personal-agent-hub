#!/usr/bin/env python3
"""Operator CLI. Run on the Linux VPS from a trusted, private checkout."""

import argparse
import difflib
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gateway"))
from hub_data import (AGENT_ID, MAX_CONTEXT_BYTES, READER_NAME, context_text,
                      load_readers, load_snapshot, read_bounded)

RUNTIME = ROOT / "runtime"
DATA = RUNTIME / "data"
ADMIN = RUNTIME / "admin"
READERS = RUNTIME / "readers" / "registry.json"
CONTEXT = "hub-context.md"
CONFIG = ROOT / ".env"
CONFIG_KEYS = {"COMPOSE_PROJECT_NAME", "HUB_OWNER_UID", "HUB_OWNER_GID", "HUB_SOCKET_GID"}


def atomic_write(path: Path, content: bytes):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temporary, path)
            fsync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)


def fsync_directory(path: Path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def save_json(path: Path, value: dict):
    atomic_write(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode())


def get_config() -> dict:
    values = {}
    for line in CONFIG.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            key, sep, val = line.partition("=")
            if not sep or key not in CONFIG_KEYS or key in values:
                raise ValueError("Use only the four unique literal settings from .env.example.")
            values[key] = val
    if set(values) != CONFIG_KEYS or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", values["COMPOSE_PROJECT_NAME"]):
        raise ValueError("Invalid Compose project name or incomplete .env.")
    for key in CONFIG_KEYS - {"COMPOSE_PROJECT_NAME"}:
        if not re.fullmatch(r"[1-9][0-9]{0,9}", values[key]):
            raise ValueError(f"{key} must be a non-root numeric ID.")
    if int(values["HUB_OWNER_UID"]) != os.getuid() or int(values["HUB_OWNER_GID"]) != os.getgid():
        raise ValueError("Run as the non-root UID and primary GID configured in .env.")
    if int(values["HUB_SOCKET_GID"]) not in {os.getgid(), *os.getgroups()}:
        raise ValueError("The operator must belong to HUB_SOCKET_GID.")
    return values


def owned_dir(path: Path, mode: int, group: int | None = None):
    path.mkdir(mode=mode, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError(f"Expected an operator-owned directory at {path}.")
    if group is not None and info.st_gid != group:
        os.chown(path, -1, group)
    path.chmod(mode)


def prepare():
    if not CONFIG.exists():
        if not os.getuid() or not os.getgid():
            raise ValueError("Run as a dedicated non-root operator.")
        atomic_write(CONFIG, ("COMPOSE_PROJECT_NAME=personal-agent-hub\n"
                              f"HUB_OWNER_UID={os.getuid()}\nHUB_OWNER_GID={os.getgid()}\n"
                              f"HUB_SOCKET_GID={os.getgid()}\n").encode())
    group = int(get_config()["HUB_SOCKET_GID"])
    if len(os.fsencode(RUNTIME / "socket" / "mcp.sock")) > 107:
        raise ValueError("Move the checkout to a shorter absolute path for the Unix socket.")
    owned_dir(RUNTIME, 0o710, group)
    owned_dir(RUNTIME / "socket", 0o2710, group)
    for folder in (DATA, DATA / "letta", DATA / "published", ADMIN, READERS.parent):
        owned_dir(folder, 0o700)
    token_file = ADMIN / "letta-token"
    if not token_file.exists():
        atomic_write(token_file, (secrets.token_hex(32) + "\n").encode())
    if not READERS.exists():
        save_json(READERS, {})
    for secret in (token_file, READERS):
        info = secret.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError(f"Expected an operator-owned, private file at {secret}.")
    load_readers(READERS)


def compose(*args: str, capture=False) -> str:
    cfg = get_config()
    env = dict(os.environ, **cfg)
    result = subprocess.run(
        ["docker", "compose", "--env-file", str(CONFIG), "--project-directory", str(ROOT),
         "-f", str(ROOT / "compose.yaml"), "-p", cfg["COMPOSE_PROJECT_NAME"], *args],
        check=True, cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE if capture else None,
    )
    return result.stdout.strip() if capture else ""


def require_local_docker():
    endpoint = os.environ.get("DOCKER_HOST") if not os.environ.get("DOCKER_CONTEXT") else None
    if not endpoint:
        endpoint = subprocess.check_output(["docker", "context", "inspect", "--format",
                                            "{{.Endpoints.docker.Host}}"], text=True).strip()
    if not endpoint.startswith("unix:///"):
        raise ValueError("Run this command on the hub host with a local Unix Docker endpoint.")


def managed_agent(existing_only=True) -> str:
    args = ("--existing-only",) if existing_only else ()
    agent_id = compose("exec", "-T", "letta", "node", "/opt/hub/bootstrap.cjs", *args, capture=True)
    if not AGENT_ID.fullmatch(agent_id):
        raise ValueError("The Letta bootstrap returned an invalid agent ID.")
    return agent_id


def memory_repo(data: Path, agent_id: str) -> Path:
    if not AGENT_ID.fullmatch(agent_id):
        raise ValueError("Invalid managed Letta agent ID.")
    repo = data / "letta" / "local" / "memfs" / agent_id / "memory"
    if repo.resolve() != repo or (repo / ".git").is_symlink() or not (repo / ".git").is_dir():
        raise ValueError("Letta MemFS is missing or has an unexpected layout. Inspect the pinned release.")
    return repo


def git(repo: Path, *args: str) -> bytes:
    env = {key: val for key, val in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_TERMINAL_PROMPT="0")
    return subprocess.check_output(["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null",
                                    "-c", "commit.gpgsign=false", *args], env=env)


def publish(data: Path, agent_id: str, proposed: bytes, *, initial=False):
    text = context_text(proposed)
    repo = memory_repo(data, agent_id)
    source = repo / CONTEXT
    if source.is_symlink() or (source.exists() and not source.is_file()):
        raise ValueError("Invalid context file in the Letta repository.")
    tracked = git(repo, "ls-tree", "HEAD", "--", CONTEXT)
    if tracked and (not tracked.startswith(b"100644 blob ") or not source.is_file()):
        raise ValueError("The committed context requires manual repair.")
    before = git(repo, "show", f"HEAD:{CONTEXT}") if tracked else b""
    existing = read_bounded(source, MAX_CONTEXT_BYTES) if source.exists() else b""
    if existing not in (before, proposed):
        raise ValueError("Unpublished changes exist in Letta MemFS. Review and preserve them before publishing.")
    if initial and before not in (b"", proposed):
        raise ValueError("An existing Letta context requires an explicit publish command.")
    if before != proposed:
        atomic_write(source, proposed)
        git(repo, "add", "--", CONTEXT)
        git(repo, "-c", "user.name=Personal Agent Hub", "-c", "user.email=hub@localhost", "commit",
            "--only", "-m", "Publish owner-approved personal context", "--", CONTEXT)
    revision = git(repo, "rev-parse", "HEAD").decode().strip()
    committed = git(repo, "show", f"{revision}:{CONTEXT}")
    if committed != proposed:
        raise ValueError("The Letta commit differs from the approved bytes.")
    save_json(data / "published" / "context.json", {"schema": 1, "agent_id": agent_id,
                                                   "revision": revision, "text": text})
    print(f"Published Letta revision {revision}.")


def verify_snapshot(data: Path) -> dict:
    snapshot = load_snapshot(data / "published" / "context.json")
    repo = memory_repo(data, snapshot["agent_id"])
    content = git(repo, "show", f"{snapshot['revision']}:{CONTEXT}")
    if content != snapshot["text"].encode():
        raise ValueError("Published context differs from its recorded Letta revision.")
    return snapshot


def approve(phrase: str):
    if not sys.stdin.isatty() or input(f"Type '{phrase}' to proceed: ") != phrase:
        raise ValueError("Approval declined. No change was made.")


def deploy():
    require_local_docker()
    compose("config", "--quiet")
    compose("pull", "letta")
    compose("up", "-d", "--wait", "--wait-timeout", "120", "letta")
    if (DATA / "published" / "context.json").exists():
        agent_id = managed_agent()
        if verify_snapshot(DATA)["agent_id"] != agent_id:
            raise ValueError("Published memory belongs to a different Letta agent.")
    else:
        agent_id = managed_agent(existing_only=False)
        publish(DATA, agent_id, (ROOT / "letta" / "initial-context.md").read_bytes(), initial=True)
    compose("up", "-d", "--build", "--wait", "--wait-timeout", "120", "gateway")
    print(f"Healthy. MCP socket: {RUNTIME / 'socket' / 'mcp.sock'}")


def publish_reviewed(file: Path):
    require_local_docker()
    agent_id = managed_agent()
    proposed = read_bounded(file, MAX_CONTEXT_BYTES)
    proposed_text = context_text(proposed)
    current = ""
    if (DATA / "published" / "context.json").exists():
        snapshot = verify_snapshot(DATA)
        if snapshot["agent_id"] != agent_id:
            raise ValueError("Published memory belongs to a different Letta agent.")
        current = snapshot["text"]
    print("".join(difflib.unified_diff(current.splitlines(True), proposed_text.splitlines(True),
                                       fromfile="published", tofile="proposed")), end="")
    approve(f"publish {get_config()['COMPOSE_PROJECT_NAME']}")
    publish(DATA, agent_id, proposed)


def enroll(name: str, kind: str):
    if not READER_NAME.fullmatch(name):
        raise ValueError("Use a lowercase reader name such as laptop-personal.")
    if not sys.stdout.isatty():
        raise ValueError("Enroll readers in a private interactive terminal.")
    readers = load_readers(READERS)
    if name in readers or len(readers) >= 200:
        raise ValueError("Reader already exists or the reader registry is full.")
    token = secrets.token_urlsafe(32)
    readers[name] = {"kind": kind, "sha256": hashlib.sha256(token.encode()).hexdigest()}
    save_json(READERS, readers)
    print("Save this token in your secret manager. It is displayed once.")
    print(token)


def revoke(name: str):
    readers = load_readers(READERS)
    if name not in readers:
        raise ValueError("Reader does not exist.")
    approve(f"revoke {name}")
    del readers[name]
    save_json(READERS, readers)
    print(f"Revoked {name}.")


def allowed_archive_member(info: tarfile.TarInfo, destination: str = "") -> tarfile.TarInfo:
    parts = Path(info.name).parts
    if (not parts or parts[0] not in ("letta", "published") or ".." in parts
            or (not info.isdir() and not info.isfile())):
        raise ValueError("Unexpected path or unsupported entry in Letta backup.")
    return tarfile.data_filter(info, destination) if destination else info


def backup(recipient: str, output: Path):
    if not re.fullmatch(r"age1(?:pq1)?[a-z0-9]+", recipient) or output.suffix != ".age":
        raise ValueError("Provide an age public recipient and an output ending in .age.")
    if output.exists() or DATA in output.resolve().parents:
        raise ValueError("Use a new archive path outside the Letta data tree.")
    require_local_docker()
    verify_snapshot(DATA)
    running = "letta" in compose("ps", "--status", "running", "--services", capture=True).splitlines()
    try:
        if running:
            compose("stop", "-t", "30", "letta")
        with tempfile.NamedTemporaryFile(dir=output.parent) as handle:
            proc = subprocess.Popen(["age", "-r", recipient], stdin=subprocess.PIPE, stdout=handle)
            try:
                with tarfile.open(fileobj=proc.stdin, mode="w|gz") as archive:
                    for name in ("letta", "published"):
                        archive.add(DATA / name, arcname=name, filter=allowed_archive_member)
            finally:
                proc.stdin.close()
                code = proc.wait()
            if code:
                raise ValueError("age encryption failed.")
            handle.flush()
            os.fsync(handle.fileno())
            os.link(handle.name, output)
            fsync_directory(output.parent)
    finally:
        if running:
            compose("start", "--wait", "--wait-timeout", "120", "letta")
    print(f"Encrypted backup created at {output}.")


def restore(archive_path: Path, identity: Path):
    require_local_docker()
    if compose("ps", "--all", "--quiet", capture=True) or any(
            any((DATA / folder).iterdir()) for folder in ("letta", "published")):
        raise ValueError("Restore requires a fresh checkout and a new Compose project with empty data.")
    approve(f"restore {get_config()['COMPOSE_PROJECT_NAME']}")
    with tempfile.TemporaryDirectory(dir=RUNTIME, prefix="restore-") as staging:
        stage = Path(staging)
        proc = subprocess.Popen(["age", "--decrypt", "-i", str(identity.resolve()), str(archive_path.resolve())],
                                stdout=subprocess.PIPE)
        try:
            with tarfile.open(fileobj=proc.stdout, mode="r|gz") as archive:
                archive.extractall(stage, filter=allowed_archive_member)
            # Drain to EOF so age verifies the final authenticated block.
            while proc.stdout.read(65_536):
                pass
        finally:
            proc.stdout.close()
            code = proc.wait()
        if code:
            raise ValueError("age could not authenticate and decrypt the archive.")
        verify_snapshot(stage)
        for folder in ("letta", "published"):
            (DATA / folder).rmdir()
        try:
            os.replace(stage, DATA)
            fsync_directory(RUNTIME)
        finally:
            for folder in ("letta", "published"):
                (DATA / folder).mkdir(mode=0o700, exist_ok=True)
    print("Snapshot restored. Run deploy to check Letta and reopen read access with new credentials.")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare")
    commands.add_parser("deploy")
    commands.add_parser("status")
    commands.add_parser("publish").add_argument("file", type=Path)
    add = commands.add_parser("enroll")
    add.add_argument("name")
    add.add_argument("--kind", choices=("codex", "tunnel"), default="codex")
    commands.add_parser("revoke").add_argument("name")
    save = commands.add_parser("backup")
    save.add_argument("recipient")
    save.add_argument("output", type=Path)
    recover = commands.add_parser("restore")
    recover.add_argument("archive", type=Path)
    recover.add_argument("identity", type=Path)
    args = parser.parse_args()
    if not os.getuid():
        raise ValueError("Run as a dedicated non-root operator.")
    if RUNTIME.is_symlink():
        raise ValueError("runtime must be a local directory owned by the operator.")
    RUNTIME.mkdir(mode=0o700, exist_ok=True)
    with (RUNTIME / "operator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prepare()
        if args.command == "deploy":
            deploy()
        elif args.command == "status":
            require_local_docker()
            compose("ps")
            compose("exec", "-T", "letta", "curl", "-fsS", "--max-time", "3",
                    "http://127.0.0.1:4500/readyz", capture=True)
            compose("exec", "-T", "gateway", "python", "/app/server.py", "health", capture=True)
            print(f"Letta revision {verify_snapshot(DATA)['revision']}")
        elif args.command == "publish":
            publish_reviewed(args.file)
        elif args.command == "enroll":
            enroll(args.name, args.kind)
        elif args.command == "revoke":
            revoke(args.name)
        elif args.command == "backup":
            backup(args.recipient, args.output)
        elif args.command == "restore":
            restore(args.archive, args.identity)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, EOFError, tarfile.TarError, subprocess.CalledProcessError) as error:
        sys.exit(f"hub: {error}")
