# LESSONS — 过程经验与勘误

> 本文收纳开发过程中仍然有效的经验教训与历史结论；系统现状见 `ARCHITECTURE.md`。

---

## 1. 环境坑

- **非 ASCII 路径禁令**：早期踩过中文文件名 / 非 ASCII 路径的坑（.ps1 无 BOM、中文文件名）。仓库内文件名**禁用中文**，中文写在标题行。
- **PowerShell 运行多行 Python**：`python -c "..."` 引号转义易被 shell 吞，改用 here-string 管道：`$code = @' ... '@; $code | & "<python.exe>" -`。
- **PowerShell 检查 3xx**：`Invoke-WebRequest -MaximumRedirection 0` 读取 `Headers.Location` 会报错，改用 Python `urllib` 自定义 `NoRedirect` handler 探针。
- **端口残留**：Flask reloader 有父子进程，重启前需查 `Get-NetTCPConnection -LocalPort 5000 -State Listen` 并连同父进程结束。
- **PyWebView / Edge runtime**：`PYTHONNET_RUNTIME=netfx` 钉死；桌面壳窗口问题优先查 `desktop_debug.log` 与 `common/window_*.py`。
- **测试解释器**：统一用 conda 环境 `flask` 的 `python.exe` 执行 `python -m pytest tests -q`。

---

## 2. 壳演进史（结论）

| 阶段 | 方案 | 结局 |
|---|---|---|
| v0 | Flask 多页 + JS 模块注入壳 | 退役；`/shared` 兼容页仍加载旧静态外壳 |
| v1 | frag 代理 / shell 合并 | 退役 |
| v2 | React SPA（`/app`，Tailwind4 + Radix，registry 单真源） | **当前**；9 页 / 左栏 5 + 共享 2 选项卡 + 底栏 2 |

已验证的经验：SPA 与旧壳并存时，新页面只登记在 `registry.tsx`（导航唯一真源），不要在旧 `templates/base.html` 体系里继续加页面。

---

## 3. 下线与退役史（结论）

- **traveler-svc**（v2.0）：工单/需求池/多 harness 派工子系统连同代理、SPA 页、`seed/traveler`、打包钩子整体删除；保留 `common/migrate.py::cleanup_traveler_tables` 清旧表。
- **DSH 集成与待办/计划/定时任务**（v2.1）：DSH 桥接、端点、桌面模式切换、待办/计划/自动化/调度页整体裁撤。
- **死路由全裁**（v2.2）：folder 路由、weather 域、mcp_client 遗留管理端点、settings profile/升级端点共 24 个零消费端点删除；`Folder` 模型保留（文章外键）。
- **知识库收敛**（v2.3）：删除 `seed/dsh`（随包技能迁至 `seed/skills`）、`packaging/build_dsh_runtime.py`、`contract/criteria-map.md`、`local/`、`pip/` 缓存、`.screenshots/`、`doc/` 旧截图与 `doc/assets/`、`apps/plw/desktop_debug.log`；`hub` 数据源改为 `Config.SKILLS_DIR` + `seed/skills` + `seed/mcp/*/service.json`；文档全部重写为知识库口径。
- **工作台 `/home`**：v1.3.0 裁掉原首页仪表盘，302 → `/app/wiki`。
- **frag 注入 / 无边框自绘标题栏**：子窗口子类化方案整体废弃，回归原生标题栏。

---

## 4. 勘误史

- **旧路径**：`src/modules`、`frontend/` 均为过期表述，实际为 `apps/plw`、`apps/web`。
- **旧品牌**：ZSSNote 已废弃。
- **契约基线**：v2.2 审计称"预估降到约 54"有误——24 个死端点从未进入 `contract/api.md` 契约表，基线维持 **78**（已在 `contract/api.md` 更正）。
- **调研结论采纳**：调研只保留「结论 + 一句历史」，过程讨论不沉淀。

---

## 5. 文档流程教训

- **漂移根因**：过程与设计混写、多份文档描述同一事实。现在 `doc/` 只保留 4 篇，文档必须以代码现状为准。
- **单一事实来源**：文档与代码冲突时以代码为准。
- **A 判据方法论**：验收判据必须可机械判定、能失败、覆盖反向路径（拒绝/跳过/并发/幂等）。

---

## 6. 需求方法论

- **开工前对账**：先逐块核对需求与代码现状，标出「语义已变 / 建议砍 / 需新增」。
- **删除前确认依赖**：删目录/端点前先全仓 grep 引用方（前端、测试、路由、种子、脚本），同步修改再删。

---

## 7. 外部抓取与导入

- **CSDN HTTP 521**：返回的是动态混淆的 JS Cookie 挑战（参数、位移、数组随机化），不是简单 403。`artifact/ingest/_shared.py` 按页面模板还原 `document.cookie` 后带 Session 重试，不执行 JS；格式不匹配时仍返回原始 HTTP 521。不要在代码里硬编码数组或密钥。
- **SkillHub 命名空间链接**：详情页可能是 `/skills/<namespace>/<slug>`，对应下载 API 参数为 `slug=@<namespace>/<slug>`（需 URL 编码）；解析同时兼容旧 `?namespace=` 形式。
- **Skill 导入边界**：下载 ≤30MB、解压 ≤80MB / 500 文件；拒绝 zip-slip、符号链接、绝对路径与 HTML 页面伪包；同名技能返回 409 不覆盖已有目录。
