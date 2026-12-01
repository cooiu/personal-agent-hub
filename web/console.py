"""Owner console. Caddy authenticates the browser before using its private socket."""

import fcntl
import hashlib
import json
import os
import subprocess
from html import escape
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from starlette.routing import Route

from catalog_view import NAV, admin_url, registry_editor, selection, workspace
from cloud_auth import SUBJECT, CloudSettings, load_identities, validate_catalog_grants
from codex_mcp import mcp_table
from hub_catalog import (CATALOG, ENTRY_FIELDS, LIMITS, REGISTRIES, SECTIONS, document_metadata, fingerprint,
                         load_catalog, validate_document, validate_entry)
from hub_data import CLIENT_CATALOG_LIMITS, PERSONAL_CONTEXT, READER_NAME, load_readers, load_snapshot, validate_grants, validate_id
import hub
from server import health, serve_socket, title_for

ASSETS = Path(__file__).with_name("assets")
PROXY_HEADER = "x-hub-console"


class Conflict(ValueError):
    pass


def render_page(title: str, content: str, *, admin=False, wide=False) -> str:
    nav = ('<a href="/admin" aria-current="page">管理</a><a href="/connect">接入说明</a>' if admin
           else '<a href="/connect" aria-current="page">接入说明</a><a href="/admin">管理</a>')
    layout = " container-wide" if wide else ""
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} · Personal Agent Hub</title><link rel="stylesheet" href="/assets/hub.css">
<script src="/assets/hub.js" defer></script></head><body>
<header><div class="bar"><a class="brand" href="/connect">Personal Agent Hub</a><nav aria-label="主导航">{nav}</nav></div></header>
<main class="container{layout}">{content}</main></body></html>'''


def connection_panel(settings: CloudSettings) -> str:
    url = escape(settings.resource)
    prompt = escape(f"请把 {settings.resource} 添加为当前 Codex 环境的 MCP 服务 personal_agent_hub。需要授权时请让我在浏览器登录，接入后搜索我有权读取的记忆，并通过 client_profile 查看已授权的工具和技能。安装或修改客户端配置前请让我确认。")
    return f'''<section class="card connection">
<h2>连接 Agent</h2><p>把下面这段话发给新设备上的 Codex。有命令行权限的 Agent 可添加服务并发起登录。</p>
<div class="copy"><code id="agent-prompt">{prompt}</code><button type="button" class="secondary" data-copy="agent-prompt">复制接入指令</button></div>
<details><summary>终端命令</summary><pre><code>codex mcp add personal_agent_hub --url {url}
codex mcp login personal_agent_hub
codex mcp list</code></pre><p>无浏览器的终端可为登录命令加 <code>--no-browser</code>。完成授权后，必要时重启当前 Codex 会话。</p></details>
</section>'''


def recipient_labels(document_id: str, readers: dict, subjects: dict) -> list[str]:
    ssh = [f"本地 · {name}" for name, reader in readers.items() if document_id in reader["allow"]]
    remote = [f"OAuth · {reader['label']}" for reader in subjects.values() if document_id in reader["allow"]]
    return sorted(ssh + remote)


def recipient_digest(document_id: str, readers: dict, subjects: dict) -> str:
    groups = [sorted(name for name, reader in registry.items() if document_id in reader["allow"])
              for registry in (readers, subjects)]
    return hashlib.sha256(json.dumps(groups).encode()).hexdigest()


def note_title(document_id: str, text: str) -> str:
    return "通用记忆" if document_id == PERSONAL_CONTEXT else title_for(document_id, text)


def classification_fields(section: str, meta: dict, sources: dict, *, move: bool) -> str:
    choices = []
    for kind in ("memory", "docs") if move else (section,):
        options = []
        for key, title in SECTIONS[kind][1].items():
            active = selection(meta["section"] == kind and meta["group"] == key, "selected")
            options.append(f'<option value="{kind}/{key}"{active}>{title}</option>')
        choices.append(f'<optgroup label="{SECTIONS[kind][0]}">{"".join(options)}</optgroup>')
    source_rows = []
    for source_id, source in sorted(sources.items()):
        selected = source_id in meta["sources"]
        if not source["active"] and not selected:
            continue
        href = admin_url("sources", entry=source_id)
        checked = selection(selected, "checked")
        status = "" if source["active"] else "（已停用）"
        source_rows.append(f'<label class="check"><input type="checkbox" name="sources" value="{source_id}"{checked}> '
                           f'<a href="{href}">{escape(source["label"])}</a>{status}</label>')
    source_fields = ''.join(source_rows) or f'<p class="muted">可在<a href="{admin_url("sources")}">来源</a>中登记资料出处。</p>'
    return f'''<label for="classification">分类</label><select id="classification" name="classification">{"".join(choices)}</select>
