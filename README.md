# PersonLLMWiki

**个人知识库系统**（Personal LLM Wiki）

基于 Flask + React 的个人知识管理系统：把散落的文章、图片、素材统一沉淀，经 LLM 编译为互链的 Wiki 知识库，配合向量 + BM25 混合检索、记忆模块与 MCP 工具对外提供知识与记忆能力。

---

## 功能模块

| 模块 | 说明 |
|---|---|
| **文章** | Markdown 文章管理：目录树、编辑/预览、附件上传、文件夹元信息 |
| **图片** | 图片库管理：目录树、网格视图、上传与批量删除 |
| **知识库** | 知识编译（文章 → LLM 概念提取 → 概念合并 → 页面生成 → 审批 → 向量索引）、概念页、待审批候选、图谱、混合检索问答、SAP 导入 |
| **素材** | 素材库（文档 / 网页 / 公众号三链路摄取，原「产物」，内部标识 artifact）；素材页提供文档上传与网页/公众号链接导入 |
| **Memory** | 记忆：remember / forget / promote，按 kind 筛选与检索 |
| **共享** | Skill / MCP 清单（`/api/hub/skills`、`/api/hub/mcp-servers`）与 Skill 链接导入（`/api/hub/skills/import`），MCP 卡片可查看完整工具清单；兼容保留 `/shared` 共享中心（发布 / 浏览 / 安装，git 同步） |
| **接入** | 插件化接入（adapter as plugin）：配置、测试、导入、同步 |
| **设置** | LLM / Embedding 配置、路径与版本诊断 |

---

## 技术架构

```
apps/
├── plw/                    # Flask 后端 + 托管 SPA 构建产物
│   ├── app.py              # Flask 入口（11 蓝图，111 条路由，契约基线 85 端点）
│   ├── config.py           # 路径与配置体系
│   ├── desktop.pyw         # 桌面壳入口（PyWebView）
│   ├── cli.py              # 命令行入口
│   ├── common/             # 公共层：bootstrap、MCP 总线、LLM/Embedding、调度、迁移等
│   ├── domains/
│   │   ├── knowledge/      # article / wiki / artifact / memory / folder(仅模型)
│   │   ├── ops/            # picture
│   │   ├── shell/          # spa / settings / shared / hub
│   │   └── tools/          # mcp
│   ├── static/             # SPA 构建产物 dist/ 与 /shared 兼容页所需最小静态资源
│   └── templates/          # base.html / shared.html（/shared 兼容页）
└── web/                    # React SPA 前端（构建产物输出到 plw/static/dist/）
```

- **后端**：Flask（Flask-SQLAlchemy / Flask-CORS）、SQLite、APScheduler、JSON-RPC 2.0 over HTTP（`/mcp`）
- **前端**：React 19 + TypeScript + Vite + Tailwind CSS 4 + Radix UI + react-router 7，入口 `/app`
- **前端页面（9 页，`apps/web/src/registry.tsx`）**：左栏直挂「文章 / 图片 / 知识库 / 素材 / Memory」，「共享」页含「Skill / MCP」两选项卡，底栏「接入 / 设置」
- **AI**：LLM 多 provider（openai / claude / gemini / ollama）、Embedding 配置 + 本地 ONNX 向量、BM25（rank_bm25 + jieba）
- **文档解析**：PyMuPDF（PDF MCP）、Python-Markdown、Pillow
- **数据**：文件系统为主（Markdown / 图片 / 向量索引），SQLite 为辅（`{RESOURCE_BASE_PATH}/instance/sseditor.db`，默认 `~/.personllmwiki/resource/instance/sseditor.db`）

详细设计见 [doc/ARCHITECTURE.md](doc/ARCHITECTURE.md)。

---

## 编译与构建说明

> 一句话：**后端 Python 免编译直接运行；前端 TypeScript/React 需要 Node 构建，产物落盘到 `apps/plw/static/dist/` 由 Flask 托管。**

### 技术栈速览

| 层 | 技术 | 说明 |
|---|---|---|
| 后端 | Python 3.10 + Flask 3 | 单体应用，11 个蓝图统一注册在 `apps/plw/app.py` |
| 数据 | SQLite（SQLAlchemy）+ 本地文件系统 | 文件为主（Markdown / 图片 / 向量），SQLite 仅存索引与元数据 |
| 前端 | React 19 + TypeScript 7 + Vite 8 | SPA，路由 basename `/app`；Tailwind CSS 4 + Radix UI + react-router 7 |
| 编辑器 / 图谱 | CodeMirror 6、d3-force | Markdown 编辑器与知识图谱力导向布局 |
| 知识库编译 | LLM 多 provider + fastembed（ONNX）+ rank_bm25 + jieba | 概念提取/合并由 LLM 完成，检索为向量 + BM25 混合 |
| 文档解析 | PyMuPDF、Python-Markdown、Pillow | PDF / Markdown / 图片处理 |
| 工具协议 | fastmcp（JSON-RPC 2.0 over HTTP，`/mcp`） | 对外暴露知识与记忆能力 |

