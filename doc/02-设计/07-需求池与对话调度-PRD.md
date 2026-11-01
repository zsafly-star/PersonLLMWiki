# 07 · 需求池与对话调度 PRD

| 项 | 值 |
|---|---|
| 版本 | v1.4.0 配套 PRD（对应 [task/v1.4.0.md](../../task/v1.4.0.md)）；**r2（2026-10-27）：补 §1.4 三段关系、§1.5 与 dsh-superagent 对比** |
| 状态 | `已定稿`（2026-10-27：6 个未决问题已拍板，见 §17；可直接开工） |
| 日期 | 2026-10-27 |
| 读者 | 开发者（实现）、提出方（评审） |
| 目的 | **在动手前把对象、真源、表结构、状态机、协议、UI 全部定死**，避免"边写边发现要改模型"的返工；并说清它**在 Wiki/DSH 之间的位置**与**与 superagent 的关系** |
| 前置阅读 | [task/v1.4.0.md](../../task/v1.4.0.md)（需求与验收）、[task/v1.3.0.md](../../task/v1.3.0.md) §11（工序签事件化、五态）、[01-架构与集成](../01-架构/01-架构与集成.md) §2（PLW/DSH 五维边界）、[08-SuperAgent 对照](08-SuperAgent对照与v1.5.0借鉴.md) |

---

## 0. 本文档对需求文档的修订与补充

写 PRD 时发现 v1.4.0 需求有五处会导致返工，本文据此修订，并**已同步回 v1.4.0**；另有两处属于**架构定位的补充**（不在原需求里，但不写清会导致"作业段到底该长在哪"反复）：

| # | 原需求 | 问题 | 修订/补充 |
|---|---|---|---|
| 1 | R1.6 建 `traveler_ticket` 表 | 工单的工序签/当前步/状态既是文件又在表 → **双写真源**，必然漂移 | 取消该表。**文件是唯一真源**，DB 只存会话与事件（见 §4.1） |
| 2 | R1.2 需求存文件、列表又要查询 | 未说明列表数据从哪来（容易顺手加一张索引表再漂移） | 明确：需求数量级 < 10³，**列表直接扫目录**，不建索引表 |
| 3 | 未说明"角色不是安全边界" | 容易被误解为权限系统，实现时去写路径沙箱，白做 | 明确：`can_read/can_write/forbidden` **只注入 prompt**，系统不做文件沙箱（见 §13） |
| **4** | **PRD 没有角色管理页的 UI 规格**（只在 §3.3 写了 role 数据结构、§9 列了 GET/PUT 接口） | 实现方只做了 API、没做页面，用户"不知道角色在哪建、提示词在哪改"（v1.4.0 §10.1 退回项 1） | 新增 **§10.5 角色管理页**（线框 + 交互 + **保存与 seed 播种的冲突处理**），验收对应 A19 |
| **5** | §9.1 承诺了 `WORKSPACE_LOCKED`，但没定义"在哪个入口拦" | 实现只做了"没有改 workspace 的接口"，错误码零命中，判据 A10 判定不了 | §9 明确：**工单不提供任何修改 workspace 的接口**；`WORKSPACE_LOCKED` 保留给"未来若开放修改入口"时使用，A10 判据按"无入口 + 会话落该 cwd 分区"验收 |
| **6** | 未写"作业段与 Wiki、DSH 的关系" | 三段式成了口号，边界靠记忆；数据根、调用方向、谁不该做什么都没落纸 | 新增 **§1.4**：职责表、四条通道、三条硬规则、依赖方向、三条数据根 |
| **7** | 未写与 `dsh-superagent` 的关系 | 同一思想骨架（Router/Worker）容易被误认为"重复造"或"该直接用它"，评审与实现都会反复 | 新增 **§1.5**：概念映射表、六条决定性差异、不采用的理由、借鉴清单与两条岔路 |

---

## 1. 产品概述

### 1.1 一句话

**需求池 × 工艺路线 = 工单；工单由主对话调度，每道工序由该角色的子对话执行，子对话产出结构化结论决定下一步。**

### 1.2 解决的问题

| 现状（v1.3.0） | 后果 | 本版 |
|---|---|---|
| 建卡时必须选路线 | 记需求也得先想流程 | 需求先入池，独立于路线 |
| 每步一次性 headless 进程 | 不能追问、不能回看、无法按结论跳转 | 主/子会话 + 可续接 |
| 角色只是拼进 prompt 的文本 | 改一处要改所有路线 | 角色是一等对象 |
| 点一下就开跑 | 用户"没搞明白就跑了" | 确认执行页 |
| 跳转线性 | 谁判的与往哪走无因果 | verdict 驱动 |

### 1.3 边界（不做什么）

并行工序、节点画布、甘特/OEE、多用户权限、虚拟人设、iframe 深链到 DSH 会话、通用工作流 DSL。

### 1.4 与 Wiki、DSH 的关系（三段式的边界）

作业段是 v1.3.0 立起来的第三段。**v1.4.0 阶段它还寄生在 PLW 进程里**（一个 Flask 蓝图、共用 `base.html`）；**v1.5.0 起独立成服务**（自己的端口、数据根、版本）。无论寄生还是独立，三段的分工不变——三段各答一个问题：

| 段 | 回答的问题 | 拥有 | 明确不碰 |
|---|---|---|---|
| **Wiki**（知识） | 我们**知道**什么 | 文章、图片、记忆、技能、Wiki 概念、企业数据（SAP 等） | 不执行任务、不记工单状态、不驱动流程 |
| **DSH**（运行时） | 一次任务**怎么跑** | 会话、模型调用、工具执行、事件流、写锁、profile/插件 | 不懂工序、角色、路线、verdict，也不记业务结论 |
| **作业**（本 PRD） | **干什么、按什么规程、谁签的字** | 需求池、工艺路线、角色、工单、工序签、verdict、人工判定、打印 | 不存知识正文（只存结论与证据路径）、不实现 agent 循环 |

**四条通道**（在架构文档"三条通道"基础上，独立化后多一条）

| 通道 | 协议 | 方向 | 用途 | 阶段 |
|---|---|---|---|---|
| 执行（派发） | headless **CLI**（`--profile headless --json`，可选 `--session-id`） | 作业 → DSH | 派一道工序；`cwd` = 工单 `workspace`；事件流回写 `traveler_event` | v1.4.0 起 |
| 能力面（**新**） | **MCP** `POST /mcp` | DSH → 作业 | agent 取上下文、报 verdict、结构化提问、附证据（7 个 `traveler_*` 工具） | v1.5.0 |
| 知识检索 | MCP（`search_kb` / `read_note` …） | **工序 agent** → Wiki MCP | 查历史决策、引用文档；**作业本体不检索知识** | 已有 |
| UI 嵌入 | iframe + postMessage | PLW 窗口 ↔ DSH web | 仅 **DSH 段**（模式切换壳）；作业段**不用**（D10 自渲染会话） | 已有 |

**三条硬规则**（写死，避免三段混成一锅）

1. **作业不把知识正文搬进工单**：工单文件只存工序签、结论、证据**路径**（D7）。要读正文，由工序内的 agent 走 Wiki 的 MCP 去取——这样工单可 diff、可打印、可进 git，正文仍归 Wiki 管理。
2. **Wiki 不驱动执行**：**没有**"文章变更 → 自动开工单"的链路。开工单的唯一入口是人点「确认执行」（D11）。若要自动事件源（定时巡检、CI 触发），按 v1.5.2 评估，且必须先有不变量层（v1.5.0 R3.5）。
3. **DSH 不知道业务**：工序、角色、路线、verdict 全在作业侧。唯一契约是 **CLI 参数 + 事件类型 + MCP 工具**。因此换运行时（DSH → Pi 或其它）业务层不重写——这是刻意留的换手空间。

**依赖方向（单向，可画成一张图）**

```
              ┌──────────────┐
              │  Wiki（知识） │  文章/图片/记忆/技能
              └──────┬───────┘
                     │ MCP 查询（仅工序内的 agent 用）
                     ▼
   ┌─────────────────────────────────────┐        CLI（派发/续接/事件流）
   │  作业（Domain + UI + 调试）：需求池   │ ───────────────────────────▶ DSH（会话/模型/工具）
   │  路线 / 角色 / 工单 / 工序签 / verdict│ ◀───────────────────────────
   └─────────────────────────────────────┘        MCP 工具（v1.5.0：上下文/结论/提问/证据）
```

