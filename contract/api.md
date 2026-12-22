# contract/api.md — PLW 前后端接口契约（v1.7.0 R0）

> 依据 v1.7.0 §3 R0.3：覆盖 **PLW 全部页面**，逐页列出接口、关键字段、错误码。
> 本文件是 R1 起前端接入的**唯一契约来源**：前端只按本契约消费 JSON，不解析 HTML 模板。
> traveler-svc（工单/需求池/harness 派工子系统）已于 v2.0 整体裁撤，其 `/api/traveler/*`、`/api/ops/*` 契约随服务一并退役（历史版本见 git）。
> v2.1 后端裁撤：DSH 全部集成（`/api/settings/dsh*`、`/api/agent/*`、`/api/wiki/analyze`）与待办/计划/定时任务（`/api/todos`、`/api/plans`、`/api/automation/*`、`/api/scheduler/*`）整体退役（历史版本见 git）；`/shell` 保留桌面壳兼容 302 → `/app`（SPA）。
> v2.2 死路由清理：folder 域（`/api/folders*`，保留 `Folder` 模型）、weather 域（`/api/weather/*`）、mcp_client 遗留管理端点（`/api/mcp/builtin|services|servers|servers/<name>|tools`、`/api/skills*`）、settings profile/升级尾巴（`/api/settings/profile`、`/api/settings/upgrade/*`）共 24 个零消费端点整体退役；这些端点从未进入本契约表，故契约端点基线维持 78。
> v2.3 知识库收敛：无接口变更（契约端点基线维持 78）。删除 `seed/dsh`（随包技能迁 `seed/skills`）、`packaging/build_dsh_runtime.py`、`contract/criteria-map.md`；`/api/hub/skills`、`/api/hub/mcp-servers` 数据源改为 `Config.SKILLS_DIR` + `seed/skills` + `seed/mcp/*/service.json`（非契约表内端点）。
> v2.4 知识库运营：补齐素材与共享页契约（+7 条，基线 85）；新增 Skill 链接导入 `POST /api/hub/skills/import`，素材页承接网页/公众号/文档导入。

---

## 0. 通用约定

### 0.1 响应信封

