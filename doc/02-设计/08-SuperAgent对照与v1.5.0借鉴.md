# 08 · DeepSeek Super-agent 对照与 v1.5.0 借鉴

| 项 | 值 |
|---|---|
| 日期 | 2026-10-27 |
| 对象 | [deepseek-ai/dsh-superagent-prototype](https://github.com/deepseek-ai/dsh-superagent-prototype)（MIT，0.1.0，2026-10-31 公开） |
| 性质 | **DSH 插件包（bundle）**，README 自述"研究原型，非官方产品，代码大量由 coding agent 写，可能有 bug" |
| 材料 | 仓库 `docs/000–008`（本文按 001 领域 / 003 执行 / 005 面板 / 007 架构 / 008 cookbook 原文核对） |
| 目的 | 判断哪些设计可以落进我们的 **v1.5.0（独立系统 + MCP 工具面）**，哪些不抄 |
| 结论 | **抄调度与状态语义，不抄 Source/Policy/PR 那套；domain 保持我们自己的工艺路线** |

---

## 0. 两处事实纠正

| 说法 | 实际 |
|---|---|
| 二手文章称有"外部 Watchdog 会话巡检实质进展" | **原型未实现**：`docs/*.md` 全文 grep `watchdog` **0 命中**。README 已声明"文章中有些设计是未来方向、不在原型里" |
| 文中"Router / Worker 双层" | 属实，但代码与文档术语是 **Main Session（`orchestrator`）/ Executor Session（`worker`）**（001 词汇表） |

另外它要求 **DSH ≥ 0.2.1-rc.3**；我们本机是 **0.2.0-rc.2**（`~/.dsh/profiles/web/package.json` 钉的 4 个包）。

---

## 1. 它的领域模型（一句话版）

```
Source ──Trigger──▶ Thread ──┬──▶ Eval(准入 Gate + 模型 Assessment) ──▶ Decision ──▶ Mandate ──▶ Ticket
                             └──▶ Subscription fan-out ──────────────────────────────────▶ Ticket（带上下文，不经 Eval）
Ticket ──Assignment──▶ Executor Session(worker-<id>) + 目录      Ticket ──Channel──▶ Source
```

- **Trigger**：不可变事件，幂等单元（收两次只建一张工单）
- **Thread**：时间序；同一 Thread 上**同时只跑一个 Eval**
- **Eval**：两层——确定性 **Gate**（谁能提需求、强度）+ 模型 **Assessment**；输出四值 `accept / stop / ignore / unavailable`
- **Mandate**：接单授予的授权（策略版本、范围、强度、匹配规则、发件人身份）；**不可变**，扩范围要新工单；**只有人能停**，策略失效才会吊销
- **Ticket**：授权的工作单元，`open → ended`，人再发言可恢复
- **Assignment**：工单↔执行器实例的绑定，`pending → running → ended`，**与 Ticket 状态正交**
- **Subscription**：Ticket ↔ Thread 多对多，**扇出 = 订阅直通**（人后续发言直接到执行器，不走 Eval）
- **Attention**：挂在工单上的"待人工决定"，**结构化字段**（明确拒绝从自由文本推断）
- **Report**：执行器上报 `progress / waiting / ready / blocked / failed / dropped`
- **Stage**：7 个"在等谁"的阶段（`src/core/stage.ts`，first-match-wins）

---

## 2. 逐项对照（我们 v1.4.x 现状 vs 它）

| 维度 | 它 | 我们 | 差距判定 |
|---|---|---|---|
| 分层 | Main Session（调度、轻模型、可不配执行工具）/ Executor（隔离、全工具、不直接对外说话） | 主对话（只调度，v1.4.0 Q3 已定）/ 子对话（每工序一 chat） | **同构，无差距** |
| 工单状态 | 7 阶段，按"**在等谁**"分类，由 `stage.ts` 单一函数推导 | `STATUS_LABEL` 五值 + `awaiting_human` 特判，散在模板里 | **有差距**（v1.4.2 那个"显示已暂停但不知在等谁"就是它） |
| 待人工 | `Attention{question, options, since}`，结构化；Report 有 `waiting` | v1.4.2 `awaiting_human{step, chat_id, verdict, since}`，但来自裁决 JSON | 接近，需补 `question/options` |
| 执行状态 | Report 六态，与 Ticket 状态正交 | `chat.status` 五态 + `verdict` 四值，且 `ticket.status` 跟着 chat 走 | **有差距** |
| 后续消息 | Subscription 扇出：人发言直达执行器，不重评 | 子会话一次性，"跑到一半想补一句"无处可去 | **缺** |
| 目录准备 | `prepare command`（典型 `git worktree`），10 分钟超时，失败即 fail，retry 重跑 | 用户手填绝对路径并锁定（v1.4.0 D9） | **可升级** |
| 并发 | 上限 N + **给人留 1 个额外 slot**；后台工作（shell/subagent）继续占 slot，30 分钟后杀 shell job | 严格串行，人的操作也排队 | 差异明显（但我们单机可简化） |
| 可靠性 | "存储先行"：决策/投递/回复先落库再执行，重试 2s→倍增→1min，同 kind 保序 | 同步写；进程崩在中间就丢 | **缺** |
| 原因表达 | `reason: Reason[]`（`code + values`），面板本地化 `reason.<code>` | 自由文本 evidence | 可借鉴（利于统计"哪条最常被退回"） |
| 策略变更 | 策略版本钉在 Mandate；变更**不撤销授权**，只投递给在手工单；跑着的 Eval 作废 | `route@version` 钉在工单上，但"路线改了怎么办"没定义 | **需求缺口** |
| 面板 | 6 tab（Overview/Source/Trigger/Eval/Execution/Settings）+ 7 条原则 | 4 tab（需求池/工单/工艺路线/角色） | 术语不同层，原则可抄 |

---

## 3. 可落进 v1.5.0 的 12 条

### P0（决定架构，必须先定）

**#1 工单状态改为"在等谁"的 5–7 阶段，由单一函数推导**
- 它：`ticketStage()` 从「最新 Report + 有无 Assignment + 有无 Attention」算出阶段，first-match-wins；面板直接显示 `Awaiting answer` 这类**给人看**的标签。
- 我们：`STATUS_LABEL` 与 `awaiting_human` 两套逻辑并存，模板各写各的。
- 落法：新增 `traveler_stage.py`，`stage(ticket) -> {person_delivery, person_answer, person_review, person_blocked, queued, idle, working}`；**UI 只渲染 stage，不再渲染 `ticket.status`**。
- 验收：造 8 种组合（待人工 / 投递失败 / 就绪待审 / 阻塞 / 排队 / 空闲 / 运行 / 已收口）→ 每个 stage 只对应一个标签，且**计数等于列表长度**（照它面板原则 5）。

**#2 Ticket 状态与执行状态解耦（不再"跟着会话走"）**
- 它把 `Ticket state that follows the DSH Session` 明确列为**拒绝概念**；Assignment 独立 `pending/running/ended`。
- 我们：`ticket.status=running` 基本等于"有 chat 在跑"，v1.4.2 又靠 `awaiting_human` 打补丁。
- 落法：`chat` 表加 `kind`（assignment）语义不变，但 `ticket.status` **改为只由 `stage()` 推导，禁止直接写**；`last_report` 落一个新字段。

**#3 Attention 必须结构化，不许从文本推断**
- 它：Report 带结构化 question；明确拒绝"从自由文本推断在等人"。
- 我们：`need_human` 是从 final 的 ```json 块解析的（`VERDICT_UNPARSABLE` 就是这条链的裂缝）。
- 落法：`ask_human(question, options[])` 升为一等动作（MCP 工具 `traveler_ask_human`）；`awaiting_human` 扩展为 `{step, question, options, chat_id, since}`。判定"能恢复"的条件改为 `stage == person_answer`。
- 验收：**造一个"final 里没有 json 块但调了 ask_human"的会话** → 工单必须进 `person_answer`，而不是被当成 `VERDICT_UNPARSABLE` 记 fail。

**#4 订阅扇出：人能"续话"到正在跑的工序**
- 它：`Subscription` 扇出，人的消息直达执行器、**不经 Eval**；`person` 的消息不重评。
- 我们：子会话一次性，跑到一半想补要求只能等它跑完。
- 落法：`ticket_subscription(ticket_id, chat_id, thread_key)` + `POST /api/traveler/tickets/<id>/message`：若该工序有 `running` chat → 投递（写 event + 续 session），否则走既有 decide/resume。
- 验收：**工序运行中投一句话** → 进同一个 `dsh_session_id`（不是新 chat）；工单状态不变；该消息在会话全文可见并带 `by=manual`。

**#5 存储先行（stored work first）**
- 它：决策/投递/回复**先落库再执行**，失败按 2s→倍增→1min 重试，同 kind 保序。
- 我们：同步写文件，崩在中间就丢。
- 落法：`traveler_job(id, kind, payload, state, attempts, next_at)`；派发、投递、回复都入队；后台线程消费；`kind` 内保序。
- 验收：**投递时把 DSH 杀掉** → 重启后 job 自动重试，工单最终状态与"没被杀"时一致；同一 kind 的两条不换序。

### P1（显著改善，可与 P0 同批）

**#6 prepare command 替代手填 workspace**
- 它：Ticket 目录由 `prepare`（典型 `git worktree`）生成，10 分钟超时，失败即 fail 并可重跑。
- 我们：`workspace` 手填绝对路径、创建后锁定（D9）；同仓库两张工单会互相踩。
- 落法：路线加 `prepare: "git worktree add <dir> <ref>"`；`workspace` 降为 `execution_root`；目录名用 `TNNN` 短名派生。
- 验收：**同一仓库连开两张工单** → 落在两个独立 worktree，互不污染；prepare 失败 → 工单进 `person_blocked` 且记录输出。

**#7 人优先的并发例外**
- 它：并发上限外**留 1 个 slot 给人**，"新工作不能阻止人继续已有工单"。
- 我们：严格串行，人的点击也排队。
- 落法：`MAX_CONCURRENT_CHATS=1` + `human_slot=1`（人工 decide/message 可用额外 slot）。
- 验收：**一张工单在跑时，另一张的"人工判定"仍能立即执行**；自动派发仍排队。

**#8 reason 结构化**
- 它：`reason: Reason[] = {code, values, triggerId?}`，面板用 `reason.<code>` 本地化。
- 我们：自由文本。
- 落法：签名与 `transition` 加 `reasons: [{code}]`，保留自由文本作 `note`。
- 验收：跑 10 次退回后，能按 `code` 聚合出"最常被退回的原因"，不靠关键词匹配。

**#9 阶段/术语单点定义 + 面板 7 原则**
- 它 `005-panel` 的 7 条原则：只回答三个问题、定义可核验且互斥全覆盖、一个概念只出现一处、用领域词不用内部码、**计数等于列表长度**、**安静优先**（健康态不占地方）、每块一个保存栏。
- 我们：v1.4.2 刚修完"状态刷屏"，正好把 7 条写成 UI 评审清单。
- 落法：进 `v1.5.0` 的 UI 约束（C 系列），评审时逐条过。

### P2（可选/靠后）

**#10 后台工作占 slot + 时间上限分级**
- 它区分 shell job / subagent / turn，30 分钟杀 shell job 但放行 subagent；handoff 给人**立即释放 slot**。
- 我们：`STEP_TIMEOUT_S=900` 一刀切。
- 落法：先只做"handoff 立刻释放锁"，分级超时留待实测后再加。

**#11 路线版本变更语义**
- 它：策略版本钉在 Mandate；变更只**投递**给在手工单，不撤销授权；跑着的 Eval 作废。
- 我们：没定义。
- 落法：写进 PRD：`route_version` 变更后，**已开工单继续用旧版**，新工单用新版；已开工单若需换版 → 新建工单（不可热切）。

**#12 一条 Thread 允许多张活跃工单**
- 它把 `At most one live Ticket per Thread` 列为拒绝概念。
- 我们：`DEMAND_NOT_POOL` 限制一条需求只能有一张活跃工单。
- 结论：**暂不改**（我们靠它做幂等）；但把"为什么改不了"写进 PRD，免得以后误当成 bug。

---

## 4. 明确不抄

| 不抄 | 理由 |
|---|---|
| GitHub / Feishu Source 实现 | 我们的领域是工序，不是 issue/PR；我们的"Source"是人工点按钮 |
| Policy 的准入矩阵（allowed list、admission table、bot 名单） | 单人本机，没有"谁能提需求"的问题 |
| PR 合并判定与 auto-merge | 我们没有 PR 语义 |
| Engine / Pick / Effects / Runtime 的全套分层 | 它 70 KB 架构文档服务的是多源、多租户；我们 2,600 行规模用不上，只借 `stage` 与 `model` 两个概念 |
| 外部 Watchdog | **原型里没有**；要做是我们自己设计（可作为 v1.5.1） |
| `danger-full-access` 的默认姿态 | 我们 C12 已明确不做沙箱，但要显式声明并配专用账号，不能默认放权 |

---

## 5. 它踩过、我们正在踩的四个坑（原文列为"拒绝概念"）

| 它拒绝的 | 我们现在的做法 | 结论 |
|---|---|---|
| `Ticket state that follows the DSH Session` | `ticket.status` 跟随 chat | **要改**（#2） |
| `Inferring "waiting on a person" from a report's free text` | 解析 final 的 json 块 | **要改**（#3） |
| `At most one live Ticket per Thread` | `DEMAND_NOT_POOL` | 保留，写清理由（#12） |
| `Locking all of an Executor Session's tools when it fails or blocks` | 我们没做工具封锁 | **佐证 C12**：封锁会挡住人直接在会话里干活 |

---

## 6. 前置条件与风险

1. **DSH 版本**：它要 `0.2.1-rc.3+`，我们 `0.2.0-rc.2`。真要用它的代码/插件必须先升级，且回归 v1.4.0 三条地基（A4 续接、A5 伪造 id、A6 并发）。
2. **它的 domain 比我们浅**：没有角色、没有工序门槛、没有"结论决定去哪"。**我们不要迁就它的模型**；正确姿势是保留我们的工单/工艺路线，把它的**状态推导、报告、订阅、存储先行**搬过来当机制。
3. **别把它的面板当目标**：它 6 个 tab 是因为它有 Source/Trigger/Eval 三层要管；我们的 4 个 tab 对应的是另一套对象。借**原则**，别借**层级**。

---

## 7. 与 v1.5.0 的关系

v1.5.0 原本只做"独立化 + MCP 工具面"。读完这份材料，建议把 **#1/#2/#3/#5** 四条并入 v1.5.0 的 P1（因为它们决定表结构与接口，晚做就要改两次），**#4/#6/#7/#8/#9** 进 v1.5.0 P2，**#10/#11/#12** 留 v1.5.1。

### 7.1 落地状态（2026-11-02，v1.5.0 收版 + v1.5.1 P1 后更新）

实际分批以 [task/v1.5.0.md](../../task/v1.5.0.md) §11–§14 与 [task/v1.5.1.md](../../task/v1.5.1.md) §11 为准（v1.5.0：P1=独立化+拉起、P2=MCP 工具面、P3=四条机制+不变量、P4=收尾；v1.5.1：P1=计划可漂移、P2=对照实验、P3=定勾），上文"#4-#9 进 P2"的划分**作废**。逐条对照：

| 条 | 状态 | 落地情况 |
|---|---|---|
| #3 attention 结构化 | **P3 已落** | `stage()` 单一推导（8 个 stage，`closed` 先判）；attention 只由 `traveler_ask_human` 创建、只由 `decide` 解决；不变量违例另走 `kind=invariant` 的 attention 并落 `person_blocked` |
| #4 订阅续话 | **P4 已落** | `POST /api/traveler/tickets/<id>/message`：不新建 chat、复用同一 `dsh_session_id`，消息先落 user 事件再经 `reply(mode=message)` 作业**攒批**续跑 |
| #5 存储先行 job | **P3 已落** | `traveler_job`（dispatch/deliver/reply）+ 单线程消费者 + 同 kind 保序 + 2/4/8…60s 重试；重启 `requeue_running` 收口（A9） |
| #6 prepare/worktree | 未做 | workspace 仍手填 |
| #7 人优先并发例外 | 未做 | 仍严格串行 |
| #8 reason 结构化 | 未做 | 退回原因仍自由文本（签 `note`/`reason`）；`traveler_rejections` 只做签名/跳转合并与倒序 |
| #9 术语单点 + 面板 7 原则 | **P4 已落** | [`09-面板评审清单.md`](09-面板评审清单.md)：7 条原则逐条给检查方法；其中 3 条做成机检（计数=列表长度 / 安静优先 / 不用内部码），其余 4 条人工评审留问题 |
| #10–#12 | **v1.5.1 进行中** | P1 已交付「计划可漂移」：路线 v5（`plan`+`allowed`）、`traveler_propose`（follow/jump/insert，第 8 个 MCP 工具）、收口预检、计划/实际双线与离线回放；P2 对照实验由需求方自测，P3 按 R2.3 四条定勾 |

P2 顺带落了与本文相关的另一条：**结论不再从 final 文本解析**——`traveler_verdict` 由接口层
校验（独立检验角色、错误零写入）后经单一写入函数（`domain/verdicts.py`）落盘，
角色提示词同步拆分（正文/门槛不进 prompt，agent 用工具取上下文、交结论），
正是 §3 #3 指出的"`VERDICT_UNPARSABLE` 裂缝"的另一半补法。

另有一条不在原 12 条里、但在验收侧补上的：**A20 UI 行为冒烟**（`traveler-svc/tests/ui_smoke.py`，
Edge headless + CDP）——模板字符串断言证明不了"点了有没有反应"，从 v1.5.1 P1 起作为每批固定判据。

> 交叉引用：[07-需求池与对话调度 PRD](07-需求池与对话调度-PRD.md)（现状）、[task/v1.4.2.md](../../task/v1.4.2.md)（待人工判定闭环）
