# ARCHITECTURE — 架构与设计总纲

> 本文描述 **PersonLLMWiki（PLW）当前现状**：一个本地运行的个人知识库系统。
> 目标：把个人文章 / 图片 / 素材沉淀为可检索、可溯源的知识库，并通过 MCP 对外提供知识与记忆能力。

---

## 1. 系统总览

- **形态**：单机 Web 应用（Flask 后端 + React SPA），可选 PyWebView 桌面窗口。
- **入口**：`apps/plw/app.py`（Flask 应用，11 个蓝图 / 111 条路由），启动序列外置在 `common/bootstrap.py::run_startup`。
- **前端**：`apps/web`（React 19 + TypeScript + Vite + Tailwind CSS 4 + Radix UI），basename `/app`，构建产物 `apps/plw/static/dist/` 由 Flask 托管。
- **数据**：文件系统为主（Markdown、图片、向量索引），SQLite 为辅（`{RESOURCE_BASE_PATH}/instance/sseditor.db`，默认 `~/.personllmwiki/resource/instance/sseditor.db`）。
- **AI**：LLM（多 provider）与 Embedding（远程 API + 本地 ONNX）双轨；知识库编译与问答必须可用 LLM 与向量。

### 1.1 后端蓝图（11 个）

| 蓝图 | 域 | 职责 |
|---|---|---|
| `article` | knowledge | 文章 CRUD、Markdown 文件树、附件、预览 |
| `wiki` | knowledge | 知识库编译、概念页、候选审批、图谱、检索问答、同步与提交、SAP 导入 |
| `artifact` | knowledge | 素材库（原「产物」）：文档/网页/公众号摄取与派生 |
| `plugin` | knowledge/artifact | 接入插件（adapter as plugin）管理 |
| `memory` | knowledge | 记忆列表、remember / forget / promote |
| `picture` | ops | 图片库树、上传、删除、目录图标 |
| `settings` | shell | 版本诊断、路径、LLM / Embedding 配置 |
| `shared` | shell | 共享中心：浏览 / 安装 / 发布 / 我的发布（`/shared` 兼容页 + `/api/shared/*`） |
| `hub` | shell | 能力清单与技能导入：`/api/hub/skills`、`/api/hub/skills/import`、`/api/hub/mcp-servers` |
| `spa` | shell | SPA 壳：`/app`、`/app/<path>`、`/shell` 兼容 302 |
| `mcp` | tools | MCP Server（`/mcp`，JSON-RPC 2.0 over HTTP） |

应用级路由：`/` → 302 `/app`；`/home` → 302 `/app/wiki`；`/api` → 版本与应用信息。

页面兼容重定向：`/memory` → 302 `/app/memory`；`/graph` → 301 `/app/wiki`。

> v2.0 起裁撤 traveler 子系统；v2.1 起裁撤 DSH 集成与待办/计划/定时任务；v2.2 起裁撤 folder 路由、weather 域、mcp_client 遗留管理端点与 settings profile/升级端点（端点墓碑见 `contract/api.md` 头部）。

### 1.2 领域目录（`apps/plw/domains/`）

- `knowledge/`：`article`、`wiki`（含 `compiler` 编译管道）、`artifact`（含 `ingest`、`plugins`）、`memory`、`folder`（仅保留 `Folder` 模型，供文章外键）
- `ops/`：`picture`
- `shell/`：`spa`、`settings`、`shared`、`hub`
- `tools/`：`mcp`

架构守卫（`tests/web/test_arch_guard.py`）：领域之间按 R1 规则 import，orchestrator 白名单仅 `mcp_client.py` 2 处。

### 1.3 公共层（`apps/plw/common/`）

| 模块 | 作用 |
|---|---|
| `bootstrap.py` | 启动序列：播种（seed）、目录、建表、迁移、后台服务 |
| `paths.py` / `workspace_ctx.py` | 仓库根锚点、资源路径上下文 |
| `response.py` | 统一响应信封 `{code, message, data}` |
| `builtin_mcp_manager.py` | 进程内内置 MCP 服务管理（pdf-mcp / personllmwiki） |
| `mcp_client.py` | MCP 客户端总线（连接内置/自定义 MCP） |
| `llm.py` / `llm_config.py` / `embedding_config.py` / `context_assembler.py` | LLM 调用、模型配置、Embedding 配置、上下文组装 |
| `scheduler.py` / `sync_service.py` | 后台调度与同步 |
| `migrate.py` / `self_update.py` / `upgrade_check.py` / `upgrade_installer.py` | 数据库迁移、自更新与升级检查/安装 |
| `skill_loader.py` / `skill_import.py` / `slug_utils.py` / `timeutil.py` / `port_utils.py` / `config_store.py` | 技能加载与创建/更新、技能链接下载导入与安全解压、slug、时间、端口、配置存储 |
| `import_sap_materials.py` | SAP 物料导入 |
| `desktop_prefs.py` / `desktop_signals.py` / `window_chrome.py` / `window_geometry.py` / `tray_manager.py` | 桌面壳（PyWebView）偏好、信号、窗口与托盘 |

