#!/usr/bin/env python3
"""Verify MCP discovery, authentication and the context on a deployed VPS."""

import argparse
import os
from pathlib import Path

from client import AUTH_ENV, UnixClient, call, rpc

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("socket", type=Path)
parser.add_argument("--id", default="personal-context", help="Published document to fetch")
parser.add_argument("--expect", help="Optional harmless text expected in the document")
args = parser.parse_args()
token = os.environ.get(AUTH_ENV)
if not token:
    parser.error(f"Set {AUTH_ENV} in the current process environment first.")
client = UnixClient(args.socket)
auth = {"Authorization": f"Bearer {token}"}
assert client.get("/healthz").status_code == 200
assert rpc(client, "tools/list").status_code == 401
init = rpc(client, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                  "clientInfo": {"name": "hub-smoke", "version": "1"}}, auth)
assert init.status_code == 200 and "result" in init.json(), init.text
listing = rpc(client, "tools/list", auth=auth).json()["result"]["tools"]
assert {item["name"] for item in listing} == {"search", "fetch"}
assert all(item["annotations"]["readOnlyHint"] for item in listing)
context = call(client, "fetch", {"id": args.id}, auth)
if args.expect is not None:
    assert args.expect in context["text"], "Expected text missing from context."
print(f"Authenticated MCP read passed at Letta revision {context['metadata']['revision']}.")
