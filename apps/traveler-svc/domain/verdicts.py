"""结论落盘的单一写入函数（v1.5.0 P2 · D11，§12.0）。

从 runtime/dispatch.py:499-515 抽出：签名追加 + 跳转推导 + 状态迁移，run 收尾
与 MCP `traveler_verdict` 共用本模块，**全仓只有这一处**会因「工序结论」改写
工单文件（人工判定 decide 也经 append_* 原语，不另起炉灶）。

注意：本模块只改内存中的 ticket dict；落盘统一由调用方 `store.save_ticket()`
一次完成（全有全无，「零写入」错误路径根本不走到这里）。
"""
import uuid
from datetime import datetime

from domain import transition


def now_ts():
    return datetime.now().strftime('%Y-%m-%dT%H:%M:%S')


def append_signature(ticket, step, role_id, kind, verdict, evidence, summary, chat_id):
    """向工单追加一条工序签（只追加，不擦除，A7）。"""
    sig = {
        'step': step,
        'role': role_id,
        'kind': kind,  # sign / fail / rework / need_human / skip / cancel
        'at': now_ts(),
        'by': role_id,
        'dur': None,
        'chat': chat_id,
        'verdict': verdict,
        'evidence': evidence or [],
        'note': summary or '',
    }
    ticket.setdefault('signatures', []).append(sig)


def append_transition(ticket, from_step, to_step, verdict, evidence, by, chat_id,
                      tid=None):
    """追加跳转记录（R2.4）。tid 为 v1.5.0 P2 新增可选字段，旧代码忽略。"""
    t = {
        'tid': tid,
        'from_step': from_step,
        'to_step': to_step,
        'verdict': verdict,
        'evidence': evidence or [],
        'by': by,
        'chat': chat_id,
        'at': now_ts(),
    }
    ticket.setdefault('transitions', []).append(t)


def append_manual_signature(ticket, step, kind, verdict, reason, chat_id):
    """追加一条人工签名（v1.4.2 R1.2）：by=manual、role=human，只追加不擦除。"""
    sig = {
        'step': step,
        'role': 'human',
        'kind': kind,  # sign / fail / rework
        'at': now_ts(),
        'by': 'manual',
        'dur': None,
        'chat': chat_id or '',
        'verdict': verdict,  # pass / fail / rework
        'evidence': [],
        'note': reason or '',
        'reason': reason or '',
    }
    ticket.setdefault('signatures', []).append(sig)


class InvariantViolated(Exception):
    """收口前不变量失败（D22）。属性 code/detail 与 attention 记录一致。

    抛出时调用方必须 save_ticket（attention 与 last_report 已写入内存工单，
    但不写 verified/finished_at）。
    """

    def __init__(self, code, detail):
        super().__init__('%s: %s' % (code, detail))
        self.code = code
        self.detail = detail


def append_invariant_attention(ticket, code, detail, step=''):
    """不变量违例的 attention（kind='invariant'，D22：交人判断而非执行出错）。

    幂等：同 code 的未决 invariant attention 已存在 → 复用，不重复追加
    （派发循环与解析兜底可能对同一次收口各拦一次）。
    """
    for att in ticket.get('attention', []) or []:
        if att.get('kind') == 'invariant' and att.get('code') == code \
                and not att.get('resolved_at'):
            return att
    att = {
        'id': 'att_%s' % uuid.uuid4().hex[:8],
        'step': step,
        'kind': 'invariant',
        'code': code,
        'question': '收口不变量违例 [%s]：%s' % (code, detail),
        'options': [],
        'asked_by': 'system',
        'asked_at': now_ts(),
        'resolved_by': None,
        'resolved_at': None,
    }
    ticket.setdefault('attention', []).append(att)
    return att


def apply_transition(ticket, action, target):
    """按跳转结论改写工单（PRD §6.1；D18：不再写 running/paused）。

    - done → verified + 清空 current_step + finished_at；
    - step → 只推进 current_step（status 由 stage 表达）；
    - pause/未知 → 不改状态字段，工单停在当前工序。
    """
    if action == 'done':
        ticket['status'] = 'verified'
        ticket['current_step'] = ''
        ticket['finished_at'] = datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
    elif action == 'step':
        ticket['current_step'] = target
    # pause / 其余：status 与 current_step 均不动（由 stage 推导"在等谁"）


def apply_verdict(ticket, step, verdict, evidence, summary, chat_id, route,
                  role_id):
    """单一写入函数（D11）：append 签名 + transition（带 tid）+ 推进 current_step。

    run 收尾（dispatch._execute_sub_session）与 MCP traveler_verdict 共用；
    调用方负责随后的唯一一次 store.save_ticket(ticket)。
    D22：action=='done' 之前先跑不变量；违例时不写签/跳转/verified，只写
    attention(kind='invariant') + last_report=failed 并抛 InvariantViolated。
    返回 {'action', 'target', 'tid', 'next_step'}。
    """
    action, target = transition.resolve_jump(step, verdict, route)
    if action == 'done':
        from domain import invariants
        violations = invariants.all_invariants(ticket, route)
        if violations:
            v = violations[0]
            append_invariant_attention(ticket, v['code'], v['detail'], step)
            ticket['last_report'] = {'report': 'failed', 'at': now_ts()}
            raise InvariantViolated(v['code'], v['detail'])

    kind = 'sign' if verdict == 'pass' else verdict
    append_signature(ticket, step, role_id, kind, verdict,
                     evidence, summary, chat_id)
    tid = 't%s' % uuid.uuid4().hex[:8]
    append_transition(ticket, step, target if action == 'step' else None,
                      verdict, evidence, role_id, chat_id, tid=tid)
    apply_transition(ticket, action, target)
    if action == 'done':
        # 收口成功：最新 report = ready（closed 优先级更高，仍留作审计）；
        # 顺带解决历史 invariant attention（违例已修复）
        ticket['last_report'] = {'report': 'ready', 'at': now_ts()}
        for att in ticket.get('attention', []):
            if att.get('kind') == 'invariant' and not att.get('resolved_at'):
                att['resolved_by'] = 'system'
                att['resolved_at'] = now_ts()
    return {'action': action, 'target': target, 'tid': tid,
            'next_step': target if action == 'step' else None}
