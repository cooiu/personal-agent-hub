"""Verify the real Letta MemFS contract with the same publication and MCP code."""

import json
import sys
from pathlib import Path

import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "gateway")]
import hub
from hub_data import PERSONAL_CONTEXT
from test_hub import AUTH, REGISTRY_FIXTURE, call, rpc, start_gateway

work = Path(sys.argv[1])
agent_id = sys.argv[2]
text = b"# Approved fixture\nRemember the violet notebook.\n"
hub.publish(work, agent_id, text)
topic = b"# Handoff fixture\nUse the second notebook.\n"
hub.publish(work, agent_id, topic, document_id="handoff")
record = hub.verify_snapshot(work)
assert b"hub-context.md" in hub.git(hub.memory_repo(work, agent_id), "show", "HEAD:MEMORY.md")
assert record["documents"][PERSONAL_CONTEXT]["text"].encode() == text
assert record["documents"]["handoff"]["text"].encode() == topic
snapshot = work / "published" / "context.json"
registry = work / "registry.json"
registry.write_text(json.dumps({**REGISTRY_FIXTURE, "laptop": {**REGISTRY_FIXTURE["laptop"],
                                                               "allow": [PERSONAL_CONTEXT, "handoff"]}}))
owner = unittest.TestCase()
try:
    client = start_gateway(owner, work, snapshot, registry)
    assert rpc(client, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                      "clientInfo": {"name": "hub-test", "version": "1"}}, AUTH).status_code == 200
    assert call(client, "fetch", {"id": PERSONAL_CONTEXT}, AUTH)["text"].encode() == text
    assert call(client, "fetch", {"id": "handoff"}, AUTH)["text"].encode() == topic
finally:
    owner.doCleanups()
print("Pinned Letta App Server → Git commit → authenticated MCP fetch passed.")
