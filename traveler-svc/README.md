# traveler-svc（随工单独立服务）

PLW（PersonLLMWiki）v1.5.0 P1 独立化产物：随工单（traveler）子系统从 PLW 拆出为
完全自包含的独立服务，不 import 本仓 `src/` 下任何模块（验收 A1）。

## 起服务

```bash
cd traveler-svc
python -m app          # 默认 http://127.0.0.1:8091
```

依赖（仅 3 个，与本仓 PLW 侧一致，不引入新第三方库）：`flask`、`flask-sqlalchemy`、`pyyaml`。

端口/地址可用环境变量覆盖：`TRAVELER_SVC_PORT`（默认 8091）、`TRAVELER_SVC_HOST`（默认 127.0.0.1）。

## 数据根与端口

| 项 | 默认 | 环境变量 |
|---|---|---|
| 数据根 | `~/.traveler` | `TRAVELER_SVC_HOME` |
| 监听 | `127.0.0.1:8091` | `TRAVELER_SVC_HOST` / `TRAVELER_SVC_PORT` |
| DSH 命令 | 自动探测 | `TRAVELER_DSH_CMD` |

数据根布局（真源划分，PRD §3.1）：

- 文件真源：`roles/*.yaml`、`routes/*.yaml`、`demands/*.md`、`tickets/*.md`（首次启动为空时从 `seed/` 播种）
- DB 真源：`traveler.db` 中 `traveler_chat` / `traveler_event` / `traveler_job` 三表

## 从 PLW 导入历史数据

```bash
cd traveler-svc
python tools/import_from_plw.py                    # 默认源 ~/.personllmwiki
python tools/import_from_plw.py --plw-home <dir>   # 指定 PLW 数据根
```

- 文件 4 目录逐个拷入，目标已存在一律跳过（不覆盖），拷入文件记入各目录 `.imported`
- `traveler_chat` / `traveler_event` 两表 INSERT OR REPLACE 重放；幂等，连跑两次第二次「新增 0」
- `traveler_run`（v1.3.0 卡片运行流水）明确不迁移；`cards/` 同为 v1.3.0 遗留，
  一律不导入（报告单列跳过行）；已存在的 `cards/` 不自动删除，确认无需迁移后可手动删除
- 导入前建议先 `--dry-run` 看一遍将发生的变更
- 首次启动可能非空：本机 `~/.traveler` 若已有 v1.4.2 存量导入（工单/需求/角色），
  `.imported` 标记存在，重复导入会自动跳过

## 由 PLW 按需拉起（v1.5.0 R1.7）

访问 PLW 的 `/traveler` 页面时探活失败会自动拉起本服务（lazy spawn）：

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `TRAVELER_SVC_AUTOSTART` | 开 | `0` 关闭自动拉起，只显示提示页 |
| `TRAVELER_SVC_AUTOSTOP` | 关 | `1` 时 PLW 退出收掉**它自己拉起的**进程（手工起的不动） |
| `TRAVELER_SVC_SPAWN_TIMEOUT_S` | 8 | 拉起后等待就绪的超时秒数 |

拉起与探活日志：`~/.traveler/logs/svc.log`；pid 记录：`~/.traveler/svc.pid`。

## MCP 工具面（v1.5.0 P2）

