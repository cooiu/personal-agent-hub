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

    def test_topics_are_filtered_for_both_clients_and_live_scope_changes(self):
        from concurrent.futures import ThreadPoolExecutor

        self.snapshot.write_text(json.dumps({
            "schema": 2, "agent_id": AGENT_ID, "revision": "c" * 40,
            "documents": {
                "personal-context": {"revision": "a" * 40, "text": "# General\nOrdinary guidance."},
                "work-handoff": {"revision": "b" * 40, "text": "# 项目交接\n交接事项和 Release status."},
                "private-notes": {"revision": "c" * 40, "text": "# Private planning\nconfidential marker."},
            },
        }))
        readers = json.loads(self.registry.read_text())
        readers["openai"]["allow"] = ["work-handoff"]
        self.registry.write_text(json.dumps(readers))
        tunnel = {"X-Hub-Tunnel-Key": TUNNEL_TOKEN}

        def hits(auth, query="*"):
            return [hit["id"] for hit in call(self.client, "search", {"query": query}, auth)["results"]]

        with ThreadPoolExecutor(max_workers=4) as pool:
            result = list(pool.map(hits, [AUTH, tunnel] * 2))
        self.assertEqual(result, [["personal-context"], ["work-handoff"]] * 2)
        self.assertEqual(hits(tunnel, "交接事项，ＲＥＬＥＡＳＥ"), ["work-handoff"])
        self.assertEqual(hits(tunnel, "confidential marker"), [])
        published = call(self.client, "fetch", {"id": "work-handoff"}, tunnel)
        self.assertEqual((published["title"], published["metadata"]), ("项目交接", {"revision": "b" * 40}))
        denied = rpc(self.client, "tools/call", {"name": "fetch", "arguments": {"id": "private-notes"}}, tunnel).json()
        missing = rpc(self.client, "tools/call", {"name": "fetch", "arguments": {"id": "not-present"}}, tunnel).json()
        self.assertEqual(denied, missing)
        self.assertTrue(denied["result"]["isError"])
        readers["openai"]["allow"] = []
        self.registry.write_text(json.dumps(readers))
        self.assertEqual(hits(tunnel), [])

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

    def test_legacy_snapshot_upgrade_keeps_personal_revision_and_ignores_drafts(self):
        hub.publish(self.data, AGENT_ID, b"Hello\n", initial=True)
        old = hub.verify_snapshot(self.data)["revision"]
        projection = self.data / "published" / "context.json"
        projection.write_text(json.dumps({"schema": 1, "agent_id": AGENT_ID, "revision": old, "text": "Hello\n"}))
        notes = self.repo / "hub-notes"
        notes.mkdir()
        (notes / "unpublished.md").write_text("This is a draft.\n")
        hub.git(self.repo, "add", "--", "hub-notes/unpublished.md")
        hub.git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "-qm", "Other task")
        hub.publish(self.data, AGENT_ID, b"# Topic\nUseful notes.\n", document_id="project-alpha")
        state = hub.verify_snapshot(self.data)
        self.assertEqual(state["documents"]["personal-context"]["revision"], old)
        self.assertEqual(set(state["documents"]), {"personal-context", "project-alpha"})
        self.assertNotEqual(state["revision"], old)

    def test_withdraw_also_removes_grants_before_id_reuse(self):
        hub.publish(self.data, AGENT_ID, b"Hello\n", initial=True)
        hub.publish(self.data, AGENT_ID, b"Topic A\n", document_id="topic-a")
        registry = self.data / "registry.json"
        registry.write_text(json.dumps(REGISTRY_FIXTURE))
        with patch.multiple(hub, DATA=self.data, READERS=registry, approve=lambda phrase: None):
            hub.set_scope("openai", ["topic-a"])
            self.assertEqual(hub.load_readers(registry)["openai"]["allow"], ["topic-a"])
            with self.assertRaises(ValueError):
                hub.set_scope("openai", ["missing"])
            hub.withdraw("topic-a")
            self.assertEqual(hub.load_readers(registry)["openai"]["allow"], [])
            self.assertNotIn("topic-a", hub.verify_snapshot(self.data)["documents"])
            self.assertEqual(hub.git(self.repo, "show", "HEAD:hub-notes/topic-a.md"), b"Topic A\n")
            hub.publish(self.data, AGENT_ID, b"Topic A\n", document_id="topic-a")
            self.assertEqual(hub.load_readers(registry)["openai"]["allow"], [])

    def test_failed_projection_can_be_retried_without_an_extra_commit(self):
        hub.publish(self.data, AGENT_ID, b"Hello\n", initial=True)
        with patch.object(hub, "save_json", side_effect=OSError("simulated disk write failure")):
            with self.assertRaises(OSError):
                hub.publish(self.data, AGENT_ID, b"Topic A\n", document_id="topic-a")
        committed = hub.git(self.repo, "rev-parse", "HEAD")
        self.assertNotIn("topic-a", hub.verify_snapshot(self.data)["documents"])
        hub.publish(self.data, AGENT_ID, b"Topic A\n", document_id="topic-a")
        self.assertEqual(hub.git(self.repo, "rev-parse", "HEAD"), committed)
        self.assertIn("topic-a", hub.verify_snapshot(self.data)["documents"])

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
        hub.publish(self.data, AGENT_ID, b"Second document\n", document_id="restore-topic")
        source = hub.verify_snapshot(self.data)
        catalog_path = Path("published/catalog.json")
        catalog = hub.load_catalog(self.data / catalog_path)
        catalog["documents"]["restore-topic"] = {"section": "docs", "group": "runbook", "sources": []}
        hub.save_json(self.data / catalog_path, catalog)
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
                self.assertEqual(hub.load_catalog(target / catalog_path), catalog)
                with self.assertRaises(ValueError):
                    hub.restore(archive, identity)

    def test_codex_adapter_renders_valid_toml(self):
        result = subprocess.check_output([sys.executable, str(ROOT / "scripts" / "configure-codex.py"),
                                          "--name", "hub_test", "--port", "9999", "--token-env", "HUB_TEST_TOKEN"])
        config = tomllib.loads(result.decode())["mcp_servers"]["hub_test"]
        self.assertEqual(config["url"], "http://127.0.0.1:9999/mcp")
        self.assertEqual(config["bearer_token_env_var"], "HUB_TEST_TOKEN")
        self.assertEqual(config["default_tools_approval_mode"], "prompt")


