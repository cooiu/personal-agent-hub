"""Data contract shared by the operator and the read-only gateway."""

import json
import re
from pathlib import Path

PERSONAL_CONTEXT = "personal-context"
MAX_CONTEXT_BYTES = 8_192
MAX_DOCUMENTS = 32
CLIENT_CATALOG_LIMITS = {"mcp": 20, "skills": 50}
MAX_SNAPSHOT_BYTES = 2 * MAX_DOCUMENTS * MAX_CONTEXT_BYTES + 32_768
AGENT_ID = re.compile(r"agent-local-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
REVISION = re.compile(r"[0-9a-f]{40}")
DOCUMENT_ID = re.compile(r"[a-z][a-z0-9-]{0,47}")
READER_NAME = DOCUMENT_ID
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
DIGEST = re.compile(r"[0-9a-f]{64}")


def read_bounded(path: Path, maximum: int) -> bytes:
    with path.open("rb") as handle:
        data = handle.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError("File exceeds its size limit.")
    return data


def context_text(data: bytes) -> str:
    if not 0 < len(data) <= MAX_CONTEXT_BYTES:
        raise ValueError(f"Context must contain 1 to {MAX_CONTEXT_BYTES} UTF-8 bytes.")
    text = data.decode("utf-8")
    normalized = text.replace("\r\n", "\n")
    if not normalized.strip() or any(
            (ord(char) < 32 or 127 <= ord(char) <= 159) and char not in "\n\t" for char in normalized):
        raise ValueError("Context must be nonempty Markdown without control characters.")
    return text


def validate_id(document_id: str) -> str:
    if not isinstance(document_id, str) or not DOCUMENT_ID.fullmatch(document_id):
        raise ValueError("Use a lowercase document ID such as project-alpha (maximum 48 characters).")
    return document_id


def matches(pattern: re.Pattern, value: object) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def load_snapshot(path: Path) -> dict:
    data = json.loads(read_bounded(path, MAX_SNAPSHOT_BYTES))
    if (not isinstance(data, dict) or type(data.get("schema")) is not int
            or not matches(AGENT_ID, data.get("agent_id")) or not matches(REVISION, data.get("revision"))):
        raise ValueError("Invalid published context manifest.")
    if data["schema"] == 1 and set(data) == {"schema", "agent_id", "revision", "text"}:
        data["documents"] = {PERSONAL_CONTEXT: {"text": data.pop("text"), "revision": data["revision"]}}
        data["schema"] = 2
    if data["schema"] != 2 or set(data) != {"schema", "agent_id", "revision", "documents"}:
        raise ValueError("Invalid published context manifest.")
    documents = data["documents"]
    if not isinstance(documents, dict) or PERSONAL_CONTEXT not in documents or len(documents) > MAX_DOCUMENTS:
        raise ValueError("Invalid published document catalog.")
    for document_id, document in documents.items():
        validate_id(document_id)
        if (not isinstance(document, dict) or set(document) != {"text", "revision"}
                or not matches(REVISION, document["revision"]) or not isinstance(document["text"], str)):
            raise ValueError("Invalid published document.")
        context_text(document["text"].encode("utf-8"))
    return data


def validate_grants(grants: list[str]) -> list[str]:
    if not isinstance(grants, list) or len(grants) > MAX_DOCUMENTS:
        raise ValueError("Invalid reader document grants.")
    ids = [validate_id(document_id) for document_id in grants]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate reader document grants.")
    return sorted(ids)


def load_readers(path: Path) -> dict:
    readers = json.loads(read_bounded(path, 524_288))
    if not isinstance(readers, dict) or len(readers) > 200:
        raise ValueError("Invalid reader registry.")
    digests = set()
    for name, entry in readers.items():
        if (not READER_NAME.fullmatch(name) or not isinstance(entry, dict)
                or set(entry) not in ({"kind", "sha256"}, {"kind", "sha256", "allow"})
                or entry["kind"] not in ("codex", "tunnel") or not matches(DIGEST, entry["sha256"])
                or entry["sha256"] in digests):
            raise ValueError("Invalid reader registration.")
        digests.add(entry["sha256"])
        entry["allow"] = validate_grants(entry.get("allow", [PERSONAL_CONTEXT]))
    return readers
