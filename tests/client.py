"""Local HTTP client used by unit and live smoke tests."""

import http.client
import json
import socket
from dataclasses import dataclass
from pathlib import Path

AUTH_ENV = "PERSONAL_AGENT_HUB_TOKEN"
HEADERS = {"Accept": "application/json, text/event-stream"}


@dataclass
class Response:
    status_code: int
    text: str
    headers: dict

    def json(self):
        return json.loads(self.text)


class UnixClient:
    def __init__(self, socket_path: Path):
        self.socket_path = socket_path

    def request(self, method, path, headers=None, **kwargs):
        connection = http.client.HTTPConnection("localhost", timeout=5)
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(5)
            client.connect(str(self.socket_path))
            connection.sock = client
            body = None
            if "json" in kwargs:
                body = json.dumps(kwargs["json"])
                headers = {"Content-Type": "application/json", **(headers or {})}
            connection.request(method, path, body, headers or {})
            with connection.getresponse() as response:
                return Response(response.status, response.read().decode(),
                                {key.lower(): val for key, val in response.getheaders()})

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)


def rpc(client, method, params=None, auth=None):
    return client.post("/mcp", headers={**HEADERS, **(auth or {})}, json={
        "jsonrpc": "2.0", "id": 1, "method": method, "params": params or {},
    })


def call(client, name, args, auth):
    response = rpc(client, "tools/call", {"name": name, "arguments": args}, auth)
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert not result.get("isError"), result
    legacy = json.loads(result["content"][0]["text"])
    assert result["structuredContent"] == legacy, result
    return legacy
