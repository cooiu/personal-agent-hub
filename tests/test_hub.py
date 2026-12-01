import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx2
from mcp.client import ClientSession
from mcp.client.streamable_http import streamable_http_client

from client import UnixClient, call, rpc

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "gateway")]
import hub
from server import health

AGENT_ID = "agent-local-00000000-0000-4000-8000-000000000001"
TOKEN = "A" * 43
TUNNEL_TOKEN = "B" * 43
AUTH = {"Authorization": f"Bearer {TOKEN}"}
REGISTRY_FIXTURE = {"laptop": {"kind": "codex", "sha256": hashlib.sha256(TOKEN.encode()).hexdigest()},
                    "openai": {"kind": "tunnel", "sha256": hashlib.sha256(TUNNEL_TOKEN.encode()).hexdigest()}}


def start_gateway(owner, directory, snapshot, registry):
    socket_path = directory / "mcp.sock"
    env = {**os.environ, "HUB_MCP_SOCKET": str(socket_path), "HUB_PUBLISHED": str(snapshot),
           "HUB_READERS": str(registry)}
    log = owner.enterContext((directory / "gateway.log").open("w+"))
    proc = subprocess.Popen([sys.executable, str(ROOT / "gateway" / "server.py")],
                            env=env, stdout=log, stderr=log)

    def stop():
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    owner.addCleanup(stop)
    for _ in range(100):
        if health(socket_path):
            return UnixClient(socket_path)
        if proc.poll() is not None:
            break
        time.sleep(0.05)
    log.seek(0)
    raise RuntimeError(f"Gateway failed to start:\n{log.read()}")


class GatewayTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.dir = Path(temporary.name)
        self.snapshot = self.dir / "context.json"
        self.registry = self.dir / "registry.json"
        self.snapshot.write_text(json.dumps({"schema": 1, "agent_id": AGENT_ID, "revision": "f" * 40,
                                            "text": "# Notes\nRemember the Violet Notebook.\n"}))
        self.registry.write_text(json.dumps(REGISTRY_FIXTURE))
        self.client = start_gateway(self, self.dir, self.snapshot, self.registry)

    def test_only_two_read_tools_and_fetch(self):
        initialize = rpc(self.client, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                                    "clientInfo": {"name": "test", "version": "1"}}, AUTH)
        self.assertEqual(initialize.json()["result"]["protocolVersion"], "2025-03-26")
        tools = rpc(self.client, "tools/list", auth=AUTH).json()["result"]["tools"]
        self.assertEqual({tool["name"] for tool in tools}, {"search", "fetch"})
        self.assertTrue(all(tool["annotations"]["readOnlyHint"] for tool in tools))
        items = call(self.client, "search", {"query": "VIOLET notebook"}, AUTH)["results"]
        self.assertEqual(items[0]["id"], "personal-context")
        self.assertEqual(call(self.client, "search", {"query": "missing"}, AUTH)["results"], [])
        self.assertEqual(call(self.client, "fetch", {"id": items[0]["id"]}, AUTH)["metadata"]["revision"], "f" * 40)

    def test_modern_mcp_discovery_and_tunnel_credential(self):
        async def discover_and_fetch():
            transport = httpx2.AsyncHTTPTransport(uds=str(self.client.socket_path))
            async with httpx2.AsyncClient(transport=transport, headers={"X-Hub-Tunnel-Key": TUNNEL_TOKEN},
                                          timeout=5) as http:
                async with streamable_http_client("http://localhost/mcp", http_client=http) as streams:
                    async with ClientSession(streams[0], streams[1]) as session:
                        await session.discover()
                        listing = await session.list_tools()
                        self.assertEqual({item.name for item in listing.tools}, {"search", "fetch"})
                        result = await session.call_tool("fetch", {"id": "personal-context"})
                        self.assertIn("Violet Notebook", result.structured_content["text"])

        asyncio.run(discover_and_fetch())

    def test_authentication_channels_and_revocation(self):
        self.assertEqual(rpc(self.client, "tools/list", auth={}).status_code, 401)
        self.assertEqual(rpc(self.client, "tools/list", auth={"Authorization": "Bearer wrong"}).status_code, 401)
        self.assertEqual(rpc(self.client, "tools/list", auth={"X-Hub-Tunnel-Key": TOKEN}).status_code, 401)
        self.assertEqual(rpc(self.client, "tools/list", auth={"Authorization": f"Bearer {TUNNEL_TOKEN}"}).status_code, 401)
        self.assertEqual(rpc(self.client, "tools/list", auth={"X-Hub-Tunnel-Key": TUNNEL_TOKEN}).status_code, 200)
        self.registry.write_text("{}")
        self.assertEqual(rpc(self.client, "tools/list", auth=AUTH).status_code, 401)
        self.registry.write_text('[]')
        self.assertEqual(rpc(self.client, "tools/list", auth=AUTH).status_code, 503)

    def test_scope_origins_and_path_traversal(self):
        self.assertEqual(rpc(self.client, "tools/list", auth={**AUTH, "Origin": "https://other.example"}).status_code, 403)
        self.assertEqual(rpc(self.client, "tools/list", auth={**AUTH, "Host": "untrusted.example"}).status_code, 421)
        for name, arguments in [("fetch", {"id": "../../admin/letta-token"}), ("delete", {"id": "personal-context"})]:
            result = rpc(self.client, "tools/call", {"name": name, "arguments": arguments}, AUTH).json()
            self.assertTrue("error" in result or result["result"]["isError"])
        self.assertEqual(self.client.get("/v1/models").status_code, 404)

    def test_health_does_not_disclose_content(self):
        ok = self.client.get("/healthz")
        self.assertEqual((ok.status_code, ok.text, ok.headers["cache-control"]), (200, "ready\n", "no-store"))
        self.snapshot.unlink()
        self.assertEqual(self.client.get("/healthz").status_code, 503)


class OperatorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)
        (self.data / "published").mkdir()
        self.repo = self.data / "letta" / "local" / "memfs" / AGENT_ID / "memory"
        self.repo.mkdir(parents=True)
        hub.git(self.repo, "init", "-q", "-b", "main")
        hub.git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "--allow-empty", "-qm", "Seed")

    def test_publish_is_retryable_and_preserves_other_files(self):
        (self.repo / "other.md").write_text("Unrelated staged metadata")
        hub.git(self.repo, "add", "other.md")
        hub.publish(self.data, AGENT_ID, b"One\n", initial=True)
        first = hub.verify_snapshot(self.data)["revision"]
        hub.publish(self.data, AGENT_ID, b"One\n")
        self.assertEqual(hub.verify_snapshot(self.data)["revision"], first)
        self.assertEqual(hub.git(self.repo, "diff", "--cached", "--name-only"), b"other.md\n")
        hub.publish(self.data, AGENT_ID, b"Two\n")
        self.assertNotEqual(hub.verify_snapshot(self.data)["revision"], first)

    def test_publish_refuses_unreviewed_work_and_wrong_snapshot(self):
        hub.publish(self.data, AGENT_ID, b"One\n", initial=True)
        with self.assertRaises(ValueError):
            hub.publish(self.data, AGENT_ID, b"Two\n", initial=True)
        (self.repo / hub.CONTEXT).write_text("Unreviewed edits\n")
        with self.assertRaises(ValueError):
            hub.publish(self.data, AGENT_ID, b"Two\n")
        snapshot = self.data / "published" / "context.json"
        snapshot.write_text(snapshot.read_text().replace("One", "Other"))
        with self.assertRaises(ValueError):
            hub.verify_snapshot(self.data)

    def test_archive_filter(self):
        for path in ("/etc/passwd", "letta/../private", "admin/letta-token"):
            with self.assertRaises(ValueError):
                hub.allowed_archive_member(tarfile.TarInfo(path), str(self.data))
        member = tarfile.TarInfo("letta/bad")
        member.type = tarfile.SYMTYPE
        member.linkname = "/etc/passwd"
        with self.assertRaises(ValueError):
            hub.allowed_archive_member(member, str(self.data))

    @unittest.skipUnless(shutil.which("age") and shutil.which("age-keygen"), "age binaries not installed")
    def test_encrypted_backup_and_restore_to_empty_target(self):
        hub.publish(self.data, AGENT_ID, b"Recover this fixture\n", initial=True)
        source = hub.verify_snapshot(self.data)
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            identity = work / "identity"
            subprocess.run(["age-keygen", "-o", str(identity)], check=True, capture_output=True)
            recipient = subprocess.check_output(["age-keygen", "-y", str(identity)], text=True).strip()
            archive = work / "test.age"
            with patch.multiple(hub, DATA=self.data, require_local_docker=lambda: None,
                                compose=lambda *args, **kwargs: ""):
                hub.backup(recipient, archive)
                with self.assertRaises(ValueError):
                    hub.backup(recipient, archive)
            target = work / "target"
            (target / "letta").mkdir(parents=True)
            (target / "published").mkdir()
            with patch.multiple(hub, DATA=target, RUNTIME=work, require_local_docker=lambda: None,
                                compose=lambda *args, **kwargs: "", approve=lambda phrase: None,
                                get_config=lambda: {"COMPOSE_PROJECT_NAME": "fixture"}):
                broken = work / "broken.age"
                broken.write_bytes(archive.read_bytes()[:-3])
                with self.assertRaises((ValueError, tarfile.TarError)):
                    hub.restore(broken, identity)
                self.assertFalse(any((target / "letta").iterdir()))
                hub.restore(archive, identity)
                self.assertEqual(hub.verify_snapshot(target), source)
                with self.assertRaises(ValueError):
                    hub.restore(archive, identity)

    def test_codex_adapter_renders_valid_toml(self):
        result = subprocess.check_output([sys.executable, str(ROOT / "scripts" / "configure-codex.py"),
                                          "--name", "hub_test", "--port", "9999", "--token-env", "HUB_TEST_TOKEN"])
        config = tomllib.loads(result.decode())["mcp_servers"]["hub_test"]
        self.assertEqual(config["url"], "http://127.0.0.1:9999/mcp")
        self.assertEqual(config["bearer_token_env_var"], "HUB_TEST_TOKEN")
        self.assertEqual(config["default_tools_approval_mode"], "prompt")


if __name__ == "__main__":
    unittest.main()