**三条数据根，永不相交**（沿用架构文档"数据永不相交"原则）

| 系统 | 数据根 | 内容 |
|---|---|---|
| Wiki | `~/.personllmwiki/` | `instance/*.db`、`article/`、`resource/`、`mcp/` |
| DSH | `$DSH_HOME`（`~/.dsh/`） | `sessions/`、`profiles/`、credentials |
| **作业（独立后）** | **`~/.traveler/`** | `roles/`、`routes/`、`demands/`、`tickets/`、`traveler.db` |

> 这三条根互相**不读写**：作业读不 `~/.dsh` 的内部文件（只能通过 CLI 与事件流），也不解压会话的 `.jsonl.zstd`（C8）。

### 1.5 与 dsh-superagent 的关系与对比

`deepseek-ai/dsh-superagent-prototype`（MIT，**DSH 插件包**，官方自述"研究原型，不要上生产"）与我们**是同一副思想骨架**：常驻的调度者 + 上下文隔离的执行者、事件驱动、结论回来再决定下一步。它也是本 PRD 的主要参照物——完整核对见 [08-SuperAgent 对照](08-SuperAgent对照与v1.5.0借鉴.md)。

**它有、我们没有的关系**：**不是替代品，是参照物 + 未来的执行器选项**。

#### 1.5.1 概念映射

| 它的概念 | 我们的对应 | 关系 |
|---|---|---|
| Source（GitHub / 飞书事件） | 人在界面点「确认执行」 | 我们**没有**自动事件源（刻意）；它的 Source 抽象值得 v1.5.2 评估 |
| Trigger / Thread | 需求（demand）→ 工单（ticket） | 近似，但我们的工单**钉住路线版本** |
| Eval（确定性 Gate + 模型 Assessment）→ Decision | 建单校验（`ROUTE_INCOMPLETE`/`ROLE_NOT_FOUND`…）+ 人工确认 | **我们更简单也更保守**：要不要开工由**人**决定，模型不评估"该不该接" |
| Mandate（授权 + 策略版本） | `ticket.route@version` + 人工确认 | 我们没有策略矩阵，只有路线版本 |
| Ticket | 工单 | 同名同层级 |
| Assignment（pending/running/ended，**与 Ticket 正交**） | `chat`（每工序一轮） | **我们要改**：v1.5.0 引入 assignment 解耦，`ticket.status` 改为只读推导 |
| Executor Session（`worker-<id>`） | 子对话（`csNNN` + `dsh_session_id`） | **同构** |
| Main Session（`orchestrator`） | 主对话（只调度） | **同构**（我们 Q3 也是"只调度不产出正文"） |
| Subscription fan-out（人续话直达执行器） | ❌ 没有 | v1.5.0 P4 / v1.5.1 #4 |
| Attention（结构化待人工决定） | `need_human` → v1.4.2 `awaiting_human` | 我们已有，v1.5.0 升级为 `{question, options}` |
| Report 六态（progress/waiting/ready/blocked/failed/dropped） | `chat.status` 五态 + `verdict` 四值 | v1.5.0 用 stage 推导统一 |
| Stage 七阶段（按"在等谁"，first-match-wins） | `STATUS_LABEL` + `awaiting_human` 特判 | **我们要改**：v1.5.0 R3.1 换成单点推导 |
| Stored work first（先落库再执行、退避重试） | 同步写文件 | v1.5.0 R3.4 引入 `traveler_job` |
| 不变量：独立检验 | v1.3.0 A14（**仅校验路线定义**） | v1.5.0 R3.5 升级为**运行期强制** |
| 工具固定暴露（工具少） | — | 我们 v1.5.0 R2.5 做**工具分组** |
| 外部 Watchdog 会话巡检 | 无 | **原型里也没实现**（08 号文档 §0 已核对），留待 v1.5.2 |

#### 1.5.2 六条决定性差异（为什么它不是我们的替代品）

| 维度 | dsh-superagent | 我们 |
|---|---|---|
| **交付形态** | DSH **插件包**（`dsh plugin add`，寄生在 harness 里，跑在 profile 内） | **独立服务**（v1.5.0：自有端口/数据根/版本）+ MCP 工具面 |
| **触发来源** | GitHub / 飞书**事件**（自动、主动） | **人在界面确认**（被动、可控） |
| **领域深度** | **浅**：一个工作项干完就回复，无角色、无工序门槛、无结论驱动跳转 | **深**：角色、路线、工序签、gate、verdict 跳转、独立检验不变量、打印随工单 |
| **审计产物** | PR、评论、面板记录 | **工序签 + A4 打印随工单 + 结论卡**（可进 git、可归档） |
| **目标场景** | 开源仓库日常维护、PR 自动化、团队 IM | 内部**受控流程**：有工艺、有角色签署、要留痕 |
| **成熟度** | 官方自述研究原型，代码大量由 coding agent 生成 | 383 个测试 + A1–A19 / A1–A7 / A1–A9 三轮验收记录 |

#### 1.5.3 为什么不直接用它当底座

1. **它的领域里没有"工序"**——我们的核心价值（工艺路线 + 工序签 + 结论驱动跳转 + 独立检验）在它的模型里无处安放，硬塞会把 `Ticket` 变成两个东西。
2. **它是 DSH 插件**——我们要的是"能单独发给别人、能独立发版"的系统；插件形态做不到这一点，且要跟着 DSH 版本走。
3. **它是研究原型**——README 明确"可能有 bug、别直接上生产"；我们没有维护它的余力。
4. **风险姿态不同**——它默认 `danger-full-access` + 建议专用系统账号；我们的场景涉及公司物料与图纸路径，不能默认放开（§13 的结论一致：角色不是安全边界，但也不该是"裸奔"）。

#### 1.5.4 我们借鉴了什么（已落到版本计划）

| 借鉴 | 落点 |
|---|---|
| stage 单点推导（"在等谁"） | v1.5.0 R3.1 / A7 |
| assignment 与 ticket 正交 | v1.5.0 R3.2 / A8 |
| Attention 结构化（禁从自由文本推断） | v1.5.0 R3.3 / A6 |
| 存储先行 + 退避重试 + 同 kind 保序 | v1.5.0 R3.4 / A9 |
| 不变量运行期强制 | v1.5.0 R3.5 / A14 |
| 工具分组（按状态裁剪 `tools/list`） | v1.5.0 R2.5 / A13 |
| 面板七原则（计数等于列表长度、安静优先…） | v1.5.0 P4（可选） |
| 订阅扇出（人续话直达执行器） | v1.5.1（计划漂移时一并做） |

#### 1.5.5 两条未来岔路（现在不做决定）

| 岔路 | 触发条件 | 做法 |
|---|---|---|
| **把它的 domain 当执行器** | 若我们只需要"仓库维护"，不需要工序签署 | 保持我们的 `Executor` 端口，内部换实现；我们的路线/工单模型不动 |
| **引入 Source 抽象（自动触发）** | 若"定时巡检/CI 失败自动开工单"成为真实需求 | 照它的 Source/Trigger 概念加 `source` 层，但**必须先有** v1.5.0 R3.5 不变量层，否则自动触发等于自动跳过检验 |

**一句话结论**：**它是"自主优先"的 agent 工作台，我们是"可审计优先"的工艺工单系统**。共享 Router/Worker 骨架与事件驱动，但领域模型、交付形态、证据链完全不同——所以抄它的**机制**，不抄它的**模型**，也不把我们的 domain 塞进它。

---

## 2. 用户与场景

**唯一用户**：本机单人（该用户同时扮演提出方/开发方/专检方，但**角色是职责不是账号**）。

### 场景 A · 记一条需求（不开工）

> 想到"README 缺安装说明" → 进作业段 → 新建需求 → 写标题/正文/验收判据 → 存 → 状态 `pool`。**没有任何工单、没有任何会话。**

### 场景 B · 排一条需求并执行

