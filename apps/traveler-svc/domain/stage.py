"""stage() 单一推导（v1.5.0 P3 · R3.1/D17）。

纯函数、只读：不读 DB、不写文件、不依赖 Flask（§13.10 第 1 条）。
UI / API / 打印 / MCP 分组 / awaiting_human 全取本函数，别处不许再写状态推导。

判定表（§13.1，自上而下首个命中，照抄不许自创顺序）：
  closed > person_delivery > person_answer > person_review > person_blocked
  > queued > idle > working

- 「最新 report」取 ticket['last_report']（dispatch 在链路停点写入），
  兼容 str 与 {'report','at'} 两种形态；
- chats 仅作 working 的兜底信号（有 running chat 即 working），不引入第二套推导。

P4（D28）：本模块不 import store（未决 attention 判定搬进来成为纯函数
unresolved_attention），store.awaiting_human 反向局部 import 委托——
方向 store→stage，本模块可独立演进。
"""
STAGE_LABELS = {
    'closed': '已收口',
    'person_delivery': '投递失败',
    'person_answer': '待人工判断',
    'person_review': '待验收',
    'person_blocked': '阻塞 · 失败',
    'queued': '排队中',
    'idle': '等待触发',
    'working': '执行中',
}

# closed 的两个终态标签（status 区分）
_CLOSED_LABELS = {'verified': '已收口', 'cancelled': '已取消'}

# 待人工/阻塞类的 stage 前缀（D23 分组口径）
PERSON_STAGES = ('person_delivery', 'person_answer', 'person_review',
                 'person_blocked')


def _report(ticket):
    """取 (report, at)；last_report 兼容 str / dict。"""
    lr = ticket.get('last_report') if ticket else None
    if isinstance(lr, dict):
        return (lr.get('report') or ''), (lr.get('at') or '')
    if isinstance(lr, str) and lr:
        return lr, ''
    return '', ''


def _assignment(ticket):
    a = ticket.get('assignment') if ticket else None
    return a if isinstance(a, dict) else {}


def unresolved_attention(ticket):
    """最早的未决 attention（invariant 类不算 person_answer，见 D22）。

    P4/D28：从 store.awaiting_human 搬来的纯判定，唯一口径；
    store 与 MCP tool_status 都取这里。
    """
    first = None
    for att in (ticket or {}).get('attention', []) or []:
        if att.get('resolved_at'):
            continue
        if att.get('kind') == 'invariant':
            continue
        if first is None or (att.get('asked_at') or '') < (first.get('asked_at') or ''):
            first = att
    return first


def _has_unresolved_invariant(ticket):
    return any(not a.get('resolved_at') and a.get('kind') == 'invariant'
               for a in (ticket or {}).get('attention', []) or [])


def _manual_sign_after(signatures, since):
    """since 之后是否有更新的 by=manual 签（person_blocked 的解除手势）。"""
    for s in signatures or []:
        if s.get('by') != 'manual':
            continue
        at = s.get('at') or ''
        if at and (not since or at > since):
            return True
    return False


def stage(ticket, chats=None, now=None):
    """推导工单 stage，返回 (code, label, since)。只读，不改入参。

    ticket: store.load_ticket 的 dict；chats: 该工单 chat 列表（可选，
    仅用于「仍有 running chat → working」的兜底）；now 预留。
    """
    if not ticket:
        return ('queued', STAGE_LABELS['queued'], '')
    created = ticket.get('created_at') or ''

    # 1. closed 必须最先判（§13.1 显式补充）
    status = ticket.get('status') or ''
    if status in ('verified', 'cancelled'):
        since = ticket.get('finished_at') or created
        return ('closed', _CLOSED_LABELS.get(status, status), since)

    # 2. person_delivery：最近一次 deliver job 失败且未清除（写入
    #    ticket['delivery_failed']，由 job 消费者维护/清除）
    df = ticket.get('delivery_failed')
    if isinstance(df, dict) and df:
        return ('person_delivery', STAGE_LABELS['person_delivery'],
                df.get('at') or created)

    # 3. person_answer：存在未解决 attention（invariant 类除外，D22 落 blocked）
    att = unresolved_attention(ticket)
    if att is not None:
        return ('person_answer', STAGE_LABELS['person_answer'],
                att.get('asked_at') or created)

    report, report_at = _report(ticket)
    sigs = ticket.get('signatures') or []

    # 4. person_review：最新 report == ready
    if report == 'ready':
        return ('person_review', STAGE_LABELS['person_review'],
                report_at or created)

    # 5. person_blocked：report ∈ {blocked,failed} 且其后无更新的 by=manual 签；
    #    未解决的 invariant attention 同样落这里（D22）
    if _has_unresolved_invariant(ticket):
        for a in ticket.get('attention', []) or []:
            if not a.get('resolved_at') and a.get('kind') == 'invariant':
                return ('person_blocked', STAGE_LABELS['person_blocked'],
                        a.get('asked_at') or created)
    if report in ('blocked', 'failed') and not _manual_sign_after(sigs, report_at):
        return ('person_blocked', STAGE_LABELS['person_blocked'],
                report_at or created)

    a = _assignment(ticket)
    astate = a.get('state') or ''

    # 6. queued：无 assignment 或 pending
    if not a or astate == 'pending':
        return ('queued', STAGE_LABELS['queued'],
                a.get('started_at') or created)

    # 7. idle：report == waiting 或 assignment 已结束
    if report == 'waiting' or astate == 'ended':
        since = a.get('ended_at') or report_at or created
        return ('idle', STAGE_LABELS['idle'], since)

    # 8. working：其余（assignment running；或兜底——仍有 running chat）
    if astate != 'running':
        for c in chats or []:
            if c.get('status') == 'running':
                return ('working', STAGE_LABELS['working'],
                        c.get('started_at') or a.get('started_at') or created)
        # 既非 running 也非 ended/pending 的脏值 → 按 queued 兜住
        return ('queued', STAGE_LABELS['queued'],
                a.get('started_at') or created)
    return ('working', STAGE_LABELS['working'],
            a.get('started_at') or created)


def stage_of(ticket, chats=None):
    """便捷封装：返回 (code, label, since, awaiting)——awaiting 供前端徽标。

    P4/D28：不再回调 store（避免互依），awaiting = 未决 attention 是否存在。
    """
    code, label, since = stage(ticket, chats=chats)
    return (code, label, since, unresolved_attention(ticket) is not None)
