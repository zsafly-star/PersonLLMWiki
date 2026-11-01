"""MCP 工具分组：状态驱动暴露（v1.5.0 P2 · R2.5/D15）。

分组只减少**暴露**，不减少**能力**：未暴露的工具始终可用元工具
traveler_invoke 调到；core 三件两种状态都在（§4.2 硬规则）。

状态源（P2 临时）：`p2_state(ticket)` —— 有未解决 attention →
person_answer；该工单有 running chat → working；否则 idle。
P3 落 stage() 时**只改这一个函数的取数**，签名与返回值保持不变。
"""
from domain import store
from runtime import session_driver

# 组定义（§12.5）；traveler_trace 留给后续版本，不在本批
CORE = ('traveler_status', 'traveler_context', 'traveler_attach')
RUN = ('traveler_verdict', 'traveler_ask_human', 'traveler_next_step')
INSPECT = ('traveler_rejections',)

ALL_TOOLS = tuple(CORE + RUN + INSPECT)


def p2_state(ticket):
    """P2 临时状态源：person_answer > working > idle。

    ticket 为 None（未绑定会话）返回 'unbound'，tools_for 据此返回全量。
    """
    if ticket is None:
        return 'unbound'
    if any(not a.get('resolved_at') for a in ticket.get('attention', [])):
        return 'person_answer'
    for chat in session_driver.list_ticket_chats(ticket.get('id', '')):
        if chat.get('status') == 'running':
            return 'working'
    return 'idle'


def tools_for(ticket):
    """该工单当前应暴露的工具名列表（顺序固定 core+run+inspect）。

    - 未绑定（ticket=None）→ 全部 7 个（A3/A13-反 判定口径）
    - person_answer → core + inspect（不出现 verdict/ask_human/next_step）
    - working / idle → core + run + inspect
    """
    state = p2_state(ticket)
    if state == 'unbound':
        return list(ALL_TOOLS)
    if state == 'person_answer':
        return list(CORE + INSPECT)
    return list(CORE + RUN + INSPECT)


def group_of(tool_name):
    """工具所属组名（core/run/inspect）；未知返回 None。"""
    if tool_name in CORE:
        return 'core'
    if tool_name in RUN:
        return 'run'
    if tool_name in INSPECT:
        return 'inspect'
    return None


def tools_in_group(group):
    """按组名取工具（元工具 traveler_tools 用）。"""
    return {'core': CORE, 'run': RUN, 'inspect': INSPECT}.get(group)