<fieldset><legend>关联来源（最多 8 个）</legend><div class="source-list">{source_fields}</div></fieldset>'''


def note_editor(documents: dict, section: str, group: str, selected: str, new: bool,
                readers: dict, subjects: dict, catalog: dict) -> str:
    label = SECTIONS[section][0]
    ids = [document_id for document_id in documents
           if document_metadata(catalog, document_id)["section"] == section
           and (not group or document_metadata(catalog, document_id)["group"] == group)]
    if (selected not in documents or document_metadata(catalog, selected)["section"] != section
            or (not new and group and selected not in ids)):
        selected = PERSONAL_CONTEXT if PERSONAL_CONTEXT in ids else min(ids, default="")
    rows = []
    for document_id in sorted(ids):
        doc = documents[document_id]
        active = selection(not new and selected == document_id, "aria-current=true")
        href = admin_url(section, group=group, doc=document_id)
        title = escape(note_title(document_id, doc["text"]))
        rows.append(f'<a class="note-link"{active} href="{href}"><strong>{title}</strong><span>{document_id}</span></a>')
    listing = "".join(rows) or '<p class="muted">这个分类还没有条目。</p>'
    new_link = admin_url(section, group=group, new=1)
    index = f'''<aside class="card index"><div class="section-title"><h3>{label}条目</h3>
<a class="button secondary" href="{new_link}">新建</a></div><nav aria-label="{label}条目">{listing}</nav></aside>'''
    if not new and not selected:
        return f'''<div class="library">{index}<section class="card"><h3>新建{label}</h3>
<p>选择分类，填写 Markdown 内容，检查后发布。</p><a class="button" href="{new_link}">开始编辑</a></section></div>'''
    doc = {} if new else documents[selected]
    revision = doc.get("revision", "")
    id_field = ('<label for="document-id">条目 ID</label><input id="document-id" name="document_id" '
                'pattern="[a-z][a-z0-9\\-]{0,47}" placeholder="project-handoff" required>' if new else
                f'<input type="hidden" name="document_id" value="{selected}">')
    name = f"新建{label}" if new else escape(note_title(selected, doc["text"]))
    target = "" if new else selected
    audience = recipient_digest(target, readers, subjects)
    detail = f'发布后，可在<a href="{admin_url("access")}">访问授权</a>中选择读者。' if new else f"Letta 版本 {revision[:12]}"
    visible = escape("、".join(recipient_labels(target, readers, subjects)) or "暂无授权读者")
    withdraw = ""
    if not new and selected != PERSONAL_CONTEXT:
        withdraw = f'''<form class="withdraw" action="/admin/withdraw" method="post">
<input type="hidden" name="document_id" value="{selected}"><input type="hidden" name="revision" value="{revision}">
<label class="check"><input type="checkbox" name="confirm" value="yes" required> 同意撤下条目及其访问授权</label>
<button class="danger" type="submit">撤下{label}</button></form>'''
    classification = ""
    initial_classification = ""
    if new:
        meta = {"section": section, "group": group or next(iter(SECTIONS[section][1])), "sources": []}
        initial_classification = classification_fields(section, meta, catalog["sources"], move=False)
    else:
        meta = document_metadata(catalog, selected)
        classification = f'''<section class="card classification"><h3>分类与来源</h3>
<form action="/admin/classify" method="post">{id_field}
<input type="hidden" name="expected" value="{fingerprint(meta)}"><input type="hidden" name="revision" value="{revision}">
{classification_fields(section, meta, catalog["sources"], move=selected != PERSONAL_CONTEXT)}
<div class="actions"><label class="check"><input type="checkbox" name="confirm" value="yes" required> 确认修改分类和来源</label>
<button class="secondary" type="submit">保存分类</button></div></form></section>'''
    return f'''<div class="library">{index}<div><section class="card editor"><h3>{name}</h3>
