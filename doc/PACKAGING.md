# PACKAGING — 打包、发布与验证

> 目标平台：Windows x64。

---

## 1. 两种分发形态

| 形态 | 分发物 | 目标用户 | 打包入口 |
|---|---|---|---|
| zip + Embedded Python | `PersonLLMWiki-v<版本>.zip` | 开发者 / 内测 | `packaging/build_release.py` |
| 桌面安装包 | `PersonLLMWiki-Setup-<版本>.<构建号>.exe` | 最终非技术用户 | `packaging/build_desktop.py` |

选 Embedded Python 的理由：体积可控（~100MB）、官方维护、免管理员；不选 PyInstaller 单文件（200MB+、MCP 二进制难打包）、不选 Docker。

---

## 2. 目录结构（解压即得）

```
PersonLLMWiki/
├── runtime/   内嵌 Python 运行时（升级不覆盖）
├── app/       应用代码（升级覆盖，必须含 static/dist/）
├── resource/  用户数据（升级永不覆盖）
├── 启动.bat / 停止.bat / 升级.bat
├── .env
└── VERSION
```

关键决策：`runtime/` 与 `app/` 分离、`resource/` 独立于 `app/`、`启动.bat` 内置环境自检。

---

## 3. 打包命令

```bash
# zip 全量包（首次发布）
python packaging/build_release.py 1.0.0
# zip 增量包（版本升级，仅 app/）
python packaging/build_release.py 1.1.0 --update

# 桌面安装包（自动递增构建号）
python packaging/build_desktop.py
# 指定完整版本号
python packaging/build_desktop.py 1.2.3.004
```

桌面安装包流程：生成 `app_version.txt` → PyInstaller（`desktop.spec`，`cwd=src`）→ 复制 `seed/` → Inno Setup（`installer.iss`）→ 产出到 `release/`。

---

## 4. 打包环境与前置校验

| 项 | 要求 |
|---|---|
| 打包环境 | 统一 conda 环境 `flask`（Python 3.10），勿与 base 混用 |
| 原生运行库 | conda 把 `ffi.dll`/`libssl-3-x64.dll`/`sqlite3.dll`/`liblzma.dll`/`libbz2.dll`/`libexpat.dll` 放在 `<env>\Library\bin`；`build_desktop.py` 打包前补 PATH |
| 前端产物 | `desktop.spec` 整目录打包 `static/`（含 `static/dist`）；构建前端后**必须重打包**，否则装旧 bundle |
| 前置校验 | 打包前必须跑通 `python -c "from fastmcp import FastMCP"`（fastmcp 懒加载 + namespace 包，`__init__.py` 缺失会被漏打包） |
| 隐藏依赖 | `desktop.spec` 已加 `collect_submodules('fastmcp')` 及 `packaging`/`httpx`/`mcp`/`pydantic`；pdf-mcp 动态 import 依赖须显式进 `hiddenimports` |
| windowed 子进程 | `console=False` 下 `sys.stderr=None`；`desktop.pyw` 的 `_setup_frozen_logging()` 已提到最顶部 |
| 源码包 | `build_release.py` 排除表**不能含 `dist`**，否则 `/app` 白屏 |

> v2.3 起：DSH 运行时构建脚本 `build_dsh_runtime.py` 与 `seed/dsh` 已删除，随包技能在 `seed/skills`，MCP 种子在 `seed/mcp`。

---

## 5. 升级机制

- **zip/源码版**：`升级.bat` → `common/upgrade_check.py` 的 `check→download→apply`；`versions.json` 清单。app 内在线更新接口 `/api/settings/upgrade/*` 已于 v2.2 裁撤（设置页仅保留版本诊断 `/api/settings/version`）。
- **安装版**：GitHub Releases 发布 `PersonLLMWiki-Setup-<完整版>.exe`，`app_version.txt` 记录完整构建号；tag 使用完整构建号（如 `v1.0.1.007`），附件必须含 `PersonLLMWiki-Setup-<完整版>.exe`。

---

## 6. 验证 SOP

1. **回归**：`python -m pytest tests -q`（基线 328 passed；如改动前端再执行 `cd apps/web && npm run build` 与 `npx playwright test --list`）。
2. **构建**：`python packaging/build_desktop.py <VERSION>`（exit 0）。
3. **产物校验**：EXE > 30 MB 且时间戳为本次；`_internal/` 与 `seed/` 非空；`Setup-*.exe` 非空。
4. **HTTP 冒烟**：启动服务后探针 `/app`、`/shared`、`/api/hub/skills`、`/api/hub/mcp-servers`、`/api/articles`、`/api/wiki/stats` 均 200；`POST /mcp tools/list`；结束打包实例时 `taskkill /IM PersonLLMWiki.exe /F`（**不 kill 用户实例**，端口冲突时设 `PORT`）。
5. **人工安装验证**：单栏布局正常、Web 模式按钮隐藏、窗口几何与托盘正常。

验证报告格式：版本/构建号 → 产物路径与大小 → pytest 结果 → 冒烟状态 → 问题清单 → 结论（✅/❌）。

---

## 7. 减包结论（实测，2026-11-09）

**结论：不换语言。** Python 仅占约 14%，而之前打包里 47% 是一个代码里没用到的能力包。

| # | 动作 | 收益 | 风险 |
|---|---|---|---|
| 1 | 不装 `libreoffice-kit-win32-x64` | −182 MB（45%） | 低（全仓 grep office 零命中） |
| 2 | 裁剪不需要的运行时（只保必需可执行与 dll） | 约 −40 MB | 低 |
| 3 | 不随包 DSH 运行时（v2.3 已删 `seed/dsh` 与 `build_dsh_runtime.py`） | −20~40 MB | 低（知识库形态不再依赖 DSH） |
| 4 | 换 Tauri/Go | −55 MB | 不推荐（重写成本高） |

---

## 附录 · 快速参考

```bash
python packaging/build_release.py 1.0.0                # 全量包
python packaging/build_release.py 1.1.0 --update       # 增量包
python packaging/fetch_runtime.py ./test_runtime requirements.txt  # 单独构建 runtime
python packaging/build_desktop.py 1.2.3.004            # 桌面安装包
```