### 1.4 配置与路径体系（`apps/plw/config.py`）

| 常量 | 默认位置 | 说明 |
|---|---|---|
| `USER_DATA_DIR` | `~/.personllmwiki` | 固定锚点，存 `.env` 与外部智能体稳定入口 `links/skills`（可用 `PERSONLLMWIKI_HOME` 覆盖） |
| `RESOURCE_BASE_PATH` | `USER_DATA_DIR/resource`（可用 `.env` 覆盖） | 唯一数据根，设置页修改后重启生效 |
| `INSTANCE_PATH` | `RESOURCE_BASE_PATH/instance` | SQLite 数据库 |
| `CONFIG_DIR` | `RESOURCE_BASE_PATH/config` | LLM / Embedding 配置 JSON |
| `MCP_DIR` | `RESOURCE_BASE_PATH/shared/mcp` | 全局共享 MCP 服务（PLW / 共享中心 / 智能体共用单一真源；旧 `resource/mcp` 为指向它的 junction） |
| `SKILLS_DIR` | `RESOURCE_BASE_PATH/shared/skills` | 全局共享技能（PLW / DSH / MCP 共用单一真源；旧 `resource/skills` 为指向它的 junction）；启动时由 `sync_stable_skills_link()` 把 `USER_DATA_DIR/links/skills` 指向这里，更换资源路径后 DSH 无需改配置 |
| `SHARED_DIR` | `RESOURCE_BASE_PATH/shared` | 本地共享仓库（公共库存在时用公共库） |
| `ARTICLE_PATH` / `IMAGE_PATH` / `ATTACHMENT_PATH` / `ARTIFACTS_PATH` / `PLUGIN_PATH` / `WIKI_PATH` / `MEMORIES_DIR` | `RESOURCE_BASE_PATH/*` | 各类资源目录 |
| `SEED_DIR` | 仓库根 `seed/`（frozen 态为解包上级） | 随包种子：`seed/skills`、`seed/mcp`、`seed/plugins` |

版本号真源为仓库根 `VERSION`（frozen 态读 `app_version.txt`）。

---

## 2. 知识库管道

- **编译**：`article/*.md` → LLM 概念提取 → 概念合并 → 页面生成 → `wiki/concepts/*.md` → 审批（candidates approve/reject）→ Embedding 向量索引；增量编译用 SHA-256 哈希检测变更。
- **检索问答**：`POST /api/wiki/query` 走混合检索（Embedding 向量 + BM25/jieba），返回答案与引用；实现见 `domains/knowledge/wiki/compiler`。
- **图谱**：`GET /api/wiki/graph` 输出 `{nodes:[{id(slug),label,kind,size,source}], edges:[{source,target}]}`。
- **源与同步**：`/api/wiki/compile`、`/api/wiki/sync`、`/api/wiki/submit`，personal 模式支持公共库同步；`/api/wiki/import-sap` 导入 SAP 物料为知识页。
- **记忆**：`RESOURCE_BASE_PATH/memories/*.md`（+ `_raw/`），`remember` 入库、`forget` 撤回、`promote` 转正为文章源并触发 Wiki 编译。

---

## 3. 素材（artifact）与接入插件

- **素材**：一素材一目录（`resource/artifacts/`），DB 是可重建投影；支持文档 / 网页 / 公众号三链路摄取（`artifact/ingest`）。素材页（`/app/artifact`）提供文档上传与网页/公众号链接导入（公众号入口已从文章页迁至素材页）。网页抓取遇到 JS Cookie 挑战（如 CSDN HTTP 521）时，`ingest/_shared.py` 会按页面模板还原 Cookie 后自动重试，不执行任意 JS。
- **接入**：`resource/plugins/` 下每个来源一个目录，`plugin.json` 声明配置与入口；`plugin_bp` 提供配置、测试、导入、同步；随包种子 `seed/plugins/`（如 wecom）启动时同步。

---

## 4. 共享与能力清单

- **共享中心**（`/shared` 兼容页 + `/api/shared/*`）：发布 / 浏览 / 安装共享条目，含 manifest 校验与来源等级（官方库 / 同事 / 外部）；页面由 Flask 模板 `domains/shell/shared/templates/shared.html` 渲染（继承 `templates/base.html`）。
- **能力清单**（`/api/hub/skills`、`/api/hub/mcp-servers`）：扫描本机文件系统，列出技能与 MCP 服务：
  - Skill：`Config.SKILLS_DIR`（`resource/shared/skills`，全局共享单一真源）+ 随包 `seed/skills`（未安装）。
  - MCP：`builtin_mcp_manager` 进程内已连接服务（从 `Config.MCP_DIR` 即 `resource/shared/mcp` 动态发现）+ `seed/mcp/*/service.json`（随包基线）。`service.json` 设 `"enabled": false` 可停用，seed 不覆盖用户修改。