```json
{ "code": 200, "message": "操作成功", "data": {} }
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `code` | int | 业务码：`200` 成功；非 200 即失败 |
| `message` | string | 人类可读信息，失败时常含 `[领域码]` 前缀 |
| `data` | any | 业务数据；失败时为 `null` |

**关键约定：HTTP 状态码恒为 200（`jsonify` 不设 status）。前端一律以 `code` 判成败，不得以 HTTP status 判成败。**

### 0.2 错误码

- 业务码：`code` 取 `400`（参数/领域错误）、`404`（对象不存在）、`500`（内部错误）。
- 领域码：位于 `message` 的 `[XXX]` 前缀，如 `[LLM_CONFIG_INVALID] 参数无效`。

### 0.3 鉴权 / 跨域

- 单机本地服务，无鉴权头；同源访问（前端挂在 `/app`，接口在同域名下）。
- 其余均为 JSON。

### 0.4 页面 → 数据接口映射总览

| 域 | 页面 | 页面路由 | 数据接口前缀 |
|---|---|---|---|
| PLW | 壳（SPA） | `/shell` → 302 `/app` | —（兼容跳转，见 v2.1 裁撤说明） |
| PLW | 文章 | `/article` | `/api/articles/*`、`/api/article/*` |
| PLW | 知识库 | `/wiki` | `/api/wiki/*` |
| PLW | 记忆 | `/memory` | `/api/memory/*` |
| PLW | 图片 | `/picture` | `/api/picture/*` |
| PLW | 共享中心 | `/shared` | `/api/shared/*` |
| PLW | 设置 | `/settings` | `/api/settings/*`、`/api/llm/*`、`/api/embedding/*` |

---

## 1. PLW 页面

### 1.1 文章 `/article`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /article` | 页面渲染（`active_view=article`） | — |
| `GET /api/articles` | → `data[]`：`id`、`title`、`content`、`folder_id`、`created_at`、`updated_at` | — |
| `GET /api/articles/<id>` | → 单篇 | 404 |
| `POST /api/articles` | `{title}` → 新建 | 400 |
| `PUT /api/articles/<id>` | `{title,...}` → 更新 | 404 |
| `DELETE /api/articles/<id>` | → 删除 | 404 |
| `GET /api/article/tree` | → `data.tree`（目录树） | — |
| `GET /api/article/content` | `?path=` → `data.content` | 400/404 |
| `POST /api/article/content` | `{path, content}` → 写入 | 400/404 |
| `POST /api/article/preview` | `{content}` → `data.html` | 400 |
| `POST /api/article/folder` | `{path}` → 建目录 | 400 |
| `POST /api/article/document` | `{path}` → 建文档 | 400 |
| `POST /api/article/rename` | `{path, new_name}` | 400/404 |
| `POST /api/article/move` | `{path, dest}` | 400/404 |
| `POST /api/article/sort-order` | `{items[]}` → 排序 | 400 |
| `DELETE /api/article/document` | `{path}` → 删文档 | 404 |
| `POST /api/article/init-paths` | → 初始化资源路径 | — |
| `POST /api/article/upload-attachment` | multipart → 附件 | 400 |
| `GET /api/article/attachments` | `?path=` → `data[]` | 404 |
| `GET /api/article/attachment` | `?path=` → 文件 | 404 |
| `DELETE /api/article/attachment` | `{path}` | 404 |
| `GET /api/article/image/` | `?image_path=&img=` → 图片 | 400/404 |
| `GET/POST /api/article/folder-meta` | 目录元信息 | 404 |
| `GET /api/article/emoji/<name>` | → emoji 图 | 404 |

> **实测发现（R1 竖切，前端据此实现）**：
> 1. `GET /api/articles` 走 `Article` DB 表（`POST /api/articles` 建库记录），返回字段实为 `id/title/content/folder_id/created_at/updated_at`，**无 `status`**；与文件型文章（`/api/article/tree` + `/api/article/content`）是**两套并存**。文章页 UI 只消费文件型（左树 + 右内容）。
> 2. `GET /api/article/tree` 响应里 `data` **直接就是树数组**（非 `data.tree`）；树节点字段 `{name, path, type: folder|file, children?, icon?}`。
> 3. `GET /api/article/content?path=` 的 `data.content` 是**服务端已渲染的 HTML**（`markdown_service.render_markdown`），markdown 原文在 `data.raw`；前端用 `data.raw` 走 react-markdown 渲染（满足 A3 `.prose h1/p/code`）。
> 4. **实测发现（v1.8.0 D0 契约测试）**：`GET /api/article/image/` 是**固定路径 + 查询参数**（`?image_path=&img=`），**无 `<name>` 路径参数**；本表已据此勘误。

### 1.2 知识库 `/wiki`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /wiki` | 页面渲染（`active_view=wiki`） | — |
| `GET /api/wiki/stats` | → `data`：`db_pages`（概念）、`pending_candidates`（候选）、`local_concepts`（本地概念）、`common_concepts`（公共库） | — |
| `GET /api/wiki/sources` | → `data[]`：数据源 | — |
| `POST /api/wiki/compile` | → 触发编译 | 400 |
| `GET /api/wiki/status` | → `data.running`、`data.progress`、`data.completed`、`data.total` | — |
| `GET /api/wiki/embeddings/status` | → `data.indexed_count`、`data.index_exists`、`data.configured`、`data.engine` | — |
| `POST /api/wiki/embeddings/build` | → 构建向量 | 400 |
| `GET /api/wiki/pages` | → `data[]`：`slug`、`title`、`summary` | — |
| `GET /api/wiki/pages/<slug>` | → 详情（含 `source`：`local`/`common`） | 404 |
| `PUT /api/wiki/pages/<slug>` | `{title?,summary?,body?}` → 保存并重建索引（公共库只读） | 400 / 403 / 404 |
| `DELETE /api/wiki/pages/<slug>` | → 删除 DB 记录与磁盘概念页（公共库只读） | 403 / 404 |
| `GET /api/wiki/index` | → `data.content` | — |
| `POST /api/wiki/query` | `{question, save?}` → `data.answer`、`data.sources[]` | 400 |
| `GET /api/wiki/queries` | → `data[]`：查询历史 | — |
| `GET /api/wiki/queries/<slug>` | → `data.slug`、`data.content`（记录原文） | 404 |
| `GET /api/wiki/graph` | → `data`：图谱节点/边 | — |
| `GET /api/wiki/candidates` | → `data[]`：候选页 | — |
| `POST /api/wiki/candidates/<id>/approve` | → 采纳 | 404 |
| `DELETE /api/wiki/candidates/<id>/reject` | → 拒绝 | 404 |
| `GET /api/wiki/sync/status` | → `data.status` | — |
| `POST /api/wiki/sync` | → 触发同步 | 400 |
| `POST /api/wiki/submit` | → 提交 | 400 |
| `POST /api/wiki/import-sap` | multipart → SAP 导入 | 400 |

> **实测发现（R2a，2026-11-10，`src/modules/wiki/routes.py` 实核）**：
> - `GET /api/wiki/stats` 的 `data` 只有 4 个字段：`db_pages`（`review_status in ['approved','chat']` 计数）、`pending_candidates`（`pending` 计数）、`local_concepts`（文件系统 `concepts/*.md` 数）、`common_concepts`（personal 模式公共库数）。
> - `GET /api/wiki/pages` 的 `data[]` 每项是 `WikiPage.to_dict()` **外加 `source: 'local'`**；字段含 `id/title/slug/kind/summary/body/sources[]/confidence/links[]/provenance_refs[]/review_status/author/created_at/updated_at`，`body` 是 markdown 原文（前端用 react-markdown 渲染）。
> - `GET /api/wiki/pages/<slug>` 返回单个概念详情，带 `source`（本地 DB/文件为 `'local'`，公共库回退为 `'common'`），`sources`/`links` 已反序列化为数组；本地不存在且公共库也不存在时 404。
> - `PUT /api/wiki/pages/<slug>` 至少提供 `title`/`summary`/`body` 之一，同步写 DB 与 `concepts/<slug>.md`、重建 `index.md` 并使 BM25 失效，后台刷新向量；本地不存在但公共库存在返回 403（公共库只读），否则 404。
> - `DELETE /api/wiki/pages/<slug>` 同时删除 DB 记录与 `concepts/<slug>.md` 并重建索引；仅公共库存在时返回 403，否则 404。
> - `POST /api/wiki/query` 请求体为 `{question, save}`，返回 `{answer, sources[]}`（sources 为命中标题列表）；`save=true` 时写 `queries/<slug>.md`，可由 `GET /api/wiki/queries/<slug>` 读回 `{slug, content}`。
> - `GET /api/wiki/candidates` 返回 pending 页的 `to_dict()` 数组；其 `id` 是 `wiki_page` 表整数主键，**用于 approve/reject 的 URL**。
> - `GET /api/wiki/graph` 的 `data.nodes[]` 字段是 `{id, label, kind, size, source}`——**`id` 是 slug（不是整数主键）、`label` 是标题**；`edges[]` 是 `{source, target}`（两端均为 slug）。
> - `POST /api/wiki/candidates/<id>/approve` 置 `review_status='approved'` 并写 `wiki/index.md`（要求 `wiki/` 目录已存在，工厂造数时已 `makedirs`）；`DELETE .../reject` 删行并尝试删概念页文件（不存在则跳过，不报错）。

### 1.3 记忆 `/memory`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /memory` | 页面渲染（`active_view=memory`） | — |
| `GET /api/memory/list` | → `data.items[]`：`slug`、`kind`、`status`、`summary`、`body_length`、`created_at` | — |
| `POST /api/memory/remember` | `{content}` → 记忆 | 400 |
| `POST /api/memory/forget` | `{id}` → 遗忘 | 404 |
| `POST /api/memory/promote` | `{id}` → 提升重要性 | 404 |

> **实测发现（R2b，`src/modules/memory/routes.py` + `storage.py` 实核）**：
> - `GET /api/memory/list?kind=&status=&limit=&offset=` 返回 `data.items[]`（**非 `data[]`**），另有 `data.total/kind/status`；每项字段 `slug/kind/status/summary/body/body_length/created_at`（`body` 随 `include_body=True` 附带）。
> - `POST /api/memory/remember` body 是 **`{body, kind?}`**（非 `{content}`）；`body` 必填，缺省 `kind='other'`、`status='auto'`，无 slug 自动 `manual_<ts>`。
> - `forget`/`promote` 用 `{slug}`（非 `{id}`）；`promote` 会转正为文章源并异步编译 Wiki（R2b 不做）。

### 1.4 图片 `/picture`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /picture` | 页面渲染（`active_view=picture`） | — |
| `GET /api/picture/tree` | → `data.tree` | — |
| `GET /api/picture/images` | `?folder=` → `data[]`：`path`、`name` | — |
| `GET /api/picture/image` | `?path=` → 图片文件 | 404 |
| `POST /api/picture/folder` | `{name, parent}` → 建目录 | 400 |
| `POST /api/picture/folder-icon` | `{path, emoji}` → 目录图标 | 400 |
| `DELETE /api/picture/folder` | `{path}` → 删目录 | 404 |
| `POST /api/picture/upload` | multipart → 上传 | 400 |
| `POST /api/picture/delete-images` | `{paths[]}` → 批量删 | 404 |

> **实测发现（R2b，`src/modules/picture/routes.py` 实核）**：
> - 图片根即 `Config.IMAGE_PATH = RESOURCE_BASE_PATH/img`，模块内**无独立根常量**（`_resolve_image_path`/`_build_image_tree`/`_target_path_safe` 全用 `Config.IMAGE_PATH`）。
> - `GET /api/picture/tree?image_path=` 返回 `data[]`（**非 `data.tree`**）；节点 `{name, path(绝对), type: folder|file, children?, icon?}`，缺省 `image_path` 取 `IMAGE_PATH`。
> - `GET /api/picture/images?image_path=`（**非 `?folder=`**）返回 `data[]`：`{name, path(相对 IMAGE_PATH), full_path, size, modified, folder}`。
> - `GET /api/picture/image?img=`（**非 `?path=`**）取图；`POST /api/picture/folder` body `{parent_path, name, icon?}`（**非 `{name, parent}`**）。

### 1.5 共享中心 `/shared`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /shared` | 页面渲染（`active_view=shared`） | — |
| `GET /api/shared/items` | → `data[]`：共享项 | — |
| `GET /api/shared/items/<path>` | → 详情 | 404 |
| `POST /api/shared/install` | `{path}` → 安装 | 400/404 |
| `POST /api/shared/publish` | `{path}` → 发布 | 400 |
| `GET /api/shared/mine` | → `data[]`：我发布的 | — |

### 1.6 设置 `/settings`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /settings` | 页面渲染（`active_view=settings`） | — |
| `GET /api/settings/version` | → `data.current`、`data.python_version`、`data.mode`、`data.dependencies{}`、`data.disk{}`、`data.data_writable`、`data.project_root`、`data.mcp_services[]` | — |
| `GET /api/settings/path` | → `data.resource_path`、`data.data_dir`、`data.instance_path`、`data.mcp_dir`、`data.skills_dir` | — |
| `GET /api/llm/providers` | → `data.providers[]`、`data.models{}` | — |
| `GET /api/llm/configs` | → `data[]`：`id/provider/name/api_key(脱敏)/base_url/model/is_active/created_at/updated_at` | — |
| `POST /api/llm/configs` | `{provider,name,api_key,base_url,model,is_active}` → 新建（`provider` 必填） | 400 |
| `PUT /api/llm/configs/<id>` | 部分字段更新（`api_key` 空串不覆盖） | 404 |
| `DELETE /api/llm/configs/<id>` | → 删除 | 404 |
| `POST /api/llm/configs/<id>/test` | → `data.success`、`data.message`（失败走 `error_response`，`code!=200`） | 404 |
| `GET /api/embedding/config` | → `data`（`id/api_key(脱敏)/base_url/model/is_active`）或 `null` | — |
| `POST /api/embedding/config` | `{api_key,base_url,model,is_active}` → 单例 upsert（`api_key` 空串不覆盖） | 400 |
| `POST /api/embedding/test` | → `data.success`、`data.message`（失败 `code!=200`） | 400 |

> **实测发现（R5a，`src/modules/settings/routes.py` + `src/common/{llm,llm_config,embedding_config}.py` 实核；v2.1 删 DSH 区块）**：
> 1. `GET /api/settings/version` 的关键字段是 **`data.current`**（非 `data.version`）；`GET /api/settings/path` 是 **`data.resource_path` + `data.data_dir/instance_path/mcp_dir/skills_dir`**（非单一 `data.path`）。
> 2. LLM/向量配置是**两套**：LLM 为多行表 `llm_provider_config`（`provider ∈ {openai,claude,gemini,ollama}`，`to_dict` 对 `api_key` 脱敏为 `前2+****+后4`）；向量为单例 `embedding_config`。
> 3. `POST .../configs` 的 `provider` 必填（缺省返回 `400 [LLM_CONFIG_INVALID]`）；`POST .../configs/<id>/test` 与 `POST /api/embedding/test` 在连通失败时走 `error_response`（`code` 非 200，前端以 `code` 判成败并展示 `message`）。
> 4. **危险动作入口口径（v1.8.2 调整；v2.1 DSH 三按钮随集成一并裁撤；v2.2 升级/profile 端点整体裁撤）**：`/api/settings/profile` 与 `/api/settings/upgrade/*` 已从后端移除，保留 `/api/settings/version`、路径与 LLM/Embedding 配置。旧口径「四类全禁」已废弃。

### 1.7 素材与共享 `/artifact`、`/skill`、`/mcp`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /api/artifact/list` | query `kind?`、`limit` → `data.items[]`（含 `article_path`）、`data.total` | — |
| `POST /api/artifact/import/web` | `{url}` 或 `{url, html}` → `data` 素材与派生状态；网页抓取遇 521 Cookie 挑战会自动重试 | 400/413 |
| `POST /api/artifact/import/wechat` | `{url}` 或 `{url, html}` → 同网页导入（公众号导入入口在素材页） | 400/413 |
| `POST /api/artifact/import/document` | multipart `file`（必填）+ `title?` → `data`（`kind='doc'`） | 400/413 |
| `GET /api/hub/skills` | → `data.items[]`（含 `version`、`updated_at`，缺省版本回退 `1.0.0`，更新日期取 SKILL.md mtime；可选元数据 `when_to_use`、`enabled`、`author`、`maintainer`、`license`、`category`、`tags[]`、`allowed_tools[]`，缺省 `enabled=true`）、`data.installed`、`data.available`、`data.roots[]` | — |
| `POST /api/hub/skills/import` | `{url}` → `data.name/entry/kind/path/files/source_url/download_url/imported`；支持 SkillHub 详情页（含命名空间）、zip/tar.gz/tgz、SKILL.md 直链 | 400（非法链接/包不合规）、409（重名） |
| `GET /api/hub/mcp-servers` | → `data.items[]`（含 `tool_names[]`、`installed` 等，MCP 卡片展示前 3 个工具与完整清单） | — |