### 后端：免编译运行

后端为纯 Python 源码，无需构建步骤：

```powershell
pip install -r requirements.txt
.\dev.ps1 start                 # 或 cd apps/plw && python app.py
```

- 入口：`apps/plw/app.py`（开发脚本默认用 conda 环境 `flask`，路径见 `dev.ps1` 顶部 `$CondaPython`）
- 运行期数据根：`RESOURCE_BASE_PATH`（默认 `~/.personllmwiki/resource/`，可在设置页修改）；`~/.personllmwiki/` 作锚点保存 `.env` 与稳定技能入口 `links/skills`（自动指向当前 `shared/skills`，更换资源路径后 DSH 无需改配置；`PERSONLLMWIKI_HOME` 可覆盖）。首次启动由 `common/bootstrap.py` 建库并从 `seed/` 播种

### 前端：TypeScript 编译 + Vite 打包

环境要求：**Node.js 20+（LTS）**、npm。所有命令在 `apps/web/` 下执行：

```bash
cd apps/web
npm ci                  # 按 package-lock.json 安装依赖
npm run build           # = tsc -b && vite build，产物输出到 apps/plw/static/dist/
```

- **类型检查 + 编译**：`tsc -b`（TypeScript 项目引用构建，类型错误会中断打包）
- **打包**：Vite 8 打包并输出到 `../plw/static/dist/`（`vite.config.ts` 的 `base: '/static/dist/'`，且 `emptyOutDir: true` 会清空旧产物）；SPA 路由 basename 为 `/app`，访问入口是 `http://127.0.0.1:5000/app`
- **构建产物已随仓库提交**：只改后端时无需重新构建前端；改动了 `apps/web/src/` 才需要重新 `npm run build`
- **开发调试**：`npm run dev`（Vite 开发服务器，代理后端接口）；`npm run lint`（oxlint）；`npm run check:layers`（前端分层依赖守卫）；`npm run e2e`（Playwright）
- 修改接口后请同步更新 [contract/api.md](contract/api.md)（`tests/web/test_contract.py` 会校验契约基线）

### 知识库编译（运行时功能，非构建步骤）

「知识库 → 编译」是产品内的运行时管线：文章 → LLM 概念提取 → 概念合并 → 概念页生成 → 人工审批 → 向量索引写入；检索时叠加向量与 BM25。该流程依赖在「设置」中配置好的 **LLM** 与 **Embedding**，未配置时编译与问答不可用。

### 桌面安装版

打包流程（PyInstaller + Inno Setup）见 [doc/PACKAGING.md](doc/PACKAGING.md)，脚本位于 `packaging/`；日常开发无需打包。

---

## 快速开始

### 环境要求

- Python 3.10（推荐 conda 环境 `flask`）
- Node.js 20+（仅前端开发 / 构建需要）

### 安装依赖

```bash
pip install -r requirements.txt
```

### 启动

```powershell
# 开发脚本（推荐）
.\dev.ps1 start      # 启动 Flask 开发服务，http://127.0.0.1:5000
.\dev.ps1 restart    # 重启
.\dev.ps1 stop       # 清理进程

# 或直接启动后端
cd apps/plw
python app.py
```

桌面形态：`cd apps/plw && python desktop.pyw`（PyWebView 窗口）。

### 前端构建

```bash
cd apps/web
npm install
npm run build        # 产物写入 apps/plw/static/dist/
```

### 数据目录

所有项目数据统一存放在资源根 `RESOURCE_BASE_PATH` 下（默认 `~/.personllmwiki/resource/`，设置页可改，改后重启生效）；`~/.personllmwiki/` 保留 `.env` 与稳定技能入口 `links/skills`（可用 `PERSONLLMWIKI_HOME` 覆盖）；稳定入口由 PLW 启动时自动指向当前 `shared/skills`，更换资源路径后 DSH / WorkBuddy 无需修改配置。旧版位于锚点下的数据会在启动时自动安全迁入资源根（源目录保留作备份）：

