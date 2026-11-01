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
- `traveler_run`（v1.3.0 卡片运行流水）明确不迁移

## 测试

```bash
cd traveler-svc
python -m pytest -q
```

## 还没做（P2/P3 范围，另发指令）

- MCP 工具面（P2）
- stage / attention / job / 不变量四机制（P3）
- cron 执行器：`schedule` 落库 + 校验语义保留（AutomationTask 表），但 APScheduler
  执行器属 PLW 自动化模块，本服务不实现，挂定时的工单不会被本服务自动拉起
- `ops_attention` 只保留卡死工单待处理项；PLW 域的 wiki 审批 / 公共库同步 / 编译失败
  三类条目仍留在 PLW 侧
