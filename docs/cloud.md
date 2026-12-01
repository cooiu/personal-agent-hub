# 云端控制台与 Agent 接入

云版仍在同一台 VPS 上运行 Letta。Caddy 对外提供 HTTPS，经过浏览器管理密码验证后才会把 `/admin` 交给控制台。控制台通过本机文件锁与终端管理命令协调，直接复用原有 Git 发布逻辑。它负责内容与客户端能力的分区管理，以及 OAuth 账号授权。备份、恢复和服务部署通过原有运维命令执行。控制台没有 Docker socket，也没有容器网络。

公网 `/mcp` 使用独立的只读网关。网关验证 OAuth 访问令牌的签名、签发者、资源受众、有效期与读取权限，再按签发者和用户 `sub` 查询主题授权。旧的本地 SSH 凭据继续使用原有通道。公网 OAuth 网关不加载这些旧凭据。浏览器管理凭据和 Agent 的 OAuth 登录是独立的权限。网关和控制台通过私有 Unix socket 与 Caddy 通信。[Caddy HTTPS](https://caddyserver.com/docs/automatic-https) · [OpenAI MCP OAuth](https://developers.openai.com/plugins/build/auth)

## 网页管理结构

管理路径为「分区 → 分类 → 条目」。分类用于浏览和定位，每个账号分别授权到具体条目。

| 分区 | 预置分类 | 管理方式 |
| --- | --- | --- |
| MCP | 检索工具、工作流工具、通用工具 | 登记 HTTPS Streamable HTTP 服务、填写工具允许列表、启停或导出 Codex TOML。导出配置默认每次调用由客户端提示确认。凭据保存在客户端，目录只记录可选的专用 `HUB_MCP_` 环境变量名称。 |
| Skills | 开发、研究、运维、通用工作流 | 登记技能名称、Git 仓库地址和已审阅的完整提交 SHA，按条目授权和启停。 |
| 记忆 | 一般记忆、个人偏好、项目上下文、交接记录 | 编辑和发布 Markdown，查看 Letta 版本与读者，移动分类或撤下。较早发布的内容默认归入记忆，通用记忆初始归入个人偏好。 |
| 文档 | 参考资料、操作手册、模板 | 同样通过 Letta 发布经过检查的 Markdown。可与记忆互相移动分类，授权继续绑定原条目 ID。新条目默认没有读者。 |
| 来源 | 网站与文档站、代码仓库、人工维护 | 登记出处，关联到具体记忆或文档；从来源页面可回看引用它的条目。停用保留已有引用，并阻止新增引用。内容整理与发布由管理者确认。 |
| 访问授权 | OAuth 账号 | 分别勾选该账号可读的记忆、文档、MCP 条目和 Skills 条目。账号授权与分类独立。 |

MCP 和 Skills 条目停用后，从 Hub 的客户端清单和 MCP 配置导出中消失。重新启用同一条目会恢复已有授权。已下载的配置、安装的技能以及第三方服务令牌由客户端或第三方服务分别管理。来源只记录出处和引用关系，自动抓取和同步未实现。资料目录随加密备份恢复，OAuth 授权需单独重新配置。 [备份与恢复](operations.md#back-up-and-recover)

## 在自己的 VPS 上部署

1. 安装 Python 3.12、Git、Docker Engine 和 Compose，准备一个具备本机 Docker 权限的非 root 运维用户。将域名的 A 或 AAAA 记录指向 VPS。允许 Caddy 的 80 和 443 入站，保留已验证的 SSH 运维入口。如果已有反向代理占用 80 或 443，先在运维侧规划入口，避免互相覆盖。旧版升级先做一次备份。 [运维手册](operations.md)
2. 选用已配置的 OAuth 2.1 身份提供商。它必须支持授权码流程和 `S256` PKCE，并且提供允许 Codex 使用的公开客户端 CIMD 或 DCR。它需要为 `https://你的域名/mcp` 签发 RS256 JWT 访问令牌，并授予配置中的读取 scope（默认 `hub:read`）。签发者、JWKS、受众和可能的回调规则必须用实际域名和客户端配置。参见下方的身份提供商设置。
3. 复制 `cloud.env.example` 为 `cloud.env`，填入域名、证书邮箱、issuer、JWKS HTTPS 地址和 scope。这个文件不含密码或 OAuth 客户端密钥。然后运行：

   ```bash
   python3 scripts/cloud.py doctor
   python3 scripts/cloud.py prepare
   python3 scripts/cloud.py password
   python3 scripts/cloud.py deploy
   python3 scripts/cloud.py status
   ```

4. 打开 `https://你的域名/admin`，用户名为 `owner`，密码为 `password` 命令中设置的值。在 OAuth 账号授权中填入你在身份提供商中的稳定用户 ID（`sub`），并分别勾选该账号可使用的条目。同一个 `sub` 在新设备上登录后会复用这些授权。若需要给不同客户端不同的访问范围，可以在提供商中使用不同账号，分别授权。
5. 打开 `https://你的域名/connect` 并复制接入指令给 Agent。`/connect.json` 公开提供 MCP 地址、传输方式和认证类型。接入页只公布连接说明。

`doctor` 对照提供商公开的 discovery 检查 issuer、JWKS 地址、PKCE 和注册元数据。用实际客户端登录再验证一次，确认访问令牌的 `aud` 精确为 `https://你的域名/mcp`、scope 含 `hub:read`（或你设置的值），且签发者对应正确账号。若变更 issuer，需要有意识地重新建立授权；旧 issuer 的账号表会被拒绝。轮换管理密码后重新执行 `cloud.py deploy`，边缘服务会加载新密码散列。账号授权和主题范围的变更随请求生效。

### 身份提供商设置

自托管可以选已有 Keycloak。按上游 MCP 指南配置你的 realm、MCP 资源、客户端注册策略，以及能够绑定资源受众的机制。Keycloak 将 CIMD 与 Resource Indicators 文档标为实验功能；如果选择这些选项，应在目标版本上核对兼容性。开启 CIMD 时限制可接受的客户端元数据来源和回调，避免公开信任任意客户端。若已有经过运维的 OAuth 提供商，也可以使用支持 MCP 的 Auth0 等服务；分别配置该产品的 Resource Parameter Compatibility 或等效资源绑定选项。本仓库接入提供商的标准 HTTPS 接口。身份服务的部署和账号创建在你的运维环境中完成。[Keycloak MCP 指南](https://www.keycloak.org/securing-apps/mcp-authz-server) · [OpenAI 身份提供商说明](https://developers.openai.com/plugins/build/auth#choosing-an-identity-provider)

## 使用一个地址接入

### Codex 本地客户端

告诉拥有本机配置权限的 Agent：`请把 https://你的域名/mcp 添加为当前 Codex 的 MCP 服务 personal_agent_hub。需要授权时请让我在浏览器登录。完成后搜索我有权读取的记忆，并通过 client_profile 查看已授权的 MCP 和 Skills。安装或修改客户端配置前请我确认。`

对应的命令如下。若 `mcp add` 已经触发授权并成功完成，可以跳过单独的 `mcp login`。

```bash
codex mcp add personal_agent_hub --url https://你的域名/mcp
codex mcp login personal_agent_hub
codex mcp list
```

无浏览器的环境可用 `codex mcp login personal_agent_hub --no-browser`，在可用的浏览器中打开终端给出的授权地址，并按 Codex 的提示粘贴回调。将回调交给发起授权的 Codex 终端。不同机器的第一次授权仍需要你本人完成。宿主沙箱或组织策略限制配置变更时，由实际有权限的客户端执行。完成后，如当前会话尚未加载工具，重启会话再用 `/mcp` 查验。

Agent 可用 `client_profile(section="mcp")` 或 `client_profile(section="skills")` 查看清单，再带 `id` 获取单项详情。MCP 项返回可审阅的 TOML，Skills 项返回仓库、完整提交 SHA 和技能名。目标设备上的操作者审阅后，可将 TOML 合并进 Codex 配置，或检出指定提交，再用版本固定的 Skills CLI 安装。

```bash
npx --yes skills@1.9.1 add /path/to/reviewed-checkout --skill reviewed-skill --agent codex --global --copy --yes
```

Hub 只提供能力清单。每项第三方 MCP 服务的令牌与 OAuth 授权仍在各自客户端配置。 [Skills CLI 命令](https://github.com/vercel-labs/skills/blob/v1.9.1/docs/commands.md) · [Codex MCP 配置与登录](https://learn.chatgpt.com/docs/extend/mcp)

### ChatGPT 网页版

具备自定义 MCP 插件权限的账号可在插件页面添加 `https://你的域名/mcp`，选择 OAuth，按该工作区提供的客户端注册方式与回调 URI 完成设置。安装并选用该插件后，再发起读取。插件添加、组织授权和首次 OAuth 登录发生在 ChatGPT 与身份提供商的界面。普通聊天的接入需要先完成插件设置。ChatGPT 网页版的该连接用于读取已授权内容，Codex 配置和本机 Skills 由目标设备安装流程处理。在实际账号上用无敏感内容的主题验收。 [ChatGPT 自定义 MCP 插件](https://developers.openai.com/api/docs/guides/custom-mcp-server) · [账号和工作区限制](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt)

### Responses API

使用自行编写的客户端时，可在请求中配置 `type: "mcp"`、`server_url: "https://你的域名/mcp"` 和 `authorization`。应用从相同身份提供商取得当前用户的 Hub 访问令牌后交给 API。使用 `allowed_tools` 约束为本次任务需要的工具，例如 `search` 与 `fetch`。授权请求和刷新由你的应用处理。 [Responses API MCP 指南](https://developers.openai.com/api/docs/guides/tools-connectors-mcp)

### 部署验收

- `GET /connect.json` 返回部署的 HTTPS MCP 地址。`GET /.well-known/oauth-protected-resource/mcp` 返回相符的资源和签发者。未登录访问 `/admin` 或 `/mcp` 返回 HTTP 401。
- 在管理网页发布无敏感内容的测试主题。通过实际 Agent 完成 OAuth，然后查找新主题。再授权一个 MCP 或 Skill 条目，使用 `client_profile` 检查只返回该账号获准且启用的条目。用另一个账号或撤销授权验证访问限制。
- 确认 Caddy 是唯一发布公网端口的容器。保护 `runtime/cloud/basic-auth`、Caddy 的证书数据和持久化记忆。备份归档不携带 OAuth 账号授权与管理密码；恢复后重新授权和设置管理密码。