> 需求池点 RQ002 → 选路线 `doc@v3` → 确认页看到"提出(提出方) → 制作(开发方) → 专检(专检方) → 收口(system)"和目标目录 → 开始执行 → 工单 `T003` `confirmed` 转 `running`，主对话派发第一道。

### 场景 C · 专检判退

> 专检子对话跑完，结论 `verdict=fail` + 证据"pytest 3 failed" → 工单按 `on.fail` 退回「制作」→ 会话树出现「① 制作 ✓ / ② 专检 ✗ 退回 / ③ 制作（重做中）」，**① 的签署与原证据仍可见**。

### 场景 D · 中途关电脑

> 工单 `running` 时进程被杀 → 重启后该 chat 变 `interrupted`、工单 `paused`、租约释放 → 界面上该工序显示"上一轮中断"，点「继续」起一个新子会话。

---

## 3. 领域模型

### 3.1 真源划分（**本 PRD 最关键的决策**）

| 对象 | 唯一真源 | 为什么 |
|---|---|---|
| `role` | 文件 `roles/<id>.yaml` | 需要 diff、评审、随包分发 |
| `route` | 文件 `routes/<name>.yaml` | 同上；版本可 git 追溯 |
| `demand` | 文件 `demands/RQNNN.md` | 人写的事实，要能 git、能复制给别人 |
| `ticket` | 文件 `tickets/TNNN.md` | **工序签 + verdict + 跳转记录都要能离开屏幕（打印）与进 git** |
| `chat`（会话元数据） | DB `traveler_chat` | 运行态，无 diff 价值；被高频查询 |
| `event`（会话全文） | DB `traveler_event` | 大文本、高频追加、按 seq 分页 |

**硬规则**：任何对象不得同时以"文件 + 表"两处为真源。需要索引/加速时只能做**投影**，且投影必须可从真源完整重建（本版不用投影，见 §6.3）。

### 3.2 ER 图

```
                        ┌──────────────┐
                        │   role       │  文件 roles/<id>.yaml
                        │ id,prompt... │
                        └──────┬───────┘
                               │ 被引用（role: <id>）
                        ┌──────▼─────────────┐
                        │   route            │  文件 routes/<name>.yaml
                        │ name, version      │
                        │ steps[] ───────────┼──▶ step 内嵌：{id, role, gate, exit, on{}}
                        └──────┬─────────────┘
                               │ 1
                               │ n            demanda ▸ tickets 派生关系
                        ┌──────▼───────┐  n      1  ┌──────────────┐
                        │   ticket     │───────────▶│   demand     │  文件 demands/RQNNN.md
                        │ TNNN         │            │ RQNNN        │
                        │ 工序签+跳转   │            └──────────────┘
                        └──────┬───────┘
                               │ 1
                               │ n
                        ┌──────▼───────┐  n      1  ┌──────────────┐
                        │    chat      │───────────▶│    event     │  DB
                        │ csNNN        │            │ seq,type,..  │
                        │ parent_id ⟲  │            └──────────────┘
                        └──────────────┘
                          自引用：主对话 parent_id = NULL，子对话指向主对话
```

**基数**：`demand 1 : n ticket`（一条需求可多张工单，换路线重开）；`ticket 1 : n chat`（每道工序每轮一个）；`chat 1 : n event`。

### 3.3 对象字段

#### role（文件）

```yaml
id: developer
name: 开发方
prompt: |
  你是「开发方」。职责：按需求与门槛完成制作，交付可验证的产物。
  禁止：修改验收判据、跳过自检、修改他人的检验结论。
  ...（其余规范正文）
can_read: ["<workspace>/**"]
can_write: ["<workspace>/**"]
forbidden: ["修改 task/ 下已 verified 的验收判据"]
skills_allowed: []        # 空 = 期望不调任何 skill（配合 D12）
```

#### demand（文件 `demands/RQ001.md`）

```markdown
---
id: RQ001
project: PersonLLMWiki
title: 修复登录超时
status: pool            # pool | scheduled | closed
created_at: 2026-10-27T09:01:00
source: manual          # manual | patrol | external
---
## 正文
（要什么、为什么、现状）

## 验收判据
- A1 ...
- A2 ...
```

#### route（文件 `routes/bugfix.yaml`）

```yaml
route: bugfix
version: 3
title: 代码改动（有可执行门槛）
workspace_required: true
steps:
  - {id: 提出, role: proposer,  exit: "§1 齐全", on: {pass: 制作, need_human: pause}}
  - {id: 制作, role: developer, gate: [合同, pytest],  on: {pass: 自检, fail: 提出}}
  - {id: 自检, role: developer, exit: "自跑绿",       on: {pass: 专检, fail: 制作}}
  - {id: 专检, role: inspector, gate: [独立通道],     on: {pass: 收口, rework: 制作, need_human: pause}}
  - {id: 收口, role: system,    exit: "写 INDEX",     on: {pass: done}}
```

**校验规则**（建工单时全部执行，任一失败拒绝）：

| 规则 | 错误码 |
|---|---|
| 至少一道 `type=检验` 工序，其 `role` ≠ 上一道制作工序的 `role` | `ROUTE_NO_INDEPENDENT_CHECK` |
| `on` 必须含 `pass` 与 `fail` | `ROUTE_INCOMPLETE` |
| `on` 的目标 ∈ 本路线工序 id ∪ {`pause`, `done`} | `ROUTE_BAD_TARGET` |
| 每个 step 的 `role` 必须存在于 `roles/` | `ROLE_NOT_FOUND` |
| `workspace_required` 为真时请求必须带 workspace | `WORKSPACE_REQUIRED` |

#### ticket（文件 `tickets/T001.md`）

```markdown
---
id: T001
demand: RQ001
route: bugfix
route_version: 3
workspace: D:/repo/x
status: running          # confirmed | running | paused | verified | cancelled
current_step: 制作
root_chat: cs001
created_at: 2026-10-27T09:12:33
finished_at:
---
## 工序签

### 提出 · proposer
- [2026-10-27T09:13:02] sign  dur=41s  chat=cs002  verdict=pass
  证据: task/v1.4.0.md#L15-L30

### 制作 · developer
- [2026-10-27T09:20:11] fail  dur=7m09s  chat=cs004  verdict=fail
  证据: pytest 3 failed（见 cs004 全文）
- [2026-10-27T09:31:40] sign  dur=11m02s chat=cs006  verdict=pass
  证据: pytest 12 passed
```

**工序签一行 = 一次事件**（沿用 v1.3.0 §11 R4.1）：`kind ∈ {sign, fail, rework, skip, cancel}`；`dur` 来自 chat 的 `started_at/finished_at`；**退回只追加，不清除旧行**。

#### chat（DB）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT PK | `csNNN`（PLW 分配，ASCII） |
| `ticket_id` | TEXT NOT NULL | `TNNN` |
| `parent_id` | TEXT NULL | 主对话为 NULL；子对话 = 主对话 id |
| `step` | TEXT | 工序 id；主对话为空串 |
| `role_id` | TEXT | 引用 role |
| `dsh_session_id` | TEXT NULL | **DSH 产出**；首跑取到前为 NULL（C10） |
| `status` | TEXT | `pending` / `running` / `done` / `interrupted` / `lost` |
| `verdict` | TEXT NULL | `pass` / `fail` / `rework` / `need_human` |
| `verdict_raw` | TEXT | 原始 JSON 块（解析失败时保留） |
| `code` | TEXT | `VERDICT_UNPARSABLE` 等失败码 |
| `started_at` / `finished_at` | TEXT | ISO8601 |
| `tokens_in` / `tokens_out` | INTEGER | 来自 `status.step_end.usage` 累加 |

#### event（DB）

| 字段 | 类型 | 说明 |
|---|---|---|
| `chat_id` | TEXT | |
| `seq` | INTEGER | 该 chat 内自增，从 1 |
| `type` | TEXT | `session/status/thinking/tool_call/tool_result/text/final/unknown` |
| `payload` | TEXT | JSON；>`8 KiB` 的字符串截断并置 `truncated:true` |
| `ts` | TEXT | 落库时间 |

主键 `(chat_id, seq)`。

---

## 4. 文件布局