服务自带 MCP Streamable HTTP 端点，DSH 等本机 agent 可直连：

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/mcp` | JSON-RPC：`initialize` / `ping` / `tools/list` / `tools/call`；无 `id` 的 notification → 202 空体 |
| GET | `/mcp` | SSE（`text/event-stream`）：只下发 `notifications/tools/list_changed`，空闲 15s 心跳 |
| DELETE | `/mcp` | 带 `Mcp-Session-Id` 移除会话（幂等） |

启动时幂等写注册文件 `~/.traveler/mcp/service.json`（host/port/path/url/version/tools），
外部按该文件发现服务；写失败不阻断启动，排查看 `logs/svc.log`。

**八个工具**（名字固定，注册后 `mcp__traveler__*`；v1.5.1 P1/D11 七 → 八，+`traveler_propose`）：

| 组 | 工具 | 作用 |
|---|---|---|
| core | `traveler_status` / `traveler_context` / `traveler_attach` | 看状态 / 取上下文（≤4 KiB，超长记 `truncated_fields`）/ 登记产物 |
| run | `traveler_verdict` / `traveler_ask_human` / `traveler_next_step` / `traveler_propose` | 交结论（独立检验角色校验，错误零写入）/ 向人提问 / 看下一道 / 提议偏离计划（follow/jump/insert，仅 adaptive 工单） |
| inspect | `traveler_rejections` | 查退回/重做记录 |

`tools/list` 按工单 stage 分组暴露（P3/D23，状态源 `domain/stage.py::stage()`）：
会话未绑定 → 全 8 个；`person_*` / `closed` → core+inspect（不做结论，只看与登记）；
`queued` / `idle` / `working` → core+run+inspect。首个带 `ticket_id` 的工具调用即绑定
会话，分组变化经 SSE `tools/list_changed` 通知。4 个只读工具（`context` / `next_step` /
`rejections` / `status`）在 `tools/list` 带 `annotations.readOnlyHint: true`；`traveler_context`
的 `role` 块含 `can_write` / `forbidden` / `skills_allowed`（角色约束走结构化上下文，
不回填子会话 prompt）；`traveler_attach` 接受可选 `chat_id`，登记的
`attachments[].by` 记 `chat_id`（缺省 `mcp`）。

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `TRAVELER_MCP_TOKEN` | 未设 | 设了才要求 `Authorization: Bearer <token>`（否则 401）；只绑 127.0.0.1，禁止 0.0.0.0 |
| `TRAVELER_MCP_META` | 未设 | `=1` 时元工具 `traveler_tools`/`traveler_invoke` 进 `tools/list`；不开也始终能 `tools/call`（能调到全部 8 个的兜底口径） |

## stage 状态口径（v1.5.0 P3）

工单的对外状态只有一套推导：`domain/stage.py::stage(ticket)`（纯函数、只读），
UI / API / 打印 / MCP 分组全取它。`ticket.status` 收敛为
`confirmed / verified / cancelled`（旧文件读到 `running|paused` 读入时归一为
`confirmed`，不改文件）；执行中的表达交给 stage。

判定表（自上而下首个命中）：

| stage | 条件 | 标签 |
|---|---|---|
| `closed` | `status ∈ {verified, cancelled}` | 已收口 / 已取消 |
| `person_delivery` | 最近一次 `deliver` job 失败未清除（`ticket['delivery_failed']`） | 投递失败 |
| `person_answer` | 存在未解决 attention（`invariant` 类除外） | 待人工判断 |
| `person_review` | 最新 report == `ready` | 待验收 |
| `person_blocked` | 最新 report ∈ {`blocked`,`failed`} 且其后无更新的 `by=manual` 签；未决 `invariant` attention 同落此 | 阻塞 · 失败 |
| `queued` | 无 `assignment` 或 `assignment.state == 'pending'` | 排队中 |
| `idle` | 最新 report == `waiting` 或 `assignment.state == 'ended'` | 等待触发 |
| `working` | 其余（`assignment.state == 'running'`） | 执行中 |

收口前强制四不变量（`domain/invariants.py`，违例 → 不写 `verified`，落
`attention(kind='invariant')` 停在 `person_blocked`，MCP 与 HTTP 同码
`INVARIANT_VIOLATED{code,detail}`）：`independent_check`（检验角色 ≠ 最近制作签角色）、
`verdict_per_step`（无空签）、`human_gate`（need_human 都有已解决 attention）、
`traceable`（current_step 变化都有 transition）。

## job 排查（v1.5.0 P3）

派发 / 投递 / 续跑先进 `traveler_job` 表再执行（存储先行，强杀可重试）。
单线程消费者按 `kind` 分组、组内 `id` 升序保序；失败按 2→4→8…60s 退避重试，
连续 3 次失败标 `failed`；`deliver` 类连续 3 次失败会把 `delivery_failed` 写进
工单（stage 落 `person_delivery`，UI 出问题条），下次投递成功即清除。

```bash
# 查看积压/失败作业（state ∈ pending/done/failed；待重试的 attempts>0，payload 为 JSON）
sqlite3 ~/.traveler/traveler.db \
  "select id,kind,ticket_id,step,state,attempts,next_at from traveler_job order by id desc limit 20"

