"""MCP 工具分组：状态驱动暴露（v1.5.0 P2 · R2.5/D15；P3 · D23 换状态源；
v1.5.1 P1 · D11 增 traveler_propose 进 run 组，7 工具 → 8 工具）。

分组只减少**暴露**，不减少**能力**：未暴露的工具始终可用元工具
traveler_invoke 调到；core 三件两种状态都在（§4.2 硬规则）。

状态源（P3/D23）：`stage()`（domain/stage.py 单一推导）——
  person_*（delivery/answer/review/blocked）与 closed → core + inspect
  （不做结论、只看与登记）；queued / idle / working → core + run + inspect；
未绑定会话（ticket=None）→ 全部 8 个。
"""
from domain.stage import PERSON_STAGES, stage as calc_stage
from runtime import session_driver

# 组定义（§12.5）；traveler_trace 留给后续版本，不在本批
CORE = ('traveler_status', 'traveler_context', 'traveler_attach')
RUN = ('traveler_verdict', 'traveler_ask_human', 'traveler_next_step',
       'traveler_propose')
INSPECT = ('traveler_rejections',)

ALL_TOOLS = tuple(CORE + RUN + INSPECT)

# D23：这些 stage 下一律 core+inspect（不给 run 组）
_NO_RUN_STAGES = PERSON_STAGES + ('closed',)


def p2_state(ticket):
    """取工单 stage code（函数名沿用 P2，内部已换 stage() 单一推导）。

    ticket 为 None（未绑定会话）返回 'unbound'，tools_for 据此返回全量。
    """
    if ticket is None:
        return 'unbound'
    chats = session_driver.list_ticket_chats(ticket.get('id', ''))
    code, _label, _since = calc_stage(ticket, chats=chats)
    return code


def tools_for(ticket):
    """该工单当前应暴露的工具名列表（顺序固定 core+run+inspect）。

    - 未绑定（ticket=None）→ 全部 8 个（A3/A13-反 判定口径）
    - person_* / closed → core + inspect（不出现 verdict/ask_human/next_step/propose）
    - queued / idle / working → core + run + inspect
    """
    state = p2_state(ticket)
    if state == 'unbound':
        return list(ALL_TOOLS)
    if state in _NO_RUN_STAGES:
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