```
<TRAVELER_PATH>                      # 默认 ~/.personllmwiki/traveler
├── roles/
│   ├── proposer.yaml
│   ├── developer.yaml
│   ├── inspector.yaml
│   └── system.yaml
├── routes/
│   ├── bugfix.yaml  (v3)
│   ├── doc.yaml     (v3)
│   └── patrol.yaml  (v3)
├── demands/
│   └── RQ001.md
├── tickets/
│   └── T001.md
├── locks/                           # 不在 git 内，运行时产物
│   └── T001__制作.lock
└── archive/                         # 归档（本版只建目录）
```

**ASCII 文件名硬约束**（C4）：`RQ001.md` / `T001.md` / `roles/<id>.yaml`；中文只出现在内容与 `title` 字段。

---

## 5. 数据库设计

### 5.1 DDL（SQLite，走 `common/migrate.py` 的 MIGRATIONS）

```sql
-- 会话元数据
CREATE TABLE traveler_chat (
  id              TEXT PRIMARY KEY,
  ticket_id       TEXT NOT NULL,
  parent_id       TEXT,
  step            TEXT NOT NULL DEFAULT '',
  role_id         TEXT NOT NULL DEFAULT '',
  dsh_session_id  TEXT,
  status          TEXT NOT NULL DEFAULT 'pending',
  verdict         TEXT,
  verdict_raw     TEXT,
  code            TEXT,
  started_at      TEXT,
  finished_at     TEXT,
  tokens_in       INTEGER DEFAULT 0,
  tokens_out      INTEGER DEFAULT 0
);
CREATE INDEX idx_chat_ticket ON traveler_chat(ticket_id, started_at);
CREATE INDEX idx_chat_session ON traveler_chat(dsh_session_id);

-- 会话事件（全文）
CREATE TABLE traveler_event (
  chat_id  TEXT NOT NULL,
  seq      INTEGER NOT NULL,
  type     TEXT NOT NULL,
  payload  TEXT NOT NULL DEFAULT '{}',
  ts       TEXT NOT NULL,
  PRIMARY KEY (chat_id, seq)
);
```

### 5.2 迁移项（每项 `probe` + `id`，幂等）

| id | 内容 | probe |
|---|---|---|
| `traveler_chat.table` | 建表 | 表不存在 |
| `traveler_event.table` | 建表 | 表不存在 |
| `traveler_run.migrate` | 旧 `traveler_run` 的 `running` 行收口为 `interrupted` | 存在 `traveler_run` 且 status='running' |

（`traveler_run` 表**保留**，只做历史；新代码不再写它。）

### 5.3 为什么不建 `traveler_ticket` 表

工单数量级：单人/单机，年累计 < 500。列表 = 读目录 + 读每个文件 frontmatter，实测同类实现（现有 `cards/` 扫描）在几十条量级无感知延迟。

建表则必须解决「文件改了表没同步」「表改了文件没同步」「崩溃时半写」，为省几毫秒引入永久性漂移风险，**不做**。

> 若未来工单 > 2000 张，再加**投影表**，规则：可从文件完整重建、只读、可随时 drop 重建。

---

## 6. 状态机

### 6.1 工单 `ticket.status`

```
        ┌─────────┐ 确认执行   ┌───────────┐ 开始   ┌─────────┐
新建需求 ─▶│  (无工单) │──────────▶│ confirmed │──────▶│ running │
        └─────────┘            └───────────┘        └────┬────┘
                                      │                  │
                                    取消│         ┌──────┴───────┐
                                      ▼         ▼              ▼
                                 ┌───────────┐ ┌────────┐  ┌──────────┐
                                 │ cancelled │ │ paused │  │ verified │
                                 └───────────┘ └───┬────┘  └──────────┘
                                                   │继续（新 chat）
                                                   └──────▶ running
```

| 迁入条件 | 触发者 |
|---|---|
| `confirmed` | 确认执行 API |
| `running` | 「开始执行」/ 某步完成且 verdict 指向下一工序 |
| `paused` | ① verdict=`need_human` ② 人工暂停 ③ 进程中断收口 |
| `verified` | 收口工序 verdict=pass 且 `on.pass=done` |
| `cancelled` | 人工取消（已产生的 chat 全部 `interrupted`，不删除） |

### 6.2 会话 `chat.status`

```
pending ──spawn──▶ running ──final──▶ done
                     │
                     ├──▶ interrupted（进程被杀 / 重启收口）
                     └──▶ lost（首跑未取到 session_id 即失败，C10）
```

**注意**：`verdict=fail` **不是** chat 失败——会话正常结束、结论是 fail。失败只有 `lost/code`。

### 6.3 工序签的"五态"推导（页面与打印用，不落库）

| 态 | 判定 |
|---|---|
| 未开工 | 无任何事件 且 ≠ `current_step` |
| 进行中 | 存在 `chat.status=running` 指向该工序 |
| 已签 | 最新事件 `kind=sign` |
| 免除 | 存在 `kind=skip`（含 reason） |
| 作废 | 存在 `kind=cancel` |
| （退回） | 若最新事件是 `fail` 且该工序不是 current → 显示红色 `↩ 退` |

---

## 7. 核心流程

### 7.1 主流程

```
需求池 pool
   │ 选路线 + 确认执行
   ▼
工单 confirmed ──建立主对话 chat(cs001, parent=NULL, step='')──┐
   │                                                          │
   ▼ 开始执行                                                 │
工单 running                                                  │
   │                                                          │
   ├─▶ 派发 current_step ──▶ 子 chat(cs00N, parent=cs001)     │
   │                              │                           │
   │                              ▼                           │
   │                         dsh headless --json             │
   │                              │                           │
   │                        ┌─────┴──────┐                    │
   │                     verdict      无/非法 verdict          │
   │                        │              │                  │
   │                  按 on 跳转      视为 fail                 │
   │                        │              │                  │
   │                        ├──▶ 下一工序 ─┘                  │
   │                        ├──▶ 退回（追加事件，不清旧签）      │
   │                        ├──▶ pause（工单 paused）          │
   │                        └──▶ done（收口验证 → verified）    │
   └──────────────────────────────────────────────────────────┘
```

**核对结论（2026-10-27，对齐已提交代码）**：主流程与实现一致（`start_ticket` → 建 root chat → `running` → `_dispatch_loop` → claim → 建子 chat → 子会话 → verdict → 签名 + transition → 跳转），但有**一处未实现**：

> ⚠️ **主对话只有"派发"没有"收回"**。R2.2 要求主对话"派发（写一条 dispatch 记录）、收回（写一条结果记录）"；实测 `root_chat` 只在开始时写入一条 `role=dispatch` 的「工单开始执行」，**每道工序结束后没有回写**。后果：会话树里主对话节点几乎为空，"主对话（调度）全文"看不到调度轨迹。
> 已列入 [v1.4.2 §11 P4](../../task/v1.4.2.md) **R4.4 + A23**（每步结束追加一条 `{step, verdict, to_step}` 的调度记录）。

### 7.2 一次工序的完整时序

```
UI            PLW(traveler)        dispatch/session_driver        dsh headless
│  点「开始执行」                    │                              │
│───────▶  POST /start             │                              │
│            │ validate_route      │                              │
│            │ 建主 chat (pending)  │                              │
│            │ save ticket=running │                              │
│◀───202─────│                      │                              │
│            │ ── 派发 current_step ─▶│                             │
│            │                       │ claim 租约(locks/T001__提出) │
│            │                       │ 建子 chat (pending)          │
│            │                       │ ── spawn ──────────────────▶│ 不带 --session-id
│            │                       │ ◀──── session 事件 ─────────│ {sessionId}
│            │                       │ 立刻落库 dsh_session_id      │
│            │                       │ ◀──── text/final 事件流 ────│
│            │ ◀── 逐条 event ────────│ 落 traveler_event            │
│◀─轮询/SSE──│                       │ parse verdict                │
│            │ ◀── verdict/status ───│ transition 写 ticket 文件     │
│            │ save ticket/step      │ release 租约                  │
│            │ ── 若下一工序 → 派发 ──▶│（循环，最多 20 道）            │
```

### 7.3 跳转与退回

