# USER-GUIDE — 用户使用指南

> 面向普通使用者。PersonLLMWiki 是本地运行的个人知识库系统，以压缩包（zip）或安装包（Setup.exe）分发，Windows 10/11 64 位解压/安装即可运行，无需装 Python 或任何编程工具。

---

## 1. 系统要求

- Windows 10 / 11 64 位
- 无需安装 Python / conda，运行环境已内置
- 磁盘约 500MB 可用空间
- 建议 Chrome 或 Edge 浏览器

---

## 2. 安装与启动

### zip 版

1. 解压 `PersonLLMWiki-v<版本>.zip` 到任意目录（如 `D:\PersonLLMWiki`）。
2. 双击 `启动.bat`——首次启动自动完成：环境检查、创建数据目录、建桌面快捷方式、启动服务并打开界面。
3. 默认地址 `http://127.0.0.1:5000`；未自动弹出则手动输入。

### 安装版（Setup.exe）

双击安装向导完成安装；数据存于独立目录（默认 `~/.personllmwiki/resource`，`~/.personllmwiki/.env` 记录资源路径），覆盖安装/升级不影响数据。

### 日常启停

- 启动：双击桌面「PersonLLMWiki」图标或 `启动.bat`（已运行时自动打开现有实例）。
- 停止：关闭命令行窗口，或双击 `停止.bat`。

---

## 3. 界面导航

主界面为单窗口，左侧导航分三区 + 底部两项：

| 区 | 内容 |
|---|---|
| 左栏 | 文章 · 图片 · 知识库 · 素材 · Memory · 共享 |
| 共享页选项卡 | Skill · MCP |
| 底部 | 接入 · 设置 |

---

## 4. 核心功能

| 模块 | 用途 |
|---|---|
| 文章 | Markdown 文章管理：目录树、编辑/预览、附件上传 |
| 图片 | 图片库管理：目录树、网格视图、上传与删除 |
| 知识库 | 知识编译、候选审批与检索问答、图谱、SAP 导入 |
| 素材 | 素材库（文档/网页/公众号三链路摄取；原「产物」，内部标识 artifact 不变）；可在本页上传文档或导入网页/公众号链接 |
| Memory | 记忆（remember / forget / promote + 检索） |
| 共享页 | Skill / MCP 清单；Skill 支持链接导入，MCP 可查看完整工具清单 |
| 接入 | 插件（adapter as plugin）配置、测试、导入、同步 |
| 设置 | LLM / Embedding 配置、路径与版本诊断 |

### 导入入口

- **网页 / 公众号**：在「素材」页点「导入网页」或「导入公众号」，粘贴链接即可；公众号导入入口在素材页（不再放在文章页）。
- **文档**：在「素材」页点「导入文档」，支持 PDF / Word / Excel / PPT。
- **Skill**：在「共享」页 → Skill 点「导入」，支持 SkillHub 技能详情页（如 `https://skillhub.cn/skills/<namespace>/<slug>`）、zip / tar / tar.gz / tgz 包与 SKILL.md 直链；导入后安装到全局共享技能目录，同名技能不会覆盖。Skill 卡片展示 `version` 与最后更新日期：`version` 写在 SKILL.md front matter（语义化版本，缺省按 `1.0.0`），最后更新日期由系统取 SKILL.md 修改时间，无需手写。front matter 还支持可选元数据：`when_to_use`（何时使用，参与匹配与搜索）、`enabled`（默认 `true`，设 `false` 停用：卡片显示「已停用」，不参与列表/匹配，仍可通过 MCP `get_skill`/`update_skill` 查看与重新启用）、`author`/`maintainer`、`license`、`category`、`tags`（列表及逗号分隔均可）、`allowed-tools`（允许调用的工具列表）；MCP `create_skill`/`update_skill`/`suggest_skill` 也支持这些参数，`update_skill` 未传 `version` 时自动递增 patch 版本。
- 部分站点（如 CSDN）的 HTTP 521 为浏览器 Cookie 校验，PLW 抓取时会自动处理后重试。

---

## 5. AI 模型配置

- **模型接入**：设置 → 模型接入，填 API Key 与 Base URL，支持多模型切换。
- **向量（Embedding）**：设置 → Embedding 配置；知识库编译与问答依赖 LLM 与向量，二者均需配置可用。
- **版本诊断**：设置 → 版本信息，查看当前版本、依赖、磁盘与内置 MCP 服务状态。

---

## 6. 升级

- zip 版：双击 `升级.bat`，自动检测/下载/应用（约 30 秒），数据不丢。
- 安装版：前往 GitHub Releases 手动下载新版安装包，退出应用后覆盖安装（数据不丢）。

---

## 7. 数据位置与备份

数据统一存于资源根 `RESOURCE_BASE_PATH`（默认 `~/.personllmwiki/resource`，设置页可改，改后重启生效），包含文章、wiki、图片、附件、记忆、素材、数据库（`instance/`）、配置（`config/`）、MCP（`shared/mcp/`）、技能（`shared/skills/`）、共享仓库（`shared/`）；旧 `mcp/`、`skills/` 为指向共享目录的兼容 junction。锚点目录 `~/.personllmwiki`（可用环境变量 `PERSONLLMWIKI_HOME` 覆盖）保存 `.env` 与外部智能体稳定入口 `links/skills`；每次启动时该入口自动指向当前 `shared/skills`，所以更换资源路径并重启后 DSH 无需修改配置即可读取新技能目录，WorkBuddy 通过 MCP 读取也不依赖资源路径。备份 = 完整复制资源根目录及锚点 `.env`。旧版位于锚点根目录下的数据会在启动时自动校验迁移到资源根，源目录保留。

---

## 8. 常见问题

- **浏览器没自动打开** → 手动访问 `http://127.0.0.1:5000`。
- **端口占用** → 编辑 `.env` 设 `PORT=5001`，重启用新端口。
- **导入网页报「抓取失败：HTTP 521」** → CSDN 等站点的浏览器校验，已自动处理 Cookie 后重试；若仍失败，可稍后重试或改用其他来源链接。
- **升级丢数据吗** → 不会，数据目录不参与升级。
- **杀毒报警** → Python 脚本误报，加入信任列表。
- **局域网共享** → `.env` 设 `FLASK_HOST=0.0.0.0`，重启后他人访问 `http://<IP>:5000`。
- **完全卸载** → 停止服务 → 删除安装目录 → 删除桌面快捷方式（数据目录如需一并删除，按需处理）。

---

## 9. 技术支持

先看 `logs/` 日志定位原因；无法解决时联系提供者并附日志。
