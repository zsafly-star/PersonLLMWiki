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
- DB 真源：`traveler.db` 中 `traveler_chat` / `traveler_event` 两表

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

**七个工具**（名字固定，注册后 `mcp__traveler__*`）：

| 组 | 工具 | 作用 |
|---|---|---|
| core | `traveler_status` / `traveler_context` / `traveler_attach` | 看状态 / 取上下文（≤4 KiB，超长记 `truncated_fields`）/ 登记产物 |
| run | `traveler_verdict` / `traveler_ask_human` / `traveler_next_step` | 交结论（独立检验角色校验，错误零写入）/ 向人提问 / 看下一道 |
| inspect | `traveler_rejections` | 查退回/重做记录 |

`tools/list` 按工单状态分组暴露（R2.5）：会话未绑定 → 全 7 个；`person_answer`（有未决
attention）→ core+inspect；`working`/`idle` → core+run+inspect。首个带 `ticket_id` 的
工具调用即绑定会话，分组变化经 SSE `tools/list_changed` 通知。

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `TRAVELER_MCP_TOKEN` | 未设 | 设了才要求 `Authorization: Bearer <token>`（否则 401）；只绑 127.0.0.1，禁止 0.0.0.0 |
| `TRAVELER_MCP_META` | 未设 | `=1` 时元工具 `traveler_tools`/`traveler_invoke` 进 `tools/list`；不开也始终能 `tools/call`（能调到全部 7 个的兜底口径） |

## 测试

```bash
cd traveler-svc
python -m pytest -q
```

## 还没做（P3 范围，另发指令）

- stage / attention / job / 不变量四机制（P3；P2 用临时状态源 `_p2_state()` 驱动
  工具分组，P3 落 `stage()` 时只改这一处取数）
- cron 执行器：`schedule` 落库 + 校验语义保留（AutomationTask 表），但 APScheduler
  执行器属 PLW 自动化模块，本服务不实现，挂定时的工单不会被本服务自动拉起
- `ops_attention` 只保留卡死工单待处理项；PLW 域的 wiki 审批 / 公共库同步 / 编译失败
  三类条目仍留在 PLW 侧