<p class="muted">{detail}</p><p class="scope">读取范围　{visible}</p>
<form action="/admin/publish" method="post"><input type="hidden" name="revision" value="{revision}">
<input type="hidden" name="audience" value="{audience}">{id_field}{initial_classification}
<label for="markdown">Markdown 内容</label><textarea id="markdown" name="text" rows="12" maxlength="8192" required>
{escape(doc.get("text", ""))}</textarea>
<div class="actions"><label class="check"><input type="checkbox" name="confirm" value="yes" required> 我已检查内容和读取范围</label>
<button type="submit">发布{label}</button></div></form>{withdraw}</section>{classification}</div></div>'''


def identity_editor(documents: dict, subjects: dict, edit: str, catalog: dict) -> str:
    current = subjects.get(edit, {})
    options = []
    for section in ("memory", "docs"):
        items = []
        for document_id in sorted(documents):
            meta = document_metadata(catalog, document_id)
            if meta["section"] != section:
                continue
            checked = selection(document_id in current.get("allow", []), "checked")
            group = SECTIONS[section][1][meta["group"]]
            items.append(f'<label class="check"><input type="checkbox" name="allow" value="{document_id}"{checked}> '
                         f'{document_id}<span class="muted"> · {group}</span></label>')
        if items:
            options.append(f'<fieldset><legend>可读取的{SECTIONS[section][0]}</legend>{"".join(items)}</fieldset>')
    for section in CLIENT_CATALOG_LIMITS:
        items = []
        current_ids = current.get("catalog", {}).get(section, [])
        for entry_id, entry in sorted(catalog[section].items()):
            if not entry["active"] and entry_id not in current_ids:
                continue
            checked = selection(entry_id in current_ids, "checked")
            status = '（已停用）' if not entry["active"] else ""
            items.append(f'<label class="check"><input type="checkbox" name="catalog_{section}" value="{entry_id}"{checked}> '
                         f'{escape(entry["label"])}{status}</label>')
        if items:
            options.append(f'<fieldset><legend>可读取的 {SECTIONS[section][0]} 配置</legend>{"".join(items)}</fieldset>')
    rows = []
    for subject, reader in sorted(subjects.items(), key=lambda item: item[1]["label"]):
        link = admin_url("access", identity=subject)
        client_count = sum(len(values) for values in reader.get("catalog", {}).values())
        scope = "、".join(reader["allow"])
        if client_count:
            scope = (scope + " · " if scope else "") + f"{client_count} 个客户端条目"
        scope = scope or "无读取权限"
        rows.append(f'<a class="note-link" href="{link}"><strong>{escape(reader["label"])}</strong>'
                    f'<span>{escape(scope)}</span></a>')
    listing = "".join(rows) or '<p class="muted">暂无授权身份。</p>'
    subject = escape(edit if current else "")
    label = escape(current.get("label", ""))
    revoke = ""
    if current:
        revoke = f'''<form class="withdraw" method="post" action="/admin/identity/revoke"><input type="hidden" name="subject" value="{subject}">
<label class="check"><input type="checkbox" name="confirm" value="yes" required> 撤销这个账号的所有读取权限</label>
<button type="submit" class="danger">撤销账号授权</button></form>'''
    return f'''<section class="card access" id="access"><div class="section-title"><h2>OAuth 账号授权</h2>
<a href="/admin?section=access" class="button secondary">添加账号</a></div>
<div class="access-grid"><div>{listing}</div><div><form method="post" action="/admin/identity">
<label for="subject">身份提供商的用户 ID（sub）</label><input id="subject" name="subject" value="{subject}" maxlength="255" required {'readonly' if current else ''}>
<label for="label">显示名称</label><input id="label" name="label" value="{label}" pattern="[a-z][a-z0-9\\-]{{0,47}}" placeholder="personal" required>
{''.join(options)}
<div class="actions"><label class="check"><input type="checkbox" name="confirm" value="yes" required> 确认授权范围</label>
<button type="submit">保存授权</button></div></form>{revoke}</div></div></section>'''


def console_app(settings: CloudSettings, data: Path, readers: Path, grants: Path, lock_path: Path):
    host = urlsplit(settings.origin).netloc
    catalog_path = data / "published" / CATALOG

    async def connect(_request):
        content = f'''<h1>连接 Personal Agent Hub</h1>{connection_panel(settings)}