| verdict | 去向 |
|---|---|
| `pass` | `on.pass`（工序或 `done`） |
| `fail` | `on.fail`（缺省回退到上一道制作工序） |
| `rework` | `on.rework`（缺省同 `on.fail`） |
| `need_human` | `pause`，工单 `paused` |
| 解析失败 | **按 `fail` 处理**，`code=VERDICT_UNPARSABLE`，`verdict_raw` 保留原文 |
| **门禁否决**（§8.3 第 0 步） | 门禁不通过一律按 `fail`，`code=GATE_OVERRIDDEN`；**模型自评 pass 不生效** |

**退回的写入规则**（硬约束）：只向 ticket 文件追加一条 `fail` 事件，**不得**改动已有 `sign` 行的 `dur/chat/verdict/证据`。对应验收 A7。

### 7.4 中断与恢复

| 场景 | 处理 |
|---|---|
| 进程被 kill | 启动时把 `chat.status=running` → `interrupted`、`ticket.status=running` → `paused`、删除对应锁文件 |
| 用户点「继续」 | 起**新 chat**（不续旧会话），UI 标注"上一轮中断"；旧 chat 全文仍可查 |
| 首跑未取到 session_id | chat → `lost`，工单停在**当前工序**并置 `paused`（**不是** `回上一工序`，也**不新建会话假装成功**） |

**两类"失败"必须分开处理**（核对时补：原 PRD 未区分，实现已区分）

| 类型 | 触发 | chat | 工单 | 是否写签名/跳转 |
|---|---|---|---|---|
| **进程级失败** | `SESSION_NOT_EXIST` / `SESSION_LOST` → `lost`；`EXEC_ERROR`（子进程异常）→ `interrupted`；claim 失败 | `lost` / `interrupted` | **`paused`**（停在当前工序，等人） | **不写**：不走 `on.fail`，不追加签名 |
| **verdict 级失败** | 进程正常退出，但无 `final`（`FINAL_MISSING`）或结论不可解析（`VERDICT_UNPARSABLE`）或门禁否决（`GATE_OVERRIDDEN`） | `done` | 按 `on.fail` 跳转（缺省回退上一道制作工序） | **写** `kind=fail` 签名 + transition |

> 这条区分很关键：**"机器出问题"要人接手，"结论是否定"要走流程**。混为一谈会导致两种错误——进程异常被当成"专检不通过"退回去重做，或结论否定被当成"卡住了"等人。

**核对结论（2026-10-27）**：实现与上表一致（`_execute_sub_session` 的 `ok=False` 分支 → `ticket.paused` 且不写签名；`resolve_verdict` 的 `FINAL_MISSING`/`VERDICT_UNPARSABLE` → `fail` 并跳转）。原 §7.4 第 3 行写的"工单回上一状态"**措辞有歧义**，已按实现改为"停在当前工序并置 paused"。

---

## 8. 会话协议

### 8.1 命令

```bash
# 首跑（不续）：从输出的事件流里取 sessionId
dsh --profile headless --json --cwd<由进程cwd决定> "<prompt>"

# 续接
dsh --profile headless --json --session-id <sessionId> "<prompt>"
```

- `cwd` = ticket.workspace（D9）；**创建后不可改**
- `--session-id` **只续不建**（实测 A-2）；PLW 不得自造 id（C10）
- 每次调用只跑一个任务；"追问"= 再调一次 + 同 id

### 8.2 事件 → DB 映射

| 事件 `type` | 落库 | 用途 |
|---|---|---|
| `session` | 取 `sessionId`、`cwd` | 立刻写 `traveler_chat.dsh_session_id` |
| `status` | 全存；`step_end.usage` 累加 tokens | 进度与成本 |
| `thinking` | 存（折叠展示） | 过程可回看 |
| `tool_call` / `tool_result` | 存；结果 >8 KiB 截断 | 证据链 |
| `text` | 存 | 正文 |
| `final` | 存；**verdict 从这里提取** | 结论 |
| 其他/未知 | 存 `type=unknown` + `payload_raw` | 容错（C7） |

### 8.3 verdict 判定与提取

**第 0 步 · 门禁复核（Q1 决议：门禁优先）**

若本工序在路线里声明了 `gate`，且 gate 含**可运行判据**（白名单：`pytest`、`command:<shell>`），由系统执行门禁，模型的自评只能写 `summary`/`evidence`：

| 门禁结果 | 最终 verdict | 说明 |
|---|---|---|
| 全部通过 | `pass` | 即使模型自评 fail，以门禁为准；模型原话保留在 `verdict_raw` |
| 任一失败 | `fail` | 即使模型自评 pass → **门禁否决**，`code=GATE_OVERRIDDEN` |
| 无法执行（命令不存在/超时） | 取模型自评 | `code=GATE_UNAVAILABLE`，并在工序签上标注，供人复核 |

无 `gate` 或 gate 不含可运行判据 → 直接进入第 1 步（模型自评）。

**第 1 步 · 从 final 提取**

```
0. 若第 0 步已判定 → 跳过 1–4，直接用第 0 步结论，仍需执行 5–6 取 summary/evidence
1. 取该 chat 最后一条 type=final 的 payload.text
   （若无 final → code=FINAL_MISSING，按 fail）
2. 用正则找最后一个 ```json ... ``` 代码块；找不到则退化为"整段尝试 json.loads"
3. 解析失败 → code=VERDICT_UNPARSABLE，verdict=fail，verdict_raw=原文尾部 2 KiB
4. 校验 verdict ∈ {pass, fail, rework, need_human}；非法 → 同上
5. 取 summary（≤200 字）、evidence（list[str]，超过 5 条截断）
6. 写 chat.verdict / verdict_raw，并追加到 ticket 工序签
```

**核对结论（2026-10-27，对齐 `transition.py` 已提交代码）**

| 规则 | 代码位置 | 一致 |
|---|---|---|
| 门禁白名单仅 `pytest` / `command:` | `_runnable_gates()` L82-90 | ✅ |
| 门禁通过 = `pass`（**即使模型说 fail**） | `resolve_verdict()` L164-165 | ✅ |
| 门禁失败 = `fail` + `GATE_OVERRIDDEN` | L166-167 | ✅ |
| 门禁不可执行 → 取模型自评 + `GATE_UNAVAILABLE` | L168-172 | ✅ |
| 无 final → `FINAL_MISSING` → `fail` | L175-176 | ✅ |
| 不可解析 → `VERDICT_UNPARSABLE` → `fail` | L177-178 | ✅ |
| `verdict_raw` 保留尾部 | `_build_verdict()` **保留尾部 2000 字符** | ✅（PRD 写 2 KiB，一致） |
| 门禁命令超时 | 硬编码 **600s**（`_run_shell`），超时按 fail | ⚠️ PRD §14 的 `STEP_TIMEOUT_S=900` 与它无关，见 §14 核对 |
| 跳转缺省 | `pass`→`done`；`fail`/`rework`→上一道 `type=制作`；`need_human`→`pause` | ✅ `resolve_jump()` L182-230 |

> ⚠️ 一个**已知的小瑕疵**：事件截断先把字符串截到 8 KiB，再包成 `{"truncated":true,"partial":...}`，实际 payload 会略超 8 KiB（`session_driver.py:126-131`）。不影响判据，但 §8.2 的"≤8 KiB"应理解为"内容 ≤8 KiB"。

### 8.4 prompt 组装（保证 A1 可验）

```
[角色规范]      ← role.prompt 全文
[禁止项]        ← "不要调用 skill 工具；只使用随工单上下文"（D12）
[工单上下文]    ← ticket 摘要 + 需求正文 + 路线 + 本工序 gate/exit
[上一道结论]    ← 若为退回，附上一轮 fail 的 evidence
[输出要求]      ← 必须以致命格式结尾，给一个 json 示例（见 §8.3）
```

**测试钩子**：prompt 末尾附 `--` 之后追加一行 `[role-mark:<uuid>]`，供 A1 断言"角色提示词真的进了会话"。

---

## 9. API 契约

所有响应沿用项目约定：HTTP 200 + body `{code, message, data}`；错误走 `code`。