class ClientProfileTests(unittest.TestCase):
    def setUp(self):
        workspace = self.enterContext(tempfile.TemporaryDirectory())
        self.profile = Path(workspace) / "client.toml"
        self.example = (ROOT / "client.example.toml").read_text()
        self.profile.write_text(self.example)
        self.command = [sys.executable, str(ROOT / "scripts" / "configure-codex.py"), "--profile", str(self.profile)]

    def test_profile_generates_compatible_codex_ssh_and_skills_settings(self):
        self.profile.write_text(self.example + '\n[mcp_servers.reference]\nurl = "https://docs.example.com/mcp"\n'
                                'enabled_tools = ["search_docs"]\ntoken_env = "DOCS_READER_TOKEN"\n')
        config = tomllib.loads(subprocess.check_output(self.command, text=True))["mcp_servers"]
        self.assertEqual(config["personal_agent_hub"]["url"], "http://127.0.0.1:8765/mcp")
        self.assertEqual(config["reference"]["enabled_tools"], ["search_docs"])
        self.assertEqual(config["reference"]["default_tools_approval_mode"], "prompt")
        self.assertEqual(config["reference"]["bearer_token_env_var"], "DOCS_READER_TOKEN")
        ssh_config = self.profile.with_suffix(".ssh")
        ssh_config.write_bytes(subprocess.check_output([*self.command, "--format", "ssh"]))
        if shutil.which("ssh"):
            checked = subprocess.check_output(["ssh", "-G", "-F", str(ssh_config), "personal-hub"], text=True,
                                               stderr=subprocess.DEVNULL)
            self.assertIn("stricthostkeychecking true", checked)
            self.assertRegex(checked, r"localforward \[?127\.0\.0\.1\]?:8765 /srv/personal-agent-hub/runtime/socket/mcp\.sock")
        command = subprocess.check_output([*self.command, "--format", "skills"], text=True)
        self.assertIn("skills@1.9.1 add", command)
        self.assertIn("--skill hub-context --agent codex", command)

    def test_profile_rejects_credentials_reuse_and_ssh_config_injection(self):
        for additional in ('url = "https://credential@docs.example.com/mcp"\nenabled_tools = ["read"]',
                           'url = "https://docs.example.com/mcp?token=sensitive"\nenabled_tools = ["read"]',
                           'url = "https://docs.example.com/mcp"\nenabled_tools = []',
                           'url = "https://docs.example.com/mcp"\nenabled_tools = ["read"]\n'
                           'token_env = "PERSONAL_AGENT_HUB_TOKEN"'):
            self.profile.write_text(self.example + "\n[mcp_servers.bad]\n" + additional)
            result = subprocess.run(self.command, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(result.stdout)
            self.assertNotIn(b"sensitive", result.stderr)
        self.profile.write_text(self.example.replace('user = "hub-reader"', 'user = "hub-reader\\nProxyCommand id"'))
        result = subprocess.run([*self.command, "--format", "ssh"], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)


if __name__ == "__main__":
    unittest.main()
