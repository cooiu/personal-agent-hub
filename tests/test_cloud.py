import asyncio
import contextlib
import json
import re
import sys
import tempfile
import tomllib
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

import httpx2
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from test_hub import AGENT_ID, REGISTRY_FIXTURE

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "web"))
import hub
from cloud_auth import CloudSettings, OAuthVerifier, load_identities
from console import console_app
from hub_catalog import CATALOG, fingerprint, load_catalog
from server import build_app

SETTINGS = CloudSettings("https://hub.example.test", "https://id.example.test/realms/hub",
                         "https://id.example.test/realms/hub/certs")


@contextlib.asynccontextmanager
async def serve_asgi(app):
    """Drive the ASGI lifespan so Streamable HTTP's session manager runs in tests."""
    inbound = asyncio.Queue()
    outbound = asyncio.Queue()
    task = asyncio.create_task(app({"type": "lifespan", "asgi": {"version": "3.0"}}, inbound.get, outbound.put))
    await inbound.put({"type": "lifespan.startup"})
    assert (await asyncio.wait_for(outbound.get(), 3))["type"] == "lifespan.startup.complete"
    try:
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=SETTINGS.origin) as client:
            yield client
    finally:
        await inbound.put({"type": "lifespan.shutdown"})
        assert (await asyncio.wait_for(outbound.get(), 3))["type"] == "lifespan.shutdown.complete"
        await asyncio.wait_for(task, 3)