| 内容 | 位置（相对 `RESOURCE_BASE_PATH`） |
|---|---|
| 文章 | `article/` |
| 图片 / 附件 | `img/`、`attachments/` |
| 知识库 | `wiki/`（概念页 + 向量索引） |
| 素材 | `artifacts/` |
| 记忆 | `memories/` |
| 接入插件 | `plugins/` |
| 数据库 | `instance/sseditor.db` |
| 配置 | `config/`（LLM / Embedding JSON） |
| 技能 / MCP | `shared/skills/`、`shared/mcp/`（均为全局共享真源；旧 `skills/`、`mcp/` 为指向共享目录的 junction） |
| 共享仓库 | `shared/`（配置公共库时优先公共库目录） |

- **技能全局共享**：新建、候选审批与已有技能维护统一指向 `resource/shared/skills`（目录技能 `<name>/SKILL.md` 或单文件 `<name>.md`）。旧 `resource/skills` 启动时自动合并并改为 junction 兼容；DSH 在 `~/.dsh/profiles/*/cordis.patch.yml` 的 `skill-filesystem.customSkillDirs` 指向该目录；MCP 通过 `list_skills` / `get_skill` / `create_skill` / `update_skill` 工具（后两者仅管理员权限可调用）与 `resources/list`、`resources/read`（`skill://<name>/<相对路径>`）暴露同一份技能。共享页「导入」支持 SkillHub 技能详情页（含 `/skills/<namespace>/<slug>`）、zip/tar.gz/tgz 与 SKILL.md 直链，下载并校验后安装到共享技能目录，重名不覆盖。
- **MCP 全局共享**：MCP 服务统一放在 `resource/shared/mcp/<name>/service.json`（+ 自包含运行文件），`resource/shared/mcp/personllmwiki/service.json` 同时声明 PLW 内置服务及对外共享连接地址。旧 `resource/mcp` 启动时自动合并并改为 junction 兼容；可用 `service.json` 的 `"enabled": false` 停用某个 MCP 服务，或直接新增同类型服务目录。`seed/mcp` 只播种 PLW 运行基线，seed 升级不覆盖用户已修改的服务声明；PLW 动态发现并连接可用服务。

### 随包资源（`seed/`）

`seed/` 是随代码仓库/安装包分发的**初始模板与内置资源源**，不是用户数据，不要删除：

- 开发态路径为项目根 `seed/`，打包后为 `_MEIPASS/seed`（见 `apps/plw/config.py` 的 `Config.SEED_DIR`）
- 启动时由 `common/bootstrap.py` 的 `_seed_smart_sync` 同步到资源根（缺失补齐，不删除用户自建/新增文件）：
  - `seed/mcp/` → `RESOURCE_BASE_PATH/shared/mcp/`（PLW 无阻碍运行的基线 MCP：`pdf-mcp` 代码与模型、`personllmwiki` 服务声明；`protect_user_edits=True`，用户可停用/替换，seed 升级不覆盖已有修改）
  - `seed/skills/` → `RESOURCE_BASE_PATH/shared/skills/`（`memory`、`knowledge-base`；仅补缺，不覆盖用户维护的共享技能）
  - `seed/plugins/` → `RESOURCE_BASE_PATH/plugins/`（企业微信接入插件；带 `protect_user_edits`，用户改过的 adapter 不会被覆盖）
- 「共享」页（Hub）读取 `shared/mcp/*/service.json` 与 `seed/mcp/*/service.json` 等，用于展示已共享/随包可安装的服务与技能，并支持通过链接导入技能（写入 `shared/skills/`，限制单包 30MB、解压 80MB/500 文件，拒绝路径穿越、符号链接与重名覆盖）
- 接入插件种子另有 `domains/knowledge/artifact/plugins/seed.py`：目标插件目录缺失时从 `seed/plugins/` 补拷
- 换用全新的 `RESOURCE_BASE_PATH` 或新安装时，内置 MCP / 技能 / 插件依赖 `seed/` 重新播种；打包发布时也必须包含该目录

---

## 测试

```bash
python -m pytest tests -q                       # 后端全量（基线 360 passed）
npx playwright test --list                      # 前端 e2e 用例清单（apps/web）
```

---

## 文档

| 文档 | 内容 |
|---|---|
| [doc/ARCHITECTURE.md](doc/ARCHITECTURE.md) | 架构与设计总纲（后端 / 前端 / 领域模型 / MCP / 安全 / 差距） |
| [doc/USER-GUIDE.md](doc/USER-GUIDE.md) | 用户使用指南 |
| [doc/PACKAGING.md](doc/PACKAGING.md) | 打包、发布与验证 |
| [doc/LESSONS.md](doc/LESSONS.md) | 过程经验与勘误 |
| [contract/api.md](contract/api.md) | 前后端接口契约（基线 85 端点） |

---

## 许可证

[MIT License](LICENSE)