| 方法 | 路径 | 说明 | 主要错误 |
|---|---|---|---|
| GET | `/traveler` | 需求池页 | — |
| GET | `/traveler/ticket/<id>` | 工单执行页 | `TICKET_NOT_FOUND` |
| GET | `/traveler/roles` | **角色管理页**（§10.5；第 1 轮漏做，补做） | — |
| GET | `/api/traveler/roles` | 角色列表 | — |
| PUT | `/api/traveler/roles/<id>` | 保存角色 | `ROLE_BAD_YAML` |
| GET | `/api/traveler/routes` | 路线列表（含校验状态） | — |
| GET | `/api/traveler/demands` | 需求池列表（支持 `status=`/`q=`） | — |
| POST | `/api/traveler/demands` | 建需求 | `DEMAND_TITLE_REQUIRED` |
| PATCH | `/api/traveler/demands/<id>` | 改需求 | `DEMAND_NOT_FOUND` |
| POST | `/api/traveler/tickets/preview` | **确认执行页数据**（不落盘） | 见 §3.3 校验表 |
| POST | `/api/traveler/tickets` | 生成工单（`confirmed`） | `DEMAND_NOT_POOL`、§3.3 全部 |
| POST | `/api/traveler/tickets/<id>/start` | 开始执行（建主对话） | `WORKSPACE_NOT_EXIST`、`DSH_NOT_AVAILABLE` |
| POST | `/api/traveler/tickets/<id>/resume` | 从 `paused` 继续（新 chat） | `TICKET_NOT_PAUSED` |
| POST | `/api/traveler/tickets/<id>/cancel` | 取消 | `TICKET_DONE` |
| POST | `/api/traveler/tickets/<id>/step/<step>/run` | 手动跑某道（含重做） | `CLAIM_CONFLICT`、`STEP_NOT_FOUND` |
| POST | `/api/traveler/tickets/<id>/step/<step>/skip` | **免除某道工序**（Q6：必须带 `reason`，否则拒） | `SKIP_REASON_REQUIRED`、`STEP_ALREADY_SIGNED` |
| POST | `/api/traveler/tickets/<id>/step/<step>/decide` | **人工判定**（v1.4.2）：`pass` / `fail` / `rework` / `resume`，写 `by=manual` 签名后复用 `resolve_jump` | `NOT_AWAITING_HUMAN`、`REASON_REQUIRED`、`BAD_TARGET`、`NOTE_REQUIRED`、`BAD_ACTION`、`STEP_ALREADY_SIGNED` |
| GET | `/api/traveler/tickets/<id>` | 工单详情（含工序签、会话树） | `TICKET_NOT_FOUND` |
| GET | `/api/traveler/chats/<chat_id>/events` | 事件分页（`before_seq`,`limit`） | `CHAT_NOT_FOUND` |
| GET | `/traveler/ticket/<id>/print` | 打印视图 | — |

### 9.1 错误码表

| code | 触发 | 用户可见文案（建议） |
|---|---|---|
| `DEMAND_NOT_FOUND` | 需求不存在 | 需求 RQxxx 不存在 |
| `DEMAND_NOT_POOL` | 需求已被排程/关闭 | 该需求已排程，请先关闭旧工单 |
| `DEMAND_TITLE_REQUIRED` | 建需求缺标题 | 请填写需求标题 |
| `ROUTE_NOT_FOUND` | 路线不存在 | 路线 xxx 不存在 |
| `ROUTE_INCOMPLETE` | `on` 缺 pass/fail | 路线不完整：工序「制作」缺少 fail 去向 |
| `ROUTE_NO_INDEPENDENT_CHECK` | 制作与检验同角色 | 检验角色不能与制作角色相同 |
| `ROUTE_BAD_TARGET` | `on` 指向不存在的工序 | 工序「专检」的 rework 目标不在本路线 |
| `ROLE_NOT_FOUND` | 路线引用了不存在的角色 | 路线引用了角色 `xxx`，但角色库中没有 |
| `ROLE_BAD_YAML` | 角色文件解析失败 | 角色文件格式错误 |
| `WORKSPACE_REQUIRED` | 必填未填 | 该路线要求填写目标仓库 |
| `WORKSPACE_NOT_EXIST` | 目录不存在 | 目标仓库不存在：D:/xxx |
| `WORKSPACE_LOCKED` | 工单已产生会话后改 workspace（预留：当前工单不提供修改 workspace 的入口，故无触发点，见 §9 已定问题 5） | 目标仓库已锁定（会话已归属该目录） |
| `TICKET_NOT_FOUND` / `TICKET_NOT_PAUSED` / `TICKET_DONE` | 状态不允许 | — |
| `CLAIM_CONFLICT` | 同一工序已被领取 | 该工序正在执行中，请稍候 |
| `SESSION_NOT_EXIST` | 续接时 id 不存在 | 会话已失效，将新建会话 |
| `VERDICT_UNPARSABLE` | 结论不可解析 | 结论格式异常，已按「不通过」处理 |
| `GATE_OVERRIDDEN` | 门禁结果与模型自评相反 | 门禁未通过，模型结论已否决 |
| `GATE_UNAVAILABLE` | 门禁命令不存在/超时 | 门禁无法执行，已按模型结论处理，请人工复核 |
| `SKIP_REASON_REQUIRED` | 免除未填理由 | 免除工序必须填写理由 |
| `STEP_ALREADY_SIGNED` | 已签署的工序再免除 | 该工序已签署，不能免除 |
| `NOT_AWAITING_HUMAN` | 工单非 `paused` 或当前步不是 `need_human` | 工单当前不处于待人工判定状态 |
| `REASON_REQUIRED` | 退回/重做未填理由 | 退回/重做必须填写理由 |
| `BAD_TARGET` | 退回目标不在本路线 | 目标工序 xxx 不在本路线 |
| `NOTE_REQUIRED` | 补充要求继续未填备注 | 补充要求必须填写备注 |
| `BAD_ACTION` | 判定动作不是 pass/fail/rework/resume | 未知判定动作 |
| `FINAL_MISSING` | 无 final 事件 | 会话未正常结束 |
| `DSH_NOT_AVAILABLE` | DSH 未装/未运行 | 请先启动 DeepSeek Harness |

---

## 10. UI 规格

### 10.1 三视图 + 一抽屉

> **v1.4.1 起导航为四选项卡**（`需求池 / 工单 / 工艺路线 / 角色`，链接式切换，顺序与命名固定），详见 [task/v1.4.1.md](../../task/v1.4.1.md)。本节的"视图"仍成立，只是被 tab 串成一个入口：`/traveler?tab=pool|run|routes|roles[&ticket=TNNN]`。工单详情从独立页改为**内联**（`?tab=run&ticket=T001`），`/traveler/ticket/<id>` 保留可直连。会话全文仍是下一层独立页。

| 视图 | 路由 | 职责 |
|---|---|---|
| 需求池 | `/traveler`（默认 `?tab=pool`） | 记需求、选路线、进确认页 |
| 工单列表 | `?tab=run` | 按状态筛选（运行中/待开工/暂停/已收口/全部） |
| 工单执行 | `?tab=run&ticket=<id>`（兼容 `/traveler/ticket/<id>`） | 看路线、看当前子对话、看会话树 |
| 路线模板 | `?tab=routes`（兼容 `/traveler/routes`） | 只读 yaml + 校验状态 |
| 角色 | `?tab=roles`（兼容 `/traveler/roles`） | 角色列表 + `prompt` 编辑（§10.5） |
| 会话全文 | 抽屉/`/traveler/chat/<id>` | 分页看任意会话的完整事件 |

### 10.2 工单执行页（线框）