def fixture(directory):
    data = directory / "data"
    (data / "published").mkdir(parents=True)
    repo = data / "letta" / "local" / "memfs" / AGENT_ID / "memory"
    repo.mkdir(parents=True)
    hub.git(repo, "init", "-q", "-b", "main")
    hub.git(repo, "-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "--allow-empty", "-qm", "Seed")
    hub.publish(data, AGENT_ID, b"Synthetic private preference.\n", initial=True)
    hub.publish(data, AGENT_ID, "# 项目交接\nSynthetic project note.\n".encode(), document_id="project-handoff")
    grants = directory / "grants.json"
    grants.write_text(json.dumps({"issuer": SETTINGS.issuer, "subjects": {
        "authorized-sub": {"label": "authorized", "allow": ["project-handoff"]},
    }}))
    registry = directory / "registry.json"
    registry.write_text(json.dumps(REGISTRY_FIXTURE))
    return data, grants, registry


class CloudGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data, self.grants, _ = fixture(directory)
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        verifier = OAuthVerifier(SETTINGS)
        verifier.jwks = SimpleNamespace(get_signing_keys=lambda: [SimpleNamespace(key_id="test-key", key=self.key.public_key())])
        self.client = await self.enterAsyncContext(serve_asgi(build_app(self.data / "published" / "context.json", self.grants, verifier)))

    def bearer(self, **claims):
        now = int(time.time())
        fields = {"iss": SETTINGS.issuer, "aud": SETTINGS.resource, "sub": "authorized-sub", "scope": "openid hub:read",
                  "iat": now, "exp": now + 300} | claims
        return {"Authorization": "Bearer " + jwt.encode(fields, self.key, algorithm="RS256", headers={"kid": "test-key"})}

    async def rpc(self, method, params=None, headers=None):
        headers = {"Accept": "application/json, text/event-stream"} | (headers or {})
        return await self.client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})

    async def test_protected_resource_and_token_rejections(self):
        metadata = await self.client.get("/.well-known/oauth-protected-resource/mcp")
        self.assertEqual(metadata.json()["resource"], SETTINGS.resource)
        self.assertEqual(metadata.json()["authorization_servers"], [SETTINGS.issuer])
        bad = [{}, {"Authorization": "Bearer " + "A" * 43}, self.bearer(iss="https://other.example.test"),
               self.bearer(aud=SETTINGS.origin), self.bearer(exp=int(time.time()) - 5),
               self.bearer(nbf=int(time.time()) + 20),
               self.bearer() | {"X-Hub-Tunnel-Key": "B" * 43}]
        for headers in bad:
            reply = await self.rpc("tools/list", headers=headers)
            self.assertEqual(reply.status_code, 401)
            self.assertIn('/.well-known/oauth-protected-resource/mcp"', reply.headers["www-authenticate"])
        wrong_scope = await self.rpc("tools/list", headers=self.bearer(scope="openid"))
        self.assertEqual(wrong_scope.status_code, 403)
        self.assertIn('error="insufficient_scope"', wrong_scope.headers["www-authenticate"])
        no_grants = await self.rpc("tools/list", headers=self.bearer(sub="unapproved-sub"))
        self.assertEqual(no_grants.status_code, 403)

    async def test_oauth_tool_metadata_isolation_and_revocation(self):
        headers = self.bearer()
        tools = (await self.rpc("tools/list", headers=headers)).json()["result"]["tools"]
        self.assertEqual({tool["name"] for tool in tools}, {"search", "fetch", "client_profile"})
        self.assertEqual(tools[0]["_meta"]["securitySchemes"][0]["scopes"], ["hub:read"])
        params = {"name": "search", "arguments": {"query": "*"}}
        search = (await self.rpc("tools/call", params, headers)).json()["result"]["structuredContent"]
        self.assertEqual([item["id"] for item in search["results"]], ["project-handoff"])
        denied = {"name": "fetch", "arguments": {"id": "personal-context"}}
        self.assertTrue((await self.rpc("tools/call", denied, headers)).json()["result"]["isError"])
        hub.save_json(self.grants, {"issuer": SETTINGS.issuer, "subjects": {}})
        self.assertEqual((await self.rpc("tools/list", headers=headers)).status_code, 403)


    async def test_profile_exposes_only_enabled_grants_and_revokes_in_place(self):
        path = self.data / "published" / CATALOG
        catalog = load_catalog(path)
        tool = {"group": "knowledge", "label": "Reference", "active": True,
                "url": "https://tools.example.test/mcp", "tools": ["search"], "token_env": "HUB_MCP_REFERENCE"}
        catalog["mcp"] = {"approved": tool, "disabled": tool | {"active": False, "token_env": ""},
                          "other": tool | {"url": "https://internal.example.test/mcp", "token_env": ""}}
        catalog["skills"]["approved-skill"] = {"group": "coding", "active": True, "label": "Reviewed skill",
                                               "url": "https://code.example.test/skills.git", "commit": "a" * 40,
                                               "skill": "review"}
        hub.save_json(path, catalog)
        policy = load_identities(self.grants)
        policy["subjects"]["profile-sub"] = {"label": "profile-account", "allow": [],
                                               "catalog": {"mcp": ["approved", "disabled"], "skills": ["approved-skill"]}}
        hub.save_json(self.grants, policy)
        headers = self.bearer(sub="profile-sub")

        async def profile(auth, entry_id="", section="mcp"):
            params = {"name": "client_profile", "arguments": {"section": section, "id": entry_id}}
            return (await self.rpc("tools/call", params, auth)).json()["result"]

        self.assertEqual((await profile(self.bearer()))["structuredContent"], {"entries": []})
        self.assertEqual([row["id"] for row in (await profile(headers))["structuredContent"]["entries"]], ["approved"])
        codex = tomllib.loads((await profile(headers, "approved"))["structuredContent"]["codex_toml"])
        self.assertEqual(codex["mcp_servers"]["approved"]["bearer_token_env_var"], "HUB_MCP_REFERENCE")
        skill = (await profile(headers, "approved-skill", "skills"))["structuredContent"]
        self.assertEqual(skill, {"id": "approved-skill", "repository": "https://code.example.test/skills.git",
                                 "commit": "a" * 40, "skill": "review"})
        for entry_id in ("other", "disabled"):
            self.assertTrue((await profile(headers, entry_id))["isError"])
        params = {"name": "search", "arguments": {"query": "*"}}
        self.assertEqual((await self.rpc("tools/call", params, headers)).json()["result"]["structuredContent"], {"results": []})
        policy["subjects"]["profile-sub"]["catalog"] = {}
        hub.save_json(self.grants, policy)
        self.assertEqual((await self.rpc("tools/list", headers=headers)).status_code, 403)


class ConsoleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data, self.grants, self.readers = fixture(directory)
        app = console_app(SETTINGS, self.data, self.readers, self.grants, directory / "operator.lock")
        self.client = await self.enterAsyncContext(serve_asgi(app))
        self.edge = {"X-Hub-Console": "owner"}
        self.submission = self.edge | {"Origin": SETTINGS.origin, "Content-Type": "application/x-www-form-urlencoded"}

    async def post(self, path, data, headers=None):
        return await self.client.post(path, content=urlencode(data, doseq=True), headers=headers or self.submission)

    async def test_public_onboarding_and_console_boundaries(self):
        descriptor = (await self.client.get("/connect.json")).json()
        self.assertEqual(descriptor["mcp_url"], SETTINGS.resource)
        public = await self.client.get("/connect")
        self.assertIn("codex mcp add", public.text)
        self.assertNotIn("Synthetic private preference", public.text)
        self.assertEqual((await self.client.get("/admin")).status_code, 401)
        self.assertEqual((await self.client.get("/admin", headers=self.edge | {"Host": "elsewhere.invalid"})).status_code, 421)
        dashboard = await self.client.get("/admin", headers=self.edge)
        self.assertIn("Synthetic private preference", dashboard.text)
        self.assertIn("frame-ancestors 'none'", dashboard.headers["content-security-policy"])
        self.assertEqual((await self.post("/admin/publish", {}, self.submission | {"Origin": "https://evil.example"})).status_code, 403)
        self.assertEqual((await self.post("/admin/publish", {}, self.edge)).status_code, 403)
        self.assertEqual((await self.post("/admin/publish", {})).status_code, 400)

    async def test_owner_publishes_and_prevents_stale_revision_or_audience(self):
        dashboard = await self.client.get("/admin", headers=self.edge)
        revision = re.search(r'name="revision" value="([a-f0-9]{40})"', dashboard.text)[1]
        audience = re.search(r'name="audience" value="([a-f0-9]{64})"', dashboard.text)[1]
        form = {"document_id": "personal-context", "revision": revision, "audience": audience, "confirm": "yes",
                "text": '<script>escaped</script>\n'}
        result = await self.post("/admin/publish", form)
        self.assertEqual(result.status_code, 303)
        self.assertEqual((await self.post("/admin/publish", form)).status_code, 409)
        review = await self.client.get("/admin", headers=self.edge)
        self.assertIn("&lt;script&gt;escaped&lt;/script&gt;", review.text)
        self.assertNotIn("<script>escaped</script>", review.text)
        new_revision = hub.verify_snapshot(self.data)["documents"]["personal-context"]["revision"]
        grant = {"subject": "authorized-sub", "label": "authorized", "allow": ["personal-context"], "confirm": "yes"}
        self.assertEqual((await self.post("/admin/identity", grant)).status_code, 303)
        self.assertEqual((await self.post("/admin/publish", form | {"revision": new_revision})).status_code, 409)

    async def test_withdraw_removes_oauth_grants_and_allows_explicit_revocation(self):
        revision = hub.verify_snapshot(self.data)["documents"]["project-handoff"]["revision"]
        form = {"document_id": "project-handoff", "revision": revision, "confirm": "yes"}
        self.assertEqual((await self.post("/admin/withdraw", form)).status_code, 303)
        self.assertEqual(load_identities(self.grants)["subjects"]["authorized-sub"]["allow"], [])
        state = hub.verify_snapshot(self.data)
        self.assertNotIn("project-handoff", state["documents"])
        self.assertEqual((await self.post("/admin/identity/revoke", {"subject": "authorized-sub", "confirm": "yes"})).status_code, 303)
        self.assertEqual(load_identities(self.grants)["subjects"], {})


    async def test_registry_validation_export_and_disable(self):
        entry = {"section": "mcp", "entry_id": "reference-tools", "group": "knowledge", "label": "参考服务",
                 "url": "https://tools.example.test/mcp", "tools": "search_docs\nfetch_doc", "active": "yes",
                 "token_env": "HUB_MCP_REFERENCE", "confirm": "yes"}
        route = "/admin/registry"
        download = "/admin/export/mcp"
        self.assertEqual((await self.post(route, entry | {"url": "https://someone:secret@tools.example.test/mcp"})).status_code, 400)
        self.assertEqual((await self.post(route, entry | {"tools": "*"})).status_code, 400)
        self.assertEqual((await self.post(route, entry | {"token_env": "OPENAI_API_KEY"})).status_code, 400)
        self.assertEqual((await self.post(route, entry, self.submission | {"Origin": "https://evil.example.test"})).status_code, 403)
        stored = await self.post(route, entry)
        self.assertEqual(stored.status_code, 303)
        self.assertIn("参考服务", (await self.client.get(stored.headers["location"], headers=self.edge)).text)
        self.assertEqual((await self.post(route, entry)).status_code, 409)
        self.assertEqual((await self.client.get(download)).status_code, 401)
        config = (await self.client.get(download, headers=self.edge)).text
        tool = tomllib.loads(config)["mcp_servers"]["reference-tools"]
        self.assertEqual(tool["enabled_tools"], ["search_docs", "fetch_doc"])
        self.assertEqual(tool["default_tools_approval_mode"], "prompt")

        grant = {"subject": "tool-account", "label": "tool-login", "catalog_mcp": ["reference-tools"], "confirm": "yes"}
        self.assertEqual((await self.post("/admin/identity", grant)).status_code, 303)
        self.assertEqual(load_identities(self.grants)["subjects"]["tool-account"]["catalog"], {"mcp": ["reference-tools"]})
        expected = re.search(r'name="expected" value="([0-9a-f]{64})"',
                             (await self.client.get(stored.headers["location"], headers=self.edge)).text)[1]
        self.assertEqual((await self.post(route, entry | {"expected": expected, "active": ""})).status_code, 303)
        self.assertNotIn("mcp_servers", tomllib.loads((await self.client.get(download, headers=self.edge)).text))
        self.assertEqual((await self.post("/admin/identity", grant | {"subject": "other", "label": "other-login"})).status_code, 409)
        skill = {"section": "skills", "entry_id": "release-skill", "group": "operations", "label": "发版流程",
                 "url": "https://code.example.test/owner/skills.git", "skill": "release-guide", "active": "yes", "confirm": "yes"}
        self.assertEqual((await self.post(route, skill | {"commit": "main"})).status_code, 400)
        self.assertEqual((await self.post(route, skill | {"commit": "a" * 40})).status_code, 303)
        self.assertIn("发版流程", (await self.client.get("/admin?section=skills&group=operations", headers=self.edge)).text)

    async def test_classification_source_references_and_withdraw(self):
        memory_url = "/admin?section=memory&group=preferences"
        page = await self.client.get(memory_url, headers=self.edge)
        self.assertIn("Synthetic private preference", page.text)
        self.assertNotIn("project-handoff", page.text)
        source = {"section": "sources", "entry_id": "manual", "group": "website", "label": "内部指南",
                  "url": "https://guides.example.test/", "active": "yes", "confirm": "yes"}
        self.assertEqual((await self.post("/admin/registry", source)).status_code, 303)
        editor = await self.client.get("/admin?section=docs&group=runbook&new=1", headers=self.edge)
        audience = re.search(r'name="audience" value="([a-f0-9]{64})"', editor.text)[1]
        note = {"document_id": "release-guide", "revision": "", "audience": audience,
                "classification": "docs/runbook", "sources": ["manual"], "confirm": "yes", "text": "# 发布手册\n"}
        published = await self.post("/admin/publish", note)
        self.assertEqual(published.status_code, 303)
        page = await self.client.get(published.headers["location"], headers=self.edge)
        self.assertIn("发布手册", page.text)
        self.assertIn("内部指南", page.text)
        self.assertIn("暂无授权读者", page.text)
        backlinks = await self.client.get("/admin?section=sources&entry=manual", headers=self.edge)
        self.assertIn("release-guide", backlinks.text)
        self.assertNotIn("内部指南", (await self.client.get("/connect")).text)

        revision = hub.verify_snapshot(self.data)["documents"]["release-guide"]["revision"]
        catalog_path = self.data / "published" / CATALOG
        expected = fingerprint(load_catalog(catalog_path)["documents"]["release-guide"])
        edit = {"document_id": "release-guide", "revision": revision, "expected": expected,
                "classification": "memory/handoff", "sources": ["manual"], "confirm": "yes"}
        self.assertEqual((await self.post("/admin/classify", edit)).status_code, 303)
        moved = await self.client.get("/admin?section=memory&group=handoff&doc=release-guide", headers=self.edge)
        self.assertIn("发布手册", moved.text)
        self.assertEqual((await self.post("/admin/classify", edit)).status_code, 409)
        self.assertEqual((await self.post("/admin/withdraw", edit)).status_code, 303)
        self.assertNotIn("release-guide", load_catalog(catalog_path)["documents"])
