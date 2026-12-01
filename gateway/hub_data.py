"""Data contract for the only document exported by the hub."""

import json
import re
from pathlib import Path

MAX_CONTEXT_BYTES = 8_192
AGENT_ID = re.compile(r"agent-local-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
REVISION = re.compile(r"[0-9a-f]{40}")
READER_NAME = re.compile(r"[a-z][a-z0-9-]{0,47}")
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


def load_snapshot(path: Path) -> dict:
    data = json.loads(read_bounded(path, 65_536))
    if (not isinstance(data, dict) or set(data) != {"schema", "agent_id", "revision", "text"}
            or data["schema"] != 1 or not isinstance(data["agent_id"], str)
            or not AGENT_ID.fullmatch(data["agent_id"]) or not isinstance(data["revision"], str)
            or not REVISION.fullmatch(data["revision"]) or not isinstance(data["text"], str)):
        raise ValueError("Invalid published context manifest.")
    context_text(data["text"].encode("utf-8"))
    return data


def load_readers(path: Path) -> dict:
    readers = json.loads(read_bounded(path, 65_536))
    if not isinstance(readers, dict) or len(readers) > 200:
        raise ValueError("Invalid reader registry.")
    for name, entry in readers.items():
        if (not READER_NAME.fullmatch(name) or not isinstance(entry, dict)
                or set(entry) != {"kind", "sha256"} or entry["kind"] not in ("codex", "tunnel")
                or not isinstance(entry["sha256"], str) or not DIGEST.fullmatch(entry["sha256"])):
            raise ValueError("Invalid reader registration.")
    return readers
