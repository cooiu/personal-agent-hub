"""MCP protected-resource configuration and external OAuth token verification."""

import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from hub_data import CLIENT_CATALOG_LIMITS, READER_NAME, read_bounded, validate_grants, validate_id

SCOPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9:._-]{0,63}")
SUBJECT = re.compile(r"[!-~]{1,255}")
METADATA_PATH = "/.well-known/oauth-protected-resource"


def https_url(value: str, *, origin=False) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'''https://[^\s?#\\"<>]+''', value):
        raise ValueError("Use an absolute HTTPS URL without query or fragment.")
    url = urlsplit(value)
    if not url.hostname or url.username is not None or (origin and url.path) or url.port == 0:
        raise ValueError("Invalid HTTPS URL.")
    return value


def validate_catalog_grants(grants: dict) -> dict:
    if not isinstance(grants, dict) or grants.keys() - CLIENT_CATALOG_LIMITS.keys():
        raise ValueError("Invalid client catalog grants.")
    result = {}
    for section, ids in grants.items():
        if not isinstance(ids, list) or len(ids) > CLIENT_CATALOG_LIMITS[section]:
            raise ValueError("Invalid client catalog grants.")
        values = [validate_id(entry_id) for entry_id in ids]
        if len(set(values)) != len(values):
            raise ValueError("Duplicate client catalog grants.")
        if values:
            result[section] = sorted(values)
    return result


def load_identities(path: Path, issuer: str | None = None) -> dict:
    data = json.loads(read_bounded(path, 2_097_152))
    if not isinstance(data, dict) or set(data) != {"issuer", "subjects"}:
        raise ValueError("Invalid OAuth identity registry.")
    https_url(data["issuer"])
    if issuer is not None and data["issuer"] != issuer:
        raise ValueError("OAuth identity registry belongs to a different issuer.")
    subjects = data["subjects"]
    if not isinstance(subjects, dict) or len(subjects) > 200:
        raise ValueError("Invalid OAuth identity registry.")
    for subject, entry in subjects.items():
        if (not SUBJECT.fullmatch(subject) or not isinstance(entry, dict) or set(entry) not in ({"label", "allow"}, {"label", "allow", "catalog"})
                or not isinstance(entry["label"], str) or not READER_NAME.fullmatch(entry["label"])):
            raise ValueError("Invalid OAuth identity.")
        entry["allow"] = validate_grants(entry["allow"])
        if "catalog" in entry:
            entry["catalog"] = validate_catalog_grants(entry["catalog"])
    return data


@dataclass(frozen=True)
class CloudSettings:
    origin: str
    issuer: str
    jwks_url: str
    scope: str = "hub:read"

    def __post_init__(self):
        https_url(self.origin, origin=True)
        https_url(self.issuer)
        https_url(self.jwks_url)
        if not isinstance(self.scope, str) or not SCOPE.fullmatch(self.scope):
            raise ValueError("Invalid MCP OAuth scope.")

    @property
    def resource(self) -> str:
        return self.origin + "/mcp"

    @property
    def metadata(self) -> dict:
        return {"resource": self.resource, "authorization_servers": [self.issuer],
                "scopes_supported": [self.scope], "bearer_methods_supported": ["header"],
                "resource_documentation": self.origin + "/connect"}

    def challenge(self, *, insufficient_scope=False) -> str:
        base = f'Bearer resource_metadata="{self.origin}{METADATA_PATH}/mcp", scope="{self.scope}"'
        if insufficient_scope:
            return base + ', error="insufficient_scope"'
        return base


class OAuthVerifier:
    def __init__(self, settings: CloudSettings):
        import jwt

        self.settings = settings
        self.jwt = jwt
        self.jwks = jwt.PyJWKClient(settings.jwks_url, lifespan=300, timeout=3)
        self.lock = threading.Lock()

    def claims(self, token: str) -> dict | None:
        if len(token) > 8_192 or token.count(".") != 2:
            return None
        try:
            header = self.jwt.get_unverified_header(token)
            kid = header.get("kid")
            if header.get("alg") != "RS256" or not isinstance(kid, str) or not 0 < len(kid) <= 128:
                return None
            with self.lock:
                # Unknown key IDs do not force extra JWKS fetches. The configured cache handles rotation.
                key = next((key for key in self.jwks.get_signing_keys() if key.key_id == kid), None)
            if key is None:
                return None
            return self.jwt.decode(token, key.key, algorithms=["RS256"], issuer=self.settings.issuer,
                              audience=self.settings.resource, options={"require": ["iss", "aud", "sub", "exp", "iat"]})
        except (self.jwt.exceptions.PyJWTError, OSError, ValueError, TypeError):
            return None
