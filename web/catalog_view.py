"""Management navigation and registry forms."""

from html import escape
from urllib.parse import urlencode

from hub_catalog import REGISTRIES, SECTIONS, document_metadata, fingerprint

NAV = {"memory": ("记忆", "Memory"), "docs": ("文档", "Docs"), "mcp": ("MCP", "服务与工具"),
       "skills": ("Skills", "技能目录"), "sources": ("来源", "Sources"), "access": ("访问授权", "OAuth")}
INTRO = {
    "memory": "整理个人偏好、项目上下文和交接记录。发布内容保存在 Letta，供已获授权的 Agent 读取。",
    "docs": "管理可以授权给 Agent 的参考资料、操作手册和模板。每份文档独立授权。",
    "mcp": "登记远程服务和允许使用的工具。已启用的条目可导出给 Codex。",
    "skills": "登记经审阅的技能、仓库和固定版本。技能由目标设备安装。",
    "sources": "管理资料来源。在记忆或文档的分类表单中关联来源。",
    "access": "按账号设置可读取的记忆和文档。新设备使用同一账号登录后复用授权。",
}


def admin_url(section: str, **params) -> str:
    return escape("/admin?" + urlencode({"section": section, **params}))


def selection(condition: bool, attribute: str) -> str:
    return f' {attribute}' if condition else ""


def group_options(section: str, current: str) -> str:
    return ''.join(f'<option value="{key}"{selection(key == current, "selected")}>{label}</option>'
                   for key, label in SECTIONS[section][1].items())


def workspace(section: str, group: str, documents: dict, catalog: dict, subjects: dict, body: str) -> str:
    categories = {name: [] for name in ("memory", "docs")}
    for document_id in documents:
        meta = document_metadata(catalog, document_id)
        categories[meta["section"]].append(meta)
    counts = {name: len(entries) for name, entries in categories.items()}
    counts.update({name: len(catalog[name]) for name in REGISTRIES} | {"access": len(subjects)})
    nav = "".join(f'<a href="{admin_url(key)}"{selection(section == key, "aria-current=page")}>'
                  f'<span><strong>{label}</strong><small>{hint}</small></span><span class="count">{counts[key]}</span></a>'
                  for key, (label, hint) in NAV.items())
    tabs = ""
    if section in SECTIONS:
        entries = categories[section] if section in categories else catalog[section].values()
        groups = {"": "全部", **SECTIONS[section][1]}
        links = []
        for key, label in groups.items():
            count = sum(1 for entry in entries if not key or entry["group"] == key)
            href = admin_url(section, group=key) if key else admin_url(section)
            current = selection(key == group, "aria-current=page")
            links.append(f'<a href="{href}"{current}>{label}<span>{count}</span></a>')
        tabs = '<nav class="groups" aria-label="分类筛选">' + "".join(links) + '</nav>'
    return f'''<div class="workspace"><aside class="workspace-nav card"><nav aria-label="管理分区">{nav}</nav></aside>
<div class="workspace-main"><div class="workspace-heading"><h2>{NAV[section][0]}</h2><p>{INTRO[section]}</p></div>
{tabs}{body}</div></div>'''


