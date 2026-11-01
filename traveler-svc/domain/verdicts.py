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


def apply_transition(ticket, action, target):
    """按跳转结论改写工单状态与当前工序（PRD §6.1）。"""
    if action == 'done':
        ticket['status'] = 'verified'
        ticket['current_step'] = ''
        ticket['finished_at'] = datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
    elif action == 'pause':
        ticket['status'] = 'paused'
        ticket['current_step'] = target or ticket.get('current_step', '')
    elif action == 'step':
        ticket['status'] = 'running'
        ticket['current_step'] = target
    else:
        ticket['status'] = 'paused'


def apply_verdict(ticket, step, verdict, evidence, summary, chat_id, route,
                  role_id):
    """单一写入函数（D11）：append 签名 + transition（带 tid）+ 推进 current_step。

    run 收尾（dispatch._execute_sub_session）与 MCP traveler_verdict 共用；
    调用方负责随后的唯一一次 store.save_ticket(ticket)。
    返回 {'action', 'target', 'tid', 'next_step'}。
    """
    kind = 'sign' if verdict == 'pass' else verdict
    append_signature(ticket, step, role_id, kind, verdict,
                     evidence, summary, chat_id)
    action, target = transition.resolve_jump(step, verdict, route)
    tid = 't%s' % uuid.uuid4().hex[:8]
    append_transition(ticket, step, target if action == 'step' else None,
                      verdict, evidence, role_id, chat_id, tid=tid)
    apply_transition(ticket, action, target)
    return {'action': action, 'target': target, 'tid': tid,
            'next_step': target if action == 'step' else None}