```
┌───────────────────────────────────────────────────────────────────────────┐
│ T001 · 修复登录超时   bugfix@v3   执行中   ⏱ 12:34   tokens 8.4k          │
├────────────────┬──────────────────────────────────────┬───────────────────┤
│ 工艺路线        │ 当前会话 cs004 · 制作 · 开发方 [全文]│ 会话树            │
│ ● 提出 ✓       │  主 ▸ 把「制作」交给开发方           │ ▾ 主对话 cs001    │
│ ● 制作 ◀进行中 │  子 ▸ 我先读卡与路线…                │    ├ 派 制作       │
│ │ 开发方 ③轮   │       读 dispatch.py:159-188         │    ├ 判 ✗ fail    │
│ ○ 自检         │       改 _finalize_card〔展开 3 处〕  │    └ 退 → 制作    │
│ ○ 专检         │       跑 pytest → 12 passed           │ ▾ ① 提出 ✓ cs002  │
│ ○ 收口         │ ─────────────────────────────────────│    ✓ pass         │
│ [跳过] [退回]  │  [正在输出…]                         │ ▾ ② 制作 ✗ cs004  │
│                │                                       │    ✗ fail→制作    │
│                │                                       │ ▸ ③ 制作 进行中   │
└────────────────┴──────────────────────────────────────┴───────────────────┘
```

### 10.3 交互规则（**必须写进实现，避免各做各的**）

| # | 规则 |
|---|---|
| U1 | 主对话**不进正文区**：正文区永远只显示"当前选中的子会话"；主对话在树上可展开，内容为调度记录 |
| U2 | 会话树用**缩进 + CSS 竖线**（`<ul><li>::before`），**不上 SVG**（C2） |
| U3 | 同一工序多轮必须**并列 ①②③**，禁止合并或覆盖（对应 A8） |
| U4 | 每个子会话节点必须显示 verdict 徽标：`✓ pass` / `✗ fail → 制作` / `↻ rework` / `⏸ need_human` |
| U5 | `thinking` 默认折叠；`tool_call`/`tool_result` 折叠成一行（工具名 + 状态），可展开 |
| U6 | 未知事件类型显示 `[未知事件 type]` 占位，**不得抛错白屏**（A9） |
| U7 | 长文本用 `<details>`，全文分页加载（尾部 50 条/页） |
| U8 | 路线图节点显示轮次徽标（`②`）与"当前"呼吸点；**呼吸点仅在 `chat.status=running` 时出现** |
| U9 | 工单头显示 `tokens` 与耗时（来自 chat 聚合），让人对成本有体感 |
| U10 | 状态色沿用 `--wk-*` token（C4：先在 `themes.css` 全局化） |
| U11 | **「免除」按钮必须弹窗填理由**，空理由前端拦截 + 后端 `SKIP_REASON_REQUIRED`；已签署的工序不显示该按钮（Q6） |
| U12 | 门禁被否决时（`GATE_OVERRIDDEN`），在对应工序上显示「门禁未过」徽标与模型原话，避免"模型说通过、实际没过"被埋没 |

### 10.4 确认执行页（D11，必须有）

必须在生成工单前呈现，且用户可取消：

```
需求 RQ001 · 修复登录超时
路线 bugfix@v3（5 道工序）
  提出(提出方) → 制作(开发方) → 自检(开发方) → 专检(专检方) → 收口(system)
目标仓库 D:/repo/x    ← 会话将归属此目录，创建后不可更改
预计 5 次子会话（串行）· 1 个主会话 · 不可中途并行
                                        [ 取消 ]  [ 开始执行 ]
```

### 10.5 角色管理页 `/traveler/roles`（v1.4.0 第 1 轮漏做，补做）

**为什么必须有这一页**：角色是 yaml 文件、提示词在 `prompt` 字段——如果只有一个 API，用户根本不知道该改哪个文件（这就是 v1.4.0 第 1 轮退回的直接原因）。

```
┌──────────────────────────────────────────────────────────────────────────┐
│ 角色（4）                                              [+ 新建角色]        │
├────────────────┬─────────────────────────────────────────────────────────┤
│ ▸ proposer     │  id      developer                                      │
│   提出方       │  名称    [开发方                    ]                    │
│ ▸ developer ◀  │  提示词（注入每次子会话开头）                              │
│   开发方       │  ┌───────────────────────────────────────────────────┐  │
│ ▸ inspector    │  │你是「开发方」（developer），随工单的执行者。         │  │
│   专检方       │  │职责是把「制作 / 自检」两道工序干到判据满足。         │  │
│ ▸ system       │  │工作方法：…                                        │  │
│   系统         │  └───────────────────────────────────────────────────┘  │
│                │  can_read / can_write / forbidden / skills_allowed       │
│                │  （只注入 prompt，不做文件沙箱 —— §13）                  │
│                │                          [ 取消 ]  [ 保存 ]            │
└────────────────┴─────────────────────────────────────────────────────────┘
```

**实现要点（必须遵守，否则功能等于没做）**

| # | 规则 |
|---|---|
| **R1** | 左列表 + 右编辑器两栏；保存走既有 `PUT /api/traveler/roles/<id>`，**禁止**新增写文件逻辑 |
| **R2** | **必须解决 seed 播种覆盖**：`bootstrap._seed_smart_sync()` 用 `filecmp` 比对，内容不同就用 seed 覆盖用户目录 → 用户在页面上改的提示词会被下次启动还原。修法（任选其一，推荐 a）：<br>**a.** 播种改为"三方比对"：`seed_manifest.json` 记录每个文件"上次同步后的用户文件 hash"；启动时若用户文件 hash 与记录一致（用户没改）→ 允许 seed 覆盖；若不一致（用户改过）→ **跳过覆盖**并在启动日志提示"`roles/developer.yaml` 已被用户修改，保留用户版本"<br>**b.** 保存角色时**同时写 seed 副本**（要求 seed 目录可写，安装版也成立）<br>**c.** 角色目录改为"只在不存在时初始化"，放弃内置角色的随版本升级 |
| **R3** | 新建角色：id 必填且匹配 `^[A-Za-z0-9_-]+$`，重名拒绝（`ROLE_EXISTS`）；新建后提示"记得在路线里 `role: <id>` 引用" |
| **R4** | 编辑器下方实时校验：`prompt` 为空 → 保存按钮禁用（`ROLE_PROMPT_REQUIRED`） |
| **R5** | 页面上标注一行帮助文字：**"角色不是权限系统，`can_read/can_write` 只写进提示词"**（§13） |
| **R6** | 入口：需求池页顶部、路线模板页顶部各加一个「角色」链接 |
| **R7** | 删除角色：本版**不做**（路线可能引用它）；只允许改名/改提示词 |

**验收**：见 v1.4.0 §5 **A19**（含"重启后仍是新内容"一项，正是为了逼出 R2 的修法）。

> **实现状态（2026-10-27 第 2 轮验收通过）**：R2 采用**方案 a** —— `bootstrap._seed_smart_sync(..., protect_user_edits=True)` + `.seed_manifest.json` 哈希清单，**生产启动路径已带该开关**（`bootstrap.py:141-145`）。逻辑：清单无记录 → 保留用户文件；hash 不符 → 跳过覆盖并打印「已被用户修改，保留用户版本」；hash 一致 → 才允许 seed 升级。页面 `roles.html`，路由 `/traveler/roles`。

### 10.6 待人工判定（v1.4.2 补；need_human 的下半句）

§7.3 只定义了「`need_human` → 工单 `paused`，等人点继续/退回」，**没定义"人怎么把这个结论写回去"**，导致真实运行时停在那一步无路可走（v1.4.2 §1 问题 1）。本节的补法：

| 动作 | 写入 | 去向 |
|---|---|---|
| 通过 | `kind=sign, role=human, by=manual` | `on.pass` |
| 退回 | `kind=fail\|rework, by=manual, reason=…`（reason 必填） | 指定 `target`；缺省 `on.fail` |
| 补充要求继续 | **不写 verdict**，起新 chat，`note` 注入 prompt | 停留在当前工序 |

三条硬规则：
1. **人工 `pass` 不再经门禁复核** —— `need_human` 的语义就是"必须有人负责"；门禁优先（§8.3 第 0 步）只作用于自动判定。
2. **签名追加，不清除既有签名**（与 §7.3「退回不得擦除原签署」一致）。
3. **可判定条件由后端判定**（`paused` 且最新 verdict 为 `need_human`），前端不自行推算；其他来源的 `paused`（如进程中断）不得显示判定三按钮。

> 详细需求与验收见 [task/v1.4.2.md](../../task/v1.4.2.md) R1.1–R1.5 / A1–A5。

---

## 11. 打印规格