<section class="card"><h2>ChatGPT 网页版</h2><p>如果账号或工作区允许自定义 MCP 插件，在 ChatGPT 的插件设置中添加下方地址，并选择 OAuth。</p>
<div class="copy"><code id="mcp-url">{escape(settings.resource)}</code><button type="button" class="secondary" data-copy="mcp-url">复制 MCP 地址</button></div></section>'''
        return HTMLResponse(render_page("接入说明", content))

    async def descriptor(_request):
        return JSONResponse({"name": "personal_agent_hub", "transport": "streamable-http", "mcp_url": settings.resource,
                             "authentication": "oauth", "instructions_url": settings.origin + "/connect"})

    async def asset(request):
        file = request.path_params["file"]
        if file not in {"hub.css", "hub.js"}:
            return PlainTextResponse("Not found", 404)
        return FileResponse(ASSETS / file)

    async def readiness(_request):
        try:
            load_snapshot(data / "published" / "context.json")
            load_identities(grants, settings.issuer)
            load_catalog(catalog_path)
        except (ValueError, OSError):
            return PlainTextResponse("unready\n", 503)
        return PlainTextResponse("ready\n")

    async def dashboard(request):
        try:
            documents = load_snapshot(data / "published" / "context.json")["documents"]
            subjects = load_identities(grants, settings.issuer)["subjects"]
            legacy = load_readers(readers)
            catalog = load_catalog(catalog_path)
        except (ValueError, OSError):
            return PlainTextResponse("发布数据暂不可用，请检查服务状态。", 503)
        query = request.query_params
        selected = query.get("doc", PERSONAL_CONTEXT)
        section = query.get("section") or ("access" if "identity" in query else document_metadata(catalog, selected)["section"])
        if section not in NAV:
            return PlainTextResponse("未找到这个管理分区。", 404)
        group = query.get("group", "")
        if group and (section not in SECTIONS or group not in SECTIONS[section][1]):
            return PlainTextResponse("未找到这个分类。", 404)
        new = query.get("new") == "1"
        if section in REGISTRIES:
            body = registry_editor(section, group, catalog, documents, query.get("entry", ""), new)
        elif section == "access":
            body = identity_editor(documents, subjects, query.get("identity", ""), catalog)
        else:
            body = note_editor(documents, section, group, selected, new, legacy, subjects, catalog)
        success = '<div class="notice" role="status">更改已保存。</div>' if query.get("saved") == "1" else ""
        if query.get("classify_pending") == "1":
            success = '<div class="notice" role="status">内容已发布。分类保存未确认，可在「分类与来源」中核对并重试。</div>'
        content = (f'<div class="page-title"><h1>个人 Hub 管理</h1><a href="/connect" class="button secondary">设备接入</a></div>{success}'
                   + workspace(section, group, documents, catalog, subjects, body))
        return HTMLResponse(render_page("管理", content, admin=True, wide=True))

    async def export_mcp(_request):
        try:
            entries = load_catalog(catalog_path)["mcp"]
        except (ValueError, OSError):
            return PlainTextResponse("MCP 目录暂不可用。", 503)
        tables = [mcp_table(entry_id, entry["url"], entry["tools"], entry["token_env"] or None)
                  for entry_id, entry in sorted(entries.items()) if entry["active"]]
        body = "# Personal Agent Hub — review before merging into Codex config.toml\n"
        if tables:
            body += "\n" + "\n\n".join(tables) + "\n"
        return PlainTextResponse(body, headers={"Content-Disposition": 'attachment; filename="hub-mcp.toml"'})

    def redirect(section, **params):
        return "/admin?" + urlencode({"section": section, "saved": 1, **params})

    def save_registry(catalog, value):
        section = value("section")
        if section not in REGISTRIES:
            raise ValueError("请选择有效的目录。")
        entry_id = validate_id(value("entry_id"))
        if section == "mcp" and entry_id == "personal-agent-hub":
            raise ValueError("此 ID 为 Hub 的内置 MCP 保留。")
        entries = catalog[section]
        current = entries.get(entry_id)
        if value("expected") != (fingerprint(current) if current else ""):
            raise Conflict("该条目已更新，请刷新页面。")
        if current is None and len(entries) >= LIMITS[section]:
            raise ValueError("目录已达到条目上限。")
        entry = {name: value(name).strip() for name in ("label", "group", *ENTRY_FIELDS[section])}
        active = value("active")
        if active not in {"", "yes"}:
            raise ValueError("无效的启用状态。")
        entry["active"] = active == "yes"
        if section == "mcp":
            entry["tools"] = [tool.strip() for tool in entry["tools"].splitlines() if tool.strip()]
            env = entry["token_env"]
            if env and any(record["token_env"] == env for key, record in entries.items() if key != entry_id):
                raise ValueError("每个 MCP 服务须使用独立的令牌变量。")
        entries[entry_id] = validate_entry(section, entry)
        hub.save_json(catalog_path, catalog)
        return redirect(section, group=entry["group"], entry=entry_id)

    def classify(document_id, catalog, value, fields):
        section, separator, group = value("classification").partition("/")
        if not separator:
            raise ValueError("请选择分类。")
        meta = validate_document(document_id, {"section": section, "group": group, "sources": fields.get("sources", [])},
                                 catalog["sources"])
        previous_sources = document_metadata(catalog, document_id)["sources"]
        if any(not catalog["sources"][source]["active"] for source in set(meta["sources"]) - set(previous_sources)):
            raise Conflict("有来源已停用，请刷新后选择。")
        return meta

    def change(path, fields):
        def value(name):
            values = fields.get(name, [""])
            if len(values) != 1:
                raise ValueError("表单包含重复字段。")
            return values[0]

        if value("confirm") != "yes":
            raise ValueError("请确认本次操作。")
        with lock_path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            catalog = load_catalog(catalog_path)
            if path == "/admin/registry":
                return save_registry(catalog, value)
            snapshot = hub.verify_snapshot(data)
            documents = snapshot["documents"]
            if path in {"/admin/publish", "/admin/withdraw", "/admin/classify"}:
                document_id = validate_id(value("document_id"))
                previous = documents.get(document_id, {}).get("revision", "")
                if value("revision") != previous:
                    raise Conflict("该条目已更新，请刷新页面后重新检查。")
                current = document_metadata(catalog, document_id)
                if path.endswith("/withdraw"):
                    hub.withdraw_document(data, readers, grants, document_id)
                    return redirect(current["section"], group=current["group"])
                if path.endswith("/classify"):
                    if not previous or value("expected") != fingerprint(current):
                        raise Conflict("该分类已更新，请刷新页面后重新检查。")
                    meta = classify(document_id, catalog, value, fields)
                    catalog["documents"][document_id] = meta
                    hub.save_json(catalog_path, catalog)
                    return redirect(meta["section"], group=meta["group"], doc=document_id)
                subjects = load_identities(grants, settings.issuer)["subjects"]
                if value("audience") != recipient_digest(document_id, load_readers(readers), subjects):
                    raise Conflict("读取范围已变更，请刷新页面后重新检查。")
                meta = current
                if value("classification"):
                    if previous:
                        raise Conflict("该 ID 已发布，请在分类表单中修改。")
                    meta = classify(document_id, catalog, value, fields)
                text = value("text").replace("\r\n", "\n")
                hub.publish(data, snapshot["agent_id"], text.encode(), document_id=document_id)
                if meta != current:
                    catalog["documents"][document_id] = meta
                    try:
                        hub.save_json(catalog_path, catalog)
                    except OSError:
                        return "/admin?" + urlencode({"doc": document_id, "classify_pending": 1})
                return redirect(meta["section"], group=meta["group"], doc=document_id)
            subject = value("subject")
            if not SUBJECT.fullmatch(subject):
                raise ValueError("请输入身份提供商中的稳定用户 ID。")
            policy = load_identities(grants, settings.issuer)
            subjects = policy["subjects"]
            if path.endswith("/revoke"):
                if subject not in subjects:
                    raise ValueError("未找到这个账号。")
                del subjects[subject]
            else:
                label = value("label")
                if not READER_NAME.fullmatch(label):
                    raise ValueError("显示名称须以小写字母开头，可含数字和连字符。")
                if any(entry["label"] == label for key, entry in subjects.items() if key != subject):
                    raise ValueError("这个显示名称已被另一个身份使用。")
                allow = validate_grants(fields.get("allow", []))
                if set(allow) - documents.keys():
                    raise Conflict("有主题已撤下，请刷新页面。")
                if len(subjects) >= 200 and subject not in subjects:
                    raise ValueError("OAuth 授权列表已满。")
                client_grants = validate_catalog_grants({section: fields.get(f"catalog_{section}", [])
                                                         for section in CLIENT_CATALOG_LIMITS})
                previous_grants = subjects.get(subject, {}).get("catalog", {})
                for section, ids in client_grants.items():
                    for entry_id in ids:
                        entry = catalog[section].get(entry_id)
                        if entry is None or (not entry["active"] and entry_id not in previous_grants.get(section, [])):
                            raise Conflict("有客户端条目已停用或不存在，请刷新页面。")
                subjects[subject] = {"label": label, "allow": allow}
                if client_grants:
                    subjects[subject]["catalog"] = client_grants
            hub.save_json(grants, policy)
            return redirect("access")

    async def mutation(request: Request):
        if request.headers.getlist("origin") != [settings.origin]:
            return PlainTextResponse("Forbidden", 403)
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
            return PlainTextResponse("Unsupported media type", 415)
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 48_000:
                return PlainTextResponse("表单太大。", 413)
        try:
            fields = parse_qs(body.decode("ascii"), keep_blank_values=True, errors="strict", max_num_fields=120)
            return RedirectResponse(await run_in_threadpool(change, request.url.path, fields), 303)
        except ValueError as error:
            message = f'<section class="card"><h1>无法保存更改</h1><p>{escape(str(error))}</p><a href="/admin">返回管理</a></section>'
            return HTMLResponse(render_page("无法保存更改", message, admin=True), 409 if isinstance(error, Conflict) else 400)
        except (OSError, subprocess.CalledProcessError):
            return PlainTextResponse("存储暂不可用，请检查服务状态。", 503)

    app = Starlette(routes=[Route("/", connect), Route("/connect", connect), Route("/connect.json", descriptor),
                            Route("/assets/{file}", asset), Route("/healthz", readiness), Route("/admin", dashboard),
                            Route("/admin/export/mcp", export_mcp),
                            *[Route(path, mutation, methods=["POST"]) for path in
                              ("/admin/publish", "/admin/withdraw", "/admin/classify", "/admin/registry", "/admin/identity", "/admin/identity/revoke")]])

    async def secured(scope, receive, send):
        async def secure_headers(message):
            if message["type"] == "http.response.start":
                message["headers"] += [(b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff"),
                                       (b"referrer-policy", b"no-referrer"), (b"x-frame-options", b"DENY"),
                                       (b"content-security-policy", b"default-src 'none'; style-src 'self'; script-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")]
            await send(message)

        if scope["type"] == "http":
            request = Request(scope)
            if request.url.path != "/healthz" and request.headers.getlist("host") != [host]:
                await PlainTextResponse("Misdirected request", 421)(scope, receive, secure_headers)
                return
            if request.url.path == "/admin" or request.url.path.startswith("/admin/"):
                if request.headers.getlist(PROXY_HEADER) != ["owner"]:
                    await PlainTextResponse("Unauthorized", 401)(scope, receive, secure_headers)
                    return
        await app(scope, receive, secure_headers)

    return secured


if __name__ == "__main__":
    import sys

    socket_path = Path("/socket/console.sock")
    if sys.argv[1:] == ["health"]:
        sys.exit(0 if health(socket_path) else 1)
    settings = CloudSettings(os.environ["HUB_PUBLIC_ORIGIN"], os.environ["HUB_OIDC_ISSUER"],
                             os.environ["HUB_OIDC_JWKS_URL"], os.environ.get("HUB_OIDC_SCOPE", "hub:read"))
    serve_socket(socket_path, console_app(settings, hub.DATA, hub.READERS, hub.IDENTITIES, hub.RUNTIME / "operator.lock"))
