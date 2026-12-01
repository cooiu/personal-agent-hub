"""Owner-only classification and registry data for the management console."""

import hashlib
import json
import re
from pathlib import Path

from cloud_auth import https_url
from hub_data import CLIENT_CATALOG_LIMITS, MAX_DOCUMENTS, PERSONAL_CONTEXT, read_bounded, validate_id

SECTIONS = {
    "memory": ("记忆", {"general": "一般记忆", "preferences": "个人偏好", "project": "项目上下文", "handoff": "交接记录"}),
    "docs": ("文档", {"reference": "参考资料", "runbook": "操作手册", "template": "模板"}),
    "mcp": ("MCP", {"knowledge": "检索工具", "workflow": "工作流工具", "utility": "通用工具"}),
    "skills": ("Skills", {"coding": "开发", "research": "研究", "operations": "运维", "workflow": "通用工作流"}),
    "sources": ("来源", {"website": "网站与文档站", "repository": "代码仓库", "manual": "人工维护"}),
}
REGISTRIES = ("mcp", "skills", "sources")
ENTRY_FIELDS = {
    "mcp": ("url", "tools", "token_env"),
    "skills": ("url", "commit", "skill"),
    "sources": ("url",),
}
LIMITS = {**CLIENT_CATALOG_LIMITS, "sources": 50}
MAX_SOURCES_PER_DOCUMENT = 8
CATALOG = "catalog.json"


def fingerprint(entry: dict) -> str:
    return hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()


def document_metadata(catalog: dict, document_id: str) -> dict:
    return catalog["documents"].get(document_id, {
        "section": "memory",
        "group": "preferences" if document_id == PERSONAL_CONTEXT else "general",
        "sources": [],
    })


def safe_string(value: str, max_length: int, label: str, *, required=False) -> str:
    if (not isinstance(value, str) or len(value) > max_length or
            any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value) or
            (required and not value.strip())):
        raise ValueError(f"请输入有效的{label}（最多 {max_length} 字）。")
    return value


def validate_entry(section: str, entry: dict) -> dict:
    keys = {"label", "group", "active", *ENTRY_FIELDS[section]}
    if not isinstance(entry, dict) or set(entry) != keys or type(entry["active"]) is not bool:
        raise ValueError("无效的目录条目。")
    safe_string(entry["label"], 80, "名称", required=True)
    if not isinstance(entry["group"], str) or entry["group"] not in SECTIONS[section][1]:
        raise ValueError("请选择有效的分类。")
    url = safe_string(entry["url"], 1000, "地址")
    if url or section != "sources" or entry["group"] != "manual":
        https_url(url)
    if section == "mcp":
        tools = entry["tools"]
        if (not isinstance(tools, list) or not 1 <= len(tools) <= 64 or
                any(not isinstance(tool, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", tool) for tool in tools)
                or len(set(tools)) != len(tools)):
            raise ValueError("请填写明确的 MCP 工具允许列表，每行一个工具，最多 64 个。")
        token_env = safe_string(entry["token_env"], 64, "环境变量")
        if token_env and not re.fullmatch(r"HUB_MCP_[A-Z][A-Z0-9_]{0,55}", token_env):
            raise ValueError("请填写此服务专用的 HUB_MCP_ 环境变量名称。")
    if section == "skills":
        if not isinstance(entry["commit"], str) or not re.fullmatch(r"[0-9a-f]{40}", entry["commit"]):
            raise ValueError("请输入用于审阅和安装的完整 40 位 Git 提交 SHA。")
        skill = safe_string(entry["skill"], 64, "技能名", required=True)
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", skill):
            raise ValueError("请填写 SKILL.md 中的小写技能名。")
    return entry


def validate_document(document_id: str, entry: dict, sources: dict) -> dict:
    if not isinstance(entry, dict) or set(entry) != {"section", "group", "sources"}:
        raise ValueError("无效的文档分类。")
    section, group, ids = entry["section"], entry["group"], entry["sources"]
    if section not in ("memory", "docs") or not isinstance(group, str) or group not in SECTIONS[section][1]:
        raise ValueError("请选择有效的记忆或文档分类。")
    if document_id == PERSONAL_CONTEXT and section != "memory":
        raise ValueError("通用记忆须保留在记忆分区。")
    if not isinstance(ids, list) or len(ids) > MAX_SOURCES_PER_DOCUMENT:
        raise ValueError(f"每个条目最多可关联 {MAX_SOURCES_PER_DOCUMENT} 个来源。")
    ids = [validate_id(source) for source in ids]
    if len(set(ids)) != len(ids) or any(source not in sources for source in ids):
        raise ValueError("请选择目录中已有的来源。")
    return {"section": section, "group": group, "sources": sorted(ids)}


def load_catalog(path: Path) -> dict:
    try:
        obj = json.loads(read_bounded(path, 1_048_576))
    except FileNotFoundError:
        return {"schema": 1, "documents": {}, **{name: {} for name in REGISTRIES}}
    if not isinstance(obj, dict) or set(obj) != {"schema", "documents", *REGISTRIES} or type(obj["schema"]) is not int or obj["schema"] != 1:
        raise ValueError("无效的管理目录。")
    token_envs = set()
    for section in REGISTRIES:
        entries = obj[section]
        if not isinstance(entries, dict) or len(entries) > LIMITS[section]:
            raise ValueError("无效的管理目录。")
        for entry_id, entry in entries.items():
            validate_id(entry_id)
            if section == "mcp" and entry_id == "personal-agent-hub":
                raise ValueError("此 ID 为 Hub 的内置 MCP 保留。")
            validate_entry(section, entry)
            if section == "mcp" and entry["token_env"]:
                if entry["token_env"] in token_envs:
                    raise ValueError("每个 MCP 服务须使用独立的令牌变量。")
                token_envs.add(entry["token_env"])
    documents = obj["documents"]
    if not isinstance(documents, dict) or len(documents) > MAX_DOCUMENTS:
        raise ValueError("无效的文档分类。")
    for document_id, entry in documents.items():
        validate_id(document_id)
        documents[document_id] = validate_document(document_id, entry, obj["sources"])
    return obj