# 重放一条 failed 作业（改回 pending 即被消费者接管；同 (kind,ticket,step) 只允许一条 pending）
sqlite3 ~/.traveler/traveler.db \
  "update traveler_job set state='pending',attempts=0,next_at=datetime('now','localtime') where id=<id>"

# 观察 delivery_failed 工单（对应 stage=person_delivery）
sqlite3 ~/.traveler/traveler.db "select ticket_id,detail from traveler_job where kind='deliver' and state='failed'"
```

## 测试

```bash
cd traveler-svc
python -m pytest -q
```

**UI 行为冒烟（A20，真实浏览器）**——模板/字符串断言证明不了"点了有没有反应"，这个脚本用
Edge headless + CDP 真点击：

```bash
python tests/ui_smoke.py            # 需要 websockets + Edge；自起临时服务与临时数据根
python tests/ui_smoke.py --keep     # 排障：保留临时数据根与浏览器 profile
```

覆盖：4 个页面无未捕获 JS 异常、6 个弹窗开→关（X + 遮罩）、全局 confirm、
待人工横幅选项真点一次后服务端 attention 被解决。退出码 0/1/2（2 = 缺浏览器或 websockets，SKIP）。
它**不是 pytest 用例**（文件名不以 `test_` 开头，默认不收集）。

## 发布与升级（v1.5.0 P4）

发布物只有一个 zip；**不做自动升级**（PRD §8）——升级 = 解压新版 zip 到新目录后重跑，
代码目录与数据根分离，数据不受影响。

```bash
cd traveler-svc
python tools/build_zip.py        # 产出 dist/traveler-svc-<VERSION>.zip（当前 0.4.0）
python tests/check_release.py    # A19 zip 机检：顶层 traveler-svc/、无缓存/日志/本地库、VERSION 无 BOM
```

- zip 顶层目录 `traveler-svc/`，含 `tests/` 与 `seed/`；排除 `__pycache__/`、
  `.pytest_cache/`、`*.log`、本地 `traveler.db`（`dist/` 已被根 `.gitignore` 忽略）
- 解压后即用：`cd traveler-svc && python -m app`（依赖与环境变量同上文「起服务」「数据根与端口」）
- 数据根 `~/.traveler`（`TRAVELER_SVC_HOME` 可改）不属于发布物：非空不重新播种；
  升级换代码目录即可，`traveler.db` 与 4 个文件目录原地保留
- MCP 注册无需变更：`~/.traveler/mcp/service.json` 由服务启动时幂等重写（version 自动刷新），
  旧七个工具名不变（P1 新增 `traveler_propose`，共 8 个），外部发现逻辑照旧

## 还没做

- cron 执行器：`schedule` 落库 + 校验语义保留（AutomationTask 表），但 APScheduler
  执行器属 PLW 自动化模块，本服务不实现，挂定时的工单不会被本服务自动拉起
- `ops_attention` 只保留卡死工单待处理项；PLW 域的 wiki 审批 / 公共库同步 / 编译失败
  三类条目仍留在 PLW 侧
- API 响应里 `status` 与 `stage*` 并存一版（D24），下一版删 `status` 过渡字段
