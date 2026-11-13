# contract/api.md — PLW/DSH 前后端接口契约（v1.7.0 R0）

> 依据 v1.7.0 §3 R0.3：覆盖 **PLW 9 页 + svc 7 页**，逐页列出接口、关键字段、错误码。
> 本文件是 R1 起前端接入的**唯一契约来源**：前端只按本契约消费 JSON，不解析 HTML 模板。

---

## 0. 通用约定

### 0.1 响应信封（PLW 与 svc 一致）

```json
{ "code": 200, "message": "操作成功", "data": {} }
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `code` | int | 业务码：`200` 成功；非 200 即失败 |
| `message` | string | 人类可读信息，失败时常含 `[领域码]` 前缀 |
| `data` | any | 业务数据；失败时 PLW 为 `null`，svc 可带机器可读详情 |

**关键约定：HTTP 状态码恒为 200（`jsonify` 不设 status）。前端一律以 `code` 判成败，不得以 HTTP status 判成败。**

### 0.2 错误码

- 业务码：`code` 取 `400`（参数/领域错误）、`404`（对象不存在）、`500`（内部错误）。
- 领域码：位于 `message` 的 `[XXX]` 前缀（svc 侧），如 `[DEMAND_NOT_FOUND] 需求不存在`。
- svc 部分接口（如 `tickets/<id>/propose`）的 `data` 会携带 `data.code` 机器可读领域码。

### 0.3 鉴权 / 跨域

- 单机本地服务，无鉴权头；同源访问（前端挂在 `/app`，接口在同域名下）。
- 事件流：`GET /api/traveler/chats/<chat_id>/events` 为 **JSON 数组轮询**（`?after_seq=&limit=`，非 SSE）；其余均为 JSON。

### 0.4 页面 → 数据接口映射总览

| 域 | 页面 | 页面路由 | 数据接口前缀 |
|---|---|---|---|
| PLW | 壳 | `/shell` | `/api/agent/*` |
| PLW | 文章 | `/article` | `/api/articles/*`、`/api/article/*` |
| PLW | 知识库 | `/wiki` | `/api/wiki/*` |
| PLW | 记忆 | `/memory` | `/api/memory/*` |
| PLW | 图片 | `/picture` | `/api/picture/*` |
| PLW | 待办 | `/todo` | `/api/todos/*`、`/api/plans/*` |
| PLW | 自动化 | `/automation` | `/api/automation/*`、`/api/scheduler/*` |
| PLW | 共享中心 | `/shared` | `/api/shared/*` |
| PLW | 设置 | `/settings` | `/api/settings/*`、`/api/llm/*`、`/api/embedding/*` |
| svc | 需求池 | `/traveler?tab=pool` | `/api/traveler/demands*` |
| svc | 工单看板 | `/traveler?tab=run` | `/api/traveler/tickets*`、`/api/traveler/cards*` |
| svc | 工单详情 | `/traveler/ticket/<id>` | `/api/traveler/tickets/<id>*` |
| svc | 工艺路线 | `/traveler?tab=routes` | `/api/traveler/routes` |
| svc | 角色 | `/traveler?tab=roles` | `/api/traveler/roles*` |
| svc | 会话总览 | `/traveler?tab=chats` | `/api/traveler/chats*` |
| svc | 会话详情 | `/traveler/chat/<id>` | `/api/traveler/chat/<id>*` |

---

## 1. PLW 九页

### 1.1 壳 `/shell`（agent 模块）

DSH 桌面壳；R3 起由 SPA `/app` 承载，接口先脱壳为 JSON。

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /shell` | 页面渲染（`active_view` 无，壳不设） | — |
| `GET /agent` | 页面渲染 | — |
| `GET /api/agent/status` | → `data.status`、`data.installed`、`data.version`、`data.running`、`data.url` | — |
| `POST /api/agent/start` | → 启动结果 | 500 |

### 1.2 文章 `/article`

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

### 1.3 知识库 `/wiki`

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
| `GET /api/wiki/pages/<slug>` | → 详情 | 404 |
| `DELETE /api/wiki/pages/<slug>` | → 删除 | 404 |
| `GET /api/wiki/index` | → `data.index` | — |
| `POST /api/wiki/query` | `{query}` → `data.answer`、`data.refs[]` | 400 |
| `GET /api/wiki/queries` | → `data[]`：查询历史 | — |
| `POST /api/wiki/analyze` | `{query}` → 分析 | 400 |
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
> - `GET /api/wiki/pages/<slug>` 返回**单个** `to_dict()`（**无 `source` 字段**），`sources`/`links` 已反序列化为数组。
> - `GET /api/wiki/candidates` 返回 pending 页的 `to_dict()` 数组；其 `id` 是 `wiki_page` 表整数主键，**用于 approve/reject 的 URL**。
> - `GET /api/wiki/graph` 的 `data.nodes[]` 字段是 `{id, label, kind, size, source}`——**`id` 是 slug（不是整数主键）、`label` 是标题**；`edges[]` 是 `{source, target}`（两端均为 slug）。
> - `POST /api/wiki/candidates/<id>/approve` 置 `review_status='approved'` 并写 `wiki/index.md`（要求 `wiki/` 目录已存在，工厂造数时已 `makedirs`）；`DELETE .../reject` 删行并尝试删概念页文件（不存在则跳过，不报错）。

### 1.4 记忆 `/memory`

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

### 1.5 图片 `/picture`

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

### 1.6 待办 `/todo`（含 `/plan`）

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /todo` | 页面渲染（`active_view=todo`） | — |
| `GET /plan` | 302 → `/todo` | — |
| `GET /api/todos` | → `data[]`：`id`、`title`、`done` | — |
| `POST /api/todos` | `{title}` → 新建 | 400 |
| `PUT /api/todos/<id>` | `{title?, done?}` → 更新 | 404 |
| `DELETE /api/todos/<id>` | → 删除 | 404 |
| `POST /api/todos/clear-done` | → 清除已完成 | — |
| `GET /api/plans` | → `data[]`：计划 | — |
| `POST /api/plans` | `{title}` → 新建 | 400 |
| `PUT /api/plans/<id>` | 更新 | 404 |
| `DELETE /api/plans/<id>` | 删除 | 404 |

> **实测发现（R2b，`src/modules/todo/routes.py` + `models.py` 实核）**：
> - `GET /api/todos` → `data[]`，每项 `to_dict()`：`id/title/done/priority/related_slug/source/status/created_at/updated_at`（**非仅 `id/title/done`**）；`status` ∈ inbox/todo/doing/done/cancelled。
> - `POST /api/todos` body `{title, priority?, related_slug?, source?, status?}`，`title` 必填；`PUT /api/todos/<id>` 的 `{done}` 会同步 `status`（done→'done'；取消且原为 done→'todo'）。
> - `POST /api/todos/clear-done` 清除 `status in ['done','cancelled']`。

### 1.7 自动化 `/automation`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /automation` | 页面渲染（`active_view=automation`） | — |
| `GET /api/automation/tasks` | → `data[]`：`id`、`name`、`is_active` | — |
| `POST /api/automation/tasks` | `{name, schedule, ...}` → 新建 | 400 |
| `PUT /api/automation/tasks/<id>` | 更新 | 404 |
| `DELETE /api/automation/tasks/<id>` | 删除 | 404 |
| `POST /api/automation/tasks/<id>/run` | → 手动运行 | 404 |
| `GET /api/automation/tasks/<id>/runs` | → `data[]`：运行历史 | 404 |
| `GET /api/automation/tasks/<id>/runs/<run_id>` | → 运行详情 | 404 |
| `DELETE /api/automation/tasks/<id>/runs` | → 清历史 | 404 |
| `POST /api/automation/tasks/<id>/toggle` | → 启停 | 404 |
| `GET /api/scheduler/status` | → `data.status` | — |
| `POST /api/scheduler/trigger/<job_id>` | → 触发 | 404 |

> **实测发现（R2b，`src/modules/automation/routes.py` + `models.py` 实核）**：
> - `GET /api/automation/tasks` → `data[]`，`to_dict()` 含 `id/name/prompt/mcp_servers/cron_expression/schedule_config/start_date/end_date/is_active/last_run/last_result/created_at/updated_at`；启停字段是 **`is_active`**（**非 `enabled`**）。
> - `POST /api/automation/tasks` body `{name, prompt, mcp_servers?, cron_expression?, schedule_config?, start_date?, end_date?, is_active?}`，`name` 与 `prompt` 必填（缺一 400）；`POST .../<id>/toggle` 翻转 `is_active`。
> - `POST .../<id>/run` 会真跑任务（R2b 前端禁用手动运行，e2e 不得触发）。

### 1.8 共享中心 `/shared`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /shared` | 页面渲染（`active_view=shared`） | — |
| `GET /api/shared/items` | → `data[]`：共享项 | — |
| `GET /api/shared/items/<path>` | → 详情 | 404 |
| `POST /api/shared/install` | `{path}` → 安装 | 400/404 |
| `POST /api/shared/publish` | `{path}` → 发布 | 400 |
| `GET /api/shared/mine` | → `data[]`：我发布的 | — |

### 1.9 设置 `/settings`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /settings` | 页面渲染（`active_view=settings`） | — |
| `GET /api/settings/version` | → `data.current`、`data.python_version`、`data.mode`、`data.dependencies{}`、`data.disk{}`、`data.data_writable`、`data.project_root`、`data.mcp_services[]` | — |
| `GET /api/settings/path` | → `data.resource_path`、`data.data_dir`、`data.instance_path`、`data.mcp_dir`、`data.skills_dir` | — |
| `GET /api/settings/dsh` | → `data.config{}`、`data.status{}`（`status.status/version/running`） | — |
| `GET /api/llm/providers` | → `data.providers[]`、`data.models{}` | — |
| `GET /api/llm/configs` | → `data[]`：`id/provider/name/api_key(脱敏)/base_url/model/is_active/created_at/updated_at` | — |
| `POST /api/llm/configs` | `{provider,name,api_key,base_url,model,is_active}` → 新建（`provider` 必填） | 400 |
| `PUT /api/llm/configs/<id>` | 部分字段更新（`api_key` 空串不覆盖） | 404 |
| `DELETE /api/llm/configs/<id>` | → 删除 | 404 |
| `POST /api/llm/configs/<id>/test` | → `data.success`、`data.message`（失败走 `error_response`，`code!=200`） | 404 |
| `GET /api/embedding/config` | → `data`（`id/api_key(脱敏)/base_url/model/is_active`）或 `null` | — |
| `POST /api/embedding/config` | `{api_key,base_url,model,is_active}` → 单例 upsert（`api_key` 空串不覆盖） | 400 |
| `POST /api/embedding/test` | → `data.success`、`data.message`（失败 `code!=200`） | 400 |

> **实测发现（R5a，`src/modules/settings/routes.py` + `src/common/{llm,llm_config,embedding_config,dsh_bridge}.py` 实核）**：
> 1. `GET /api/settings/version` 的关键字段是 **`data.current`**（非 `data.version`）；`GET /api/settings/path` 是 **`data.resource_path` + `data.data_dir/instance_path/mcp_dir/skills_dir`**（非单一 `data.path`）。
> 2. LLM/向量配置是**两套**：LLM 为多行表 `llm_provider_config`（`provider ∈ {openai,claude,gemini,ollama}`，`to_dict` 对 `api_key` 脱敏为 `前2+****+后4`）；向量为单例 `embedding_config`。
> 3. `POST .../configs` 的 `provider` 必填（缺省返回 `400 [LLM_CONFIG_INVALID]`）；`POST .../configs/<id>/test` 与 `POST /api/embedding/test` 在连通失败时走 `error_response`（`code` 非 200，前端以 `code` 判成败并展示 `message`）。
> 4. **四类危险动作 R5a 前端不做入口**（后端保留，仅供 R5b 决策是否下线）：`upgrade/apply`、`upgrade/launch-installer`、`dsh/start`+`dsh/stop`、`dsh/install-plugin`。前端 `settings.tsx` 源码不得出现这四类字符串（§18.5 A6）。

---

## 2. svc 七页

> svc 页面通过 PLW 代理 `/traveler*` 访问（`src/modules/traveler/__init__.py` 转发到 traveler-svc）；以下接口为 traveler-svc 直接暴露的 `/api/traveler/*`。

### 2.1 需求池 `pool`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /api/traveler/demands` | → `data[]`：`id`、`title`、`project`、`status` | — |
| `POST /api/traveler/demands` | `{title, body?, project?}` → 新建 | `[DEMAND_TITLE_REQUIRED]` |
| `PATCH /api/traveler/demands/<id>` | `{title?/project?/...}` → 更新 | `[DEMAND_NOT_FOUND]` |
| `POST /api/traveler/tickets/preview` | → 工单预览 | `[DEMAND_NOT_FOUND]` |

> **实测发现（R2b，`traveler-svc/web/routes.py` + `domain/store.py` 实核）**：
> - `POST /api/traveler/demands` body `{title, project?, source?, body?}`（`title` 必填）；响应 `id` 为 `RQNNN`（`store.next_demand_id()`）、`status='pool'`、`created_at` 格式 `YYYY-MM-DDTHH:MM:SS`。
> - `GET /api/traveler/demands` → `data[]`，每项 `{id/project/title/status/created_at/source/body/tickets}`（`tickets` 为派生关联工单 id 列表）。

### 2.2 工单看板 `run`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /api/traveler/tickets` | → `data.items[]`：`id`、`demand`、`route`、`status` | — |
| `POST /api/traveler/tickets` | `{demand_id, route, workspace, route_mode?}` → 新建 | `[DEMAND_NOT_FOUND]`、`[BAD_ROUTE_MODE]` |
| `GET /api/traveler/cards` | → `data[]`：看板卡片 | — |
| `POST /api/traveler/cards` | → 建卡片 | 400 |
| `GET /api/traveler/card/<card_id>` | → 卡片详情 | `[TICKET_NOT_FOUND]` |
| `POST /api/traveler/card/<card_id>/run` | → 运行卡片 | 404 |
| `GET /api/traveler/run/<run_id>` | → 运行详情 | 404 |
| `POST /api/traveler/card/<card_id>/schedule` | → 排期 | 404 |

### 2.3 工单详情 `traveler`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /api/traveler/tickets/<id>` | → `data`：工单 + `steps[]` + `chat_id` | `[TICKET_NOT_FOUND]` |
| `GET /api/traveler/tickets/<id>/summary` | → `data.summary` | `[TICKET_NOT_FOUND]` |
| `POST /api/traveler/tickets/<id>/propose` | → 提议（`data.code` 机器可读） | `[TICKET_NOT_FOUND]`、`[BAD_STATUS]` |
| `POST /api/traveler/tickets/<id>/start` | → 启动 | `[TICKET_NOT_FOUND]`、`[BAD_STATUS]` |
| `POST /api/traveler/tickets/<id>/resume` | → 恢复 | `[TICKET_NOT_FOUND]` |
| `POST /api/traveler/tickets/<id>/cancel` | → 取消 | `[TICKET_NOT_FOUND]` |
| `POST /api/traveler/tickets/<id>/step/<step>/run` | → 运行步骤 | `[TICKET_NOT_FOUND]`、`[STEP_NOT_FOUND]` |
| `POST /api/traveler/tickets/<id>/step/<step>/skip` | → 跳过步骤 | `[TICKET_NOT_FOUND]` |
| `POST /api/traveler/tickets/<id>/step/<step>/decide` | → 决策步骤 | `[TICKET_NOT_FOUND]` |
| `POST /api/traveler/tickets/<id>/message` | `{message}` → 追加消息 | `[TICKET_NOT_FOUND]` |

### 2.4 工艺路线 `routes`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /api/traveler/routes` | → `data[]`：`key`、`title`、`version`、`workspace_required`、`steps[]`（每步 `id/type/role/actor/on`）、`valid`、`error_code`、`error_detail` | — |

> **实测发现（R5c-2，`traveler-svc/domain/store.py` 实核）**：
> - 路线存 `TRAVELER_PATH/routes/*.yaml`；`list_routes()` 每次读盘（非缓存），`valid=false` 时给 `error_code/error_detail`（如 `ROUTE_NO_INDEPENDENT_CHECK`、`ROUTE_BAD_TARGET`）。
> - `steps[]` 为原始步骤对象（`id` + `role`/`actor` + `on` 等），R5c-2 只读渲染。

### 2.5 角色 `roles`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /api/traveler/roles` | → `data[]`：`id`、`name`、`desc` | — |
| `PUT /api/traveler/roles/<role_id>` | `{desc?/...}` → 更新 | `[ROLE_NOT_FOUND]` |

> **实测发现（R2b，`traveler-svc/domain/store.py` 实核）**：
> - `GET /api/traveler/roles` → `data[]`，每项 `{id/name/prompt/can_read/can_write/forbidden/skills_allowed}`（**无 `desc`**，由 `_normalize_role` 归一）。
> - 角色存 `TRAVELER_PATH/roles/*.yaml`；svc 启动 `seed_if_empty()` 自动播种，R2b 只读不写。

### 2.6 会话总览 `chats`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /api/traveler/chats?status=&step=&role=` | → `data.total`、`data.rows[]`：`id`、`ticket_id`(可空=手工)、`project`、`step`(空=主对话)、`round`、`role_id`、`role_name`、`status`、`verdict`、`conclusion`、`tokens_total`、`duration_ms`、`started_at`、`finished_at`、`attention` | — |
| `POST /api/traveler/chats` | `{prompt, project?}` → 建手工会话（真跑 DSH） | `[PROMPT_REQUIRED]`、`[PROJECT_NOT_FOUND]` |

> **实测发现（R5c-2，`traveler-svc/web/routes.py` 实核）**：
> - `status` 筛选 ∈ `{all,attention,running,failed,done}`；`step` 精确匹配 `row.step`；`role` 精确匹配 `row.role_id`。`limit` 默认 50、`offset` 默认 0。
> - `verdict` ∈ `{pass,fail,rework,need_human}`（可空）；`attention` = `verdict == need_human`；`conclusion` 为末次 `final` 事件首句（≤80 字）；`duration_ms` 由 `started_at/finished_at` 差算出。

### 2.7 会话详情 `chat`

| 接口 | 关键字段（请求 → 响应） | 错误码 |
|---|---|---|
| `GET /api/traveler/chat/<id>` | → `data`：会话 dict（见下） | `[CHAT_NOT_FOUND]` |
| `GET /api/traveler/chats/<id>/events?after_seq=&limit=` | → `data[]`：事件数组（JSON 轮询，非 SSE） | — |
| `GET /api/traveler/tickets/<id>/summary` | → `data.ticket/steps/chats/summary` | `[TICKET_NOT_FOUND]` |

> **实测发现（R4a，`traveler-svc/web/routes.py` + `domain/models.py` 实核）**：
> - `GET /api/traveler/chat/<id>` → `data` 为 `TravelerChat.to_dict()`：`id/ticket_id/project/parent_id/step/role_id/dsh_session_id/status/verdict/verdict_raw/code/started_at/finished_at/tokens_in/tokens_out`。**无 `events[]`、无 `round`**（round 由 summary 聚合）。
> - `GET /api/traveler/chats/<id>/events` → `data[]`（JSON 数组，非 SSE），`type ∈ {text/tool_call/tool_result/final}`，`payload` 按 type 不同：`text={role,text}`、`final={text,evidence}`、`tool_call={name,args}`、`tool_result={output,ok}`。
> - `GET /api/traveler/tickets/<id>/summary` → `data.chats[]` 每项含 `id/step/round/status/verdict/role/started_at/finished_at/duration_ms/tokens_in/tokens_out/tokens_total/tools_count/conclusion/evidence`；`round` 按 step 内 `id` 升序 1 起聚合。
> - 续话为 `POST /api/traveler/tickets/<id>/message`，body `{text}`（非 `{message}`），追加到 running 会话，见 §2.3。

### 附：ops 运行态

| 接口 | 关键字段 | 错误码 |
|---|---|---|
| `GET /api/ops/status` | → `data.status` | — |
| `GET /api/ops/attention` | → `data[]`：关注项 | — |
| `GET /api/traveler/svc_hint` | → svc 连接提示 | — |
