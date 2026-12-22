---
name: personllmwiki-memory
description: Recall and persist cross-session memories (user preferences / facts / decisions) via PersonLLMWiki memory tools. MANDATORY at session open (search_memory) and at session wind-down (收尾复盘). During a session persist inline on trigger. Use to guarantee no durable signal is lost across sessions.
version: 1.0.0
---

# PersonLLMWiki 记忆（记忆轨）

## 三段式铁律（每段都是必做，不是"酌情"）

1. **开场召回（会话开始必做）**：开聊前先调 `personllmwiki__search_memory` 召回与当前话题相关的历史偏好/事实/决策。涉及「用户习惯 / 上次怎么定的 / 之前聊过什么」时务必查，不要凭猜。
2. **过程中内联记（触发即记，不是随手记）**：用户表达出可跨会话复用的偏好/事实/决策时，当场 `personllmwiki__remember`。
3. **收尾复盘（会话收束必做）**：只要命中下方的任一「收束信号」，**立即进入收尾复盘，无需再判断"要不要记/要不要此时记"**。宁可多复一遍，不可漏记。

## 收束信号（命中任一 → 立即开始收尾复盘）

- 用户明确告别/收尾：「就这样」「好了」「结束」「先到这里」「拜拜」。
- 话题自然收束：当前任务/问题已解决，没有新的追问或待办跟进。
- 用户离开会话（长时间无响应）前最后一条消息是陈述/决策性结束语。
- 你收到「本会话将结束」的系统性信号（如在 goal 完成、上下文收敛、即将切换任务时）。
- 用户要求「记住 xxx」且该条已处理完，随后话题收束。

## 收尾复盘动作（按序执行）

1. **提取候选**：回顾本会话，列出「成型的、跨会话有用」的偏好/事实/决策候选，一条一句，宁缺毋滥（跳过一次性问答、闲聊、未确认的临时情绪）。
2. **逐条查重**：对每条先 `personllmwiki__search_memory` 确认无近似条目；命中则跳过。
3. **写入**：
   - 优先走**批量沉降通道**：若 DSH 侧/PLW 提供的批量记忆工具可用（如 `settle_memory`，接收 `[{body, kind, source}]`），把去重后的候选一次性提交（它内部再查重、写 `status=auto`、带 `source`），比逐条 `remember` 更稳、更省。
   - 否则逐条 `personllmwiki__remember`（body/kind，decision 尽量带 basis）。
4. **核对**：确认写入都成功；有任何一条因查重被跳过的属预期，不强行覆盖已有记忆。

## 记忆分类（kind）

| kind | 含义 | 示例 |
|---|---|---|
| `preference` | 用户偏好/习惯/工作方式 | "用户习惯先看 TODO 再写代码" |
| `fact` | 客观事实 | "物料 10041601 已停产" |
| `decision` | 拍板/决策 | "文档库收敛为 4 目录 10 篇 + 数字前缀" |
| `other` | 其他备注 | 临时但值得留的 |

## 何时记（正例）

- 用户明说"我习惯… / 我喜欢… / 以后… / 记住这个 / 下次也这样"
- 明确拍板："就用 X / 决定 Y / 定了 Z / 从今往后…"
- 跨会话有用的客观事实（不是一次性问答）

## 何时不记（反例）

- 一次性问答、闲聊、临时情绪、用户随口一提但未确认的
- 与已有记忆重复（先 `search_memory` 查重）

## 铁律

- **一条只记一个点**，正文一句话说清；不要把整段对话粘进去。
- **记之前先查重**：`search_memory` 确认没有近似条目再写入。
- `decision` 尽量带决策依据（basis）和来源。
- `forget_memory` **不得**自动调用（撤回是用户的权力）。
- `search_memory` 只读，安全；`remember`/批量沉降是写入，**宁缺毋滥**，不确定就不记。
- **收尾复盘是必做项**：命中收束信号即执行，不得以"好像没啥可记的"跳过（即使为空，也应走一遍复盘流程确认）。