- **Skill 链接导入**（`POST /api/hub/skills/import`）：支持 SkillHub 技能详情页（单段 `/skills/<slug>` 与带命名空间 `/skills/<namespace>/<slug>`）、zip / tar.gz / tgz、SKILL.md 直链；下载缓存后校验并安装到 `resource/shared/skills`。限制单包 30MB、解压 80MB / 500 文件，拒绝路径穿越（zip-slip）、符号链接、绝对路径与 HTML 页面伪包；重名返回 409，不覆盖已有技能。
- **SPA「共享」页**：`skill` / `mcp` 两个选项卡消费 `/api/hub/*`；Skill 支持导入弹窗，卡片描述自适应填满剩余空间；MCP 卡片展示前 3 个工具名与「更多 N」，点击可查看完整工具清单。

---

## 5. MCP

- **MCP Server**：`/mcp`（streamable-HTTP，JSON-RPC 2.0），对外暴露知识库/文章/记忆等工具，供 AI 客户端调用。
- **技能共享**：技能统一维护在 `resource/shared/skills`；MCP 通过 Tools（`list_skills` / `get_skill` / `create_skill` / `update_skill`）与 Resources（`resources/list` / `resources/read`，URI `skill://<name>/<相对路径>`）暴露；其中 `create_skill` / `update_skill` 仅管理员权限可调用，可直接在 DSH / WorkBuddy 对话中新增或更新共享技能。DSH 通过 `skill-filesystem.customSkillDirs` 读取锚点稳定入口 `USER_DATA_DIR/links/skills`（该 junction 每次启动时自动指向当前 `SKILLS_DIR`，因此更换 `RESOURCE_BASE_PATH` 无需修改 DSH 配置；`~/.dsh/skills` 下的技能链接也指向稳定入口）；WorkBuddy 通过 MCP 读取，不依赖资源路径。
- **MCP Client / 内置 MCP**：`builtin_mcp_manager` 随 PLW 启动内置服务（`pdf-mcp`、`personllmwiki` 等），`mcp_client` 提供连接总线。
- **数据源**：种子在 `seed/mcp/`（含 `pdf-mcp`、`personllmwiki`），启动时同步到 `RESOURCE_BASE_PATH/shared/mcp/`；PLW 只依赖“发现可用服务并调用”，外部 MCP / Skill 升级或替换不影响 PLW 本体。

---

## 6. 前端

- **壳**：`apps/web/src/registry.tsx` 是页面与导航的唯一真源：9 页 → 左栏 5 项（文章 / 图片 / 知识库 / 素材 / Memory）+「共享」页 2 选项卡（Skill / MCP）+ 底栏 2 项（接入 / 设置）；`DEFAULT_PATH='article'`。
- **路由**：Flask `spa_bp` 提供 `/app` 与 `/app/<path>` history fallback，`/shell`（旧桌面壳入口）302 → `/app`。
- **API 层**：`apps/web/src/lib/api.ts` 按 `contract/api.md` 统一封装，全部以响应 `code` 判成败；当前包含素材导入、Skill 链接导入与 MCP/Skill 清单接口。
- **兼容旧页**：`/shared` 仍由 Flask 模板渲染（`base.html` + `static/css/index.css` + `static/js/dialog.js`），SPA 不链接该页；旧多页壳模块（`static/js/modules`、图表/字体库、天气图标与多余组件 CSS）已在 v2.3 清理。

---

## 7. 桌面壳

- `apps/plw/desktop.pyw`：PyWebView（WebView2）窗口加载本地服务；图标 `static/img/app.ico`；窗口几何、托盘、偏好等见 `common/desktop_*.py`、`window_*.py`、`tray_manager.py`。
- 桌面安装包构建脚本在 `packaging/`（见 `PACKAGING.md`）。

---

## 8. 安全与边界

- 单机本地服务：默认监听 `127.0.0.1:5000`，无鉴权头，同源访问；对外暴露需自行评估（`FLASK_HOST=0.0.0.0` 时注意局域网风险）。
- 响应信封：HTTP 状态码恒为 200，业务码在 `code`（200/400/404/500），领域码以 `[XXX]` 前缀出现在 `message`。
- API Key 存储于 `config/` 与实际 `.env`，返回前端时脱敏（前 2 + `****` + 后 4）。
- 路径安全：图片/文章/附件读写做目录内校验；公共库同步仅 personal 模式启用。

---

## 9. 差距与后续方向

- `/shared` 旧模板页与 SPA「共享」页功能重叠：SPA 未消费 `/api/shared/*`，后续可收敛为一套。
- `static/` 仅保留 `/shared` 兼容页所需最小集（`css/{base,themes,layout,index,dialog}`、`components/{sidebar,mcp,automation,shared}.css`、`js/dialog.js`、`img/{app.ico,appicon.svg}`）；`static/dist/` 为 SPA 构建产物。待 `/shared` 迁入 SPA 后可整体退役。
- 桌面安装包构建与源码分发并存，未见自动化发布流水线。