- A4、独立模板（不继承 `base.html`）、无按钮、线型全实线
- 内容：工单头（id/需求/路线@版本/仓库/起止）+ 工序签表（**工序/角色/类型/状态/签核人/时间/工时/备注**）+ 每步 verdict 摘要与证据 + 跳转记录 + 会话编号对照
- 页脚：生成时间 / 生成者 / 工单版本 / 路线版本

---

## 12. 迁移方案（v1.3.0 → v1.4.0）

| 步骤 | 动作 |
|---|---|
| 1 | 扫 `cards/TNNN.md`；跳过已有 `migrated_to` 的 |
| 2 | 生成 `demands/RQNNN.md`：`title` ← card.title，正文 ← card.body，`status=scheduled` |
| 3 | 生成 `tickets/TNNN.md`：`demand=RQNNN`、`route/route_version/workspace` 原样、工序签按 v1.3.0 §11 R4.1 的事件格式转换 |
| 4 | 旧卡追加 `migrated_to: RQNNN`（幂等标记）；文件保留不删 |
| 5 | `traveler_run` 中 `running` 置 `interrupted` |
| 6 | 打印「迁移报告」：成功/跳过/失败计数 + 失败清单 |

**幂等判据**：连跑两次，第二次 `新增=0`（对应 A14）。

---

## 13. 角色约束的落地方式（**不是安全边界**）

`can_read / can_write / forbidden` 只做两件事：

1. 注入 prompt 文本（"你只能写 `<workspace>/**`"）
2. 事后校验（可选）：扫描该步 `tool_call` 的路径参数，越界则在 ticket 上标 `role_violation` 警示

**不做**：文件系统沙箱、进程隔离、权限系统。理由：单人本机、agent 本就以用户身份运行，做沙箱是假安全且成本高。文档必须写明这点，避免后续按"权限系统"去实现。

---

## 14. 配置项

> **核对于 2026-10-27（v1.4.2 已提交代码）**：下表原为设计意图，实测**只有 2 项有常量、3 项未落地**。实现状态列即为现状，勿按"默认值"假设可配。

| 键 | 设计默认 | 说明 | 实现状态 |
|---|---|---|---|
| `TRAVELER_PATH` | `~/.personllmwiki/traveler` | 角色/路线/需求/工单根目录 | ✅ `src/config.py::TRAVELER_PATH`（v1.5.0 起改 `~/.traveler/`） |
| `DSH_PROFILE` | `headless` | 固定（C9） | ⚠️ **未落地为配置**：profile 名直接写在 `dsh_bridge` 的调用参数里（`--profile headless`），代码中无 `DSH_PROFILE` 符号 |
| `STEP_TIMEOUT_S` | 900 | 单步超时 | ⚠️ **未落地**：单步超时由 `dsh_bridge` 自身的调用超时控制；门禁命令超时另为硬编码 600s（`transition._run_shell`） |
| `MAX_STEPS_PER_TICKET` | 20 | 防跑飞（含退回重做计数） | ⚠️ **模块常量**：`dispatch.py:30 MAX_STEPS_PER_TICKET = 20`，不是 `config` 项 |
| `EVENT_MAX_BYTES` | 8192 | 单事件单字符串截断阈值 | ⚠️ **模块常量**：`session_driver.py:20 EVENT_MAX_BYTES = 8192` |
| `CHAT_PAGE_SIZE` | 50 | 全文分页 | ⚠️ **未落地**：分页在前端（`chat_log.html` 的 `loadOlder`）按默认值翻页，无配置项 |

**结论**：这本版**不做配置化**（3 个键留作 v1.5.0 独立化时统一进 `traveler-svc/config.py`）。当前只有 `TRAVELER_PATH` 真正可配；其余按常量理解。

---

## 15. 容量与性能估算（用于判断是否需要索引）

| 项 | 估算 | 结论 |
|---|---|---|
| 工单 | < 500/年 | 扫目录足够 |
| 需求 | < 1000 | 同上 |
| 每工单 chat | 5–15（含重做） | 表查询足够 |
| 每 chat 事件 | 10–300 | 按 `(chat_id,seq)` 主键分页 |
| 事件体积 | 2 轮 ≈ 28 KB（实测）；估 100 轮 ≈ 1.5 MB | 单工单 < 20 MB 可接受；超 50 MB 需归档（后续版本） |

---

## 16. PRD ↔ 验收映射

| PRD 条目 | 对应验收 |
|---|---|
| §3.1 真源划分、§6.3 五态 | A14（迁移）、A7（退回不擦签署） |
| §5 DDL | A2、A14 |
| §6.1 状态机 | A2、A3、A16 |
| §6.2 会话状态 | A5、A16 |
| §7.3 跳转 | A7、A15 |
| §8.1 命令、§8.2 映射 | A4、A5、A12 |
| §8.3 verdict 判定与提取 | A7、A11、A17 |
| §8.4 prompt 组装 | A1 |
| §9 API、§9.1 错误码 | A2、A3、A10、A15、A18 |
| §10.3 U3/U6 | A8、A9 |
| §10.3 U11 免除必填理由 | A18 |
| §10.4 确认页 | A3 |
| §10.5 角色管理页 | **A19**（含"重启后仍是新内容" → 逼出 §10.5 R2 的播种修法） |
| §11 打印 | A13 |
| §12 迁移 | A14 |
| §13 角色不是边界 | （无强制判据，注释说明即可） |

---

## 17. 已定问题（6 条 · 2026-10-27 拍板）

**规则**：以下 6 条视为已定；实现中若发现冲突，按 `task/README.md`「新增 D 编号并注明推翻哪条」处理，**不得静默改**。

| # | 问题 | 结论 | 依据 | 落到哪 |
|---|---|---|---|---|
| **Q1** | verdict 由谁判定 | **门禁优先 + 模型初判**：有可运行门禁（`pytest` / `command:`）的工序由系统判定 pass/fail，模型只写 summary/evidence；两者相反时**门禁生效**（`GATE_OVERRIDDEN`）；无门禁的工序由模型自评 | "自己给自己发证"正是 D12 要防的；专检的可信度必须来自外部证据 | §8.3 第 0 步、§7.3、§10.3 U12；需求侧见 v1.4.0 D6 增补 + A17 |
| **Q2** | 重做是否续旧会话 | **一律新建 chat**，旧 chat 保留可查 | 旧会话含失败路径与错误上下文，续上等于把错误喂回重做 | §7.4、v1.4.0 R2.8 |
| **Q3** | 主对话是否产出实质内容 | **只调度**：只记派发与收回，不产出正文；收口内容由路线最后一道 `system` 工序写 | 省一次大调用；职责单一，也避免主对话越权改结论 | §7.1、v1.4.0 R2.2 |
| **Q4** | 需求是否需要 project 维度 | **保留** `project` 字段 | 成本≈0；将来多项目不必改表改接口 | §3.3 |
| **Q5** | 取消工单的会话如何处置 | **保留可查**，不删不藏；工单 `cancelled`，其 chat 置 `interrupted` | 审计要能回答"当时到底发生了什么" | §6.1、§7.4 |
| **Q6** | 「免除（skip）」由谁触发 | **人在界面点 + 必填理由**；已签署工序不可免除；模型不得自行 skip | 免除是责任判断，不能让模型给自己免检 | §9 `.../skip`、§9.1、§10.3 U11、v1.4.0 D15 |

**留给后续版本**（本版明确不做，防范围蔓延）：会话归档策略、跨工单依赖、并行工序、需求池批量操作、路线图形化编辑。

---

## 18. 术语表

| 术语 | 含义 |
|---|---|
| 需求（demand） | 要做什么，不含流程 |
| 工艺路线（route） | 工序序列 + 每步角色/门槛/去向 |
| 工序（step） | 一道动作；类型 ∈ {开卡,制作,自检,检验,评审,收口,巡检} |
| 工单（ticket） | 需求 × 路线的一次执行实例 |
| 主对话（root chat） | 调度者；`parent_id=NULL` |
| 子对话（sub chat） | 某道工序的一次执行；有独立 `dsh_session_id` |
| verdict | 子对话产出的结构化结论 |
| 工序签 | 工单文件里的一次签署/失败/退回记录 |
| transition | 由 verdict 触发的跳转记录 |