def registry_editor(section: str, group: str, catalog: dict, documents: dict, selected: str, new: bool) -> str:
    entries = catalog[section]
    if not new and selected not in entries:
        selected = next(iter(sorted(key for key, entry in entries.items() if not group or entry["group"] == group)), "")
    entry = entries.get(selected, {}) if not new else {}
    rows = []
    for entry_id, record in sorted(entries.items()):
        if group and record["group"] != group and (new or entry_id != selected):
            continue
        active = selection(not new and entry_id == selected, "aria-current=true")
        status = "" if record["active"] else " · 已停用"
        rows.append(f'<a class="note-link"{active} href="{admin_url(section, group=group, entry=entry_id)}">'
                    f'<strong>{escape(record["label"])}</strong><span>{escape(entry_id)}{status}</span></a>')
    listing = "".join(rows) or '<p class="muted">这个分类还没有条目。</p>'
    new_link = admin_url(section, group=group, new=1)
    extra = ""
    if section == "mcp":
        extra = '''<a class="button secondary" href="/admin/export/mcp">下载 Codex 配置</a>
<p class="muted">内置 Hub 服务负责读取已授权的记忆与文档，连接说明见<a href="/connect">设备接入</a>。下方维护客户端可另行配置的工具服务。</p>'''
    body = f'''<aside class="card index"><div class="section-title"><h3>条目</h3><a class="button secondary" href="{new_link}">新建</a></div>
<nav aria-label="已登记条目">{listing}</nav></aside>'''
    if not entry and not new:
        empty = f'<section class="card"><h3>新建条目</h3><p>选定分类后填写对应的配置。</p><a class="button" href="{new_link}">开始登记</a></section>'
        return f'{extra}<div class="library">{body}{empty}</div>'

    def value(field):
        return escape(entry.get(field, ""), quote=True)

    entry_id = (f'<input type="hidden" name="entry_id" value="{escape(selected)}">' if entry else
                '<label for="entry-id">条目 ID</label><input id="entry-id" name="entry_id" pattern="[a-z][a-z0-9\\-]{0,47}" required>')
    title = escape(entry["label"]) if entry else "新建条目"
    url_label = {"mcp": "Streamable HTTP 地址", "skills": "Git 仓库 HTTPS 地址", "sources": "来源 HTTPS 地址"}[section]
    current_group = entry.get("group", group or next(iter(SECTIONS[section][1])))
    fields = ""
    if section == "mcp":
        tools = escape("\n".join(entry.get("tools", [])))
        fields = f'''<label for="tools">允许的工具名（每行一个）</label><textarea id="tools" name="tools" rows="5" maxlength="8256" required>{tools}</textarea>
<label for="token-env">客户端令牌环境变量名（可选）</label><input id="token-env" name="token_env" value="{value("token_env")}" maxlength="64" placeholder="HUB_MCP_REFERENCE_DOCS">
<p class="muted">实际凭据保存在客户端所用的密钥管理器。使用 OAuth 的服务可留空。</p>'''
    elif section == "skills":
        fields = f'''<label for="skill">技能名（SKILL.md 中的 name）</label><input id="skill" name="skill" value="{value("skill")}" maxlength="64" required>
<label for="commit">已审阅的 Git 提交 SHA</label><input id="commit" name="commit" value="{value("commit")}" pattern="[a-f0-9]{{40}}" required>
<p class="muted">在目标设备检出这一提交，再使用仓库提供的 <code>scripts/configure-codex.py</code> 安装内置技能，或用锁定版本的 Skills CLI 安装外部技能。</p>'''
    elif entry:
        linked = []
        for doc_id in sorted(documents):
            meta = document_metadata(catalog, doc_id)
            if selected in meta["sources"]:
                linked.append(f'<li><a href="{admin_url(meta["section"], doc=doc_id)}">{escape(doc_id)}</a></li>')
        linked_docs = '<ul>' + ''.join(linked) + '</ul>' if linked else '<p>暂无关联的记忆或文档。</p>'
        open_url = f'<a href="{value("url")}" rel="noreferrer">打开来源</a>' if entry["url"] else ""
        fields = f'<div class="registry-links">{open_url}<h4>引用此来源的条目</h4>{linked_docs}</div>'

    checked = selection(entry.get("active", False), "checked")
    required = ' required' if section != "sources" else ""
    url_hint = '（人工维护的来源可留空）' if section == "sources" else ""
    form = f'''<section class="card editor"><h3>{title}</h3>
<form method="post" action="/admin/registry">
<input type="hidden" name="section" value="{section}"><input type="hidden" name="expected" value="{fingerprint(entry) if entry else ''}">{entry_id}
<label for="label">名称</label><input id="label" name="label" value="{value("label")}" maxlength="80" required>
<label for="group">分类</label><select id="group" name="group">{group_options(section, current_group)}</select>
<label for="url">{url_label}{url_hint}</label><input id="url" type="url" name="url" value="{value("url")}" maxlength="1000" placeholder="https://"{required}>
{fields}
<label class="check"><input type="checkbox" name="active" value="yes"{checked}> 启用条目</label>
<div class="actions"><label class="check"><input type="checkbox" name="confirm" value="yes" required> 我已检查配置</label>
<button type="submit">保存条目</button></div></form></section>'''
    return f'{extra}<div class="library">{body}{form}</div>'
