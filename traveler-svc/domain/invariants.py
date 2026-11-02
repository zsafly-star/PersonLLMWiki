"""收口前不变量（v1.5.0 P3 · R3.5/D22）。纯函数，不依赖 Flask/HTTP。

四条检查（§13.5）：
- independent_check：存在 kind=sign 的检验类工序签名，且其 role ≠ 最近一道制作签的 role
- verdict_per_step：每个已签工序都带结构化结论（verdict 非空），无空签
- human_gate：所有 need_human 都对得上一条 resolved_at 非空的 attention
- traceable：current_step 的每次变化都有对应 transition（无凭空改）

调用点：verdicts.apply_verdict 在 action=='done' 之前强制（D22）。
"""
from domain import store


def _signs(ticket):
    return [s for s in (ticket or {}).get('signatures', []) or []
            if s.get('kind') == 'sign']


def check_independent_check(ticket, route):
    steps = (route or {}).get('steps', []) or []
    if not any(s.get('type') == '制作' for s in steps):
        return None  # 无制作工序的路线（如 patrol）豁免（D12 同口径）
    signs = _signs(ticket)
    check_ids = {s.get('id') for s in steps if s.get('type') in store.CHECK_TYPES}
    check_signs = [s for s in signs if s.get('step') in check_ids]
    if not check_signs:
        return {'code': 'independent_check',
                'detail': '缺少检验类工序的签署（独立检验不存在）'}
    make_ids = {s.get('id') for s in steps if s.get('type') == '制作'}
    make_signs = [s for s in signs if s.get('step') in make_ids]
    if not make_signs:
        return {'code': 'independent_check',
                'detail': '缺少制作类工序的签署，无法证明检验独立'}
    last_make = max(make_signs, key=lambda s: s.get('at') or '')
    last_check = max(check_signs, key=lambda s: s.get('at') or '')
    if last_check.get('role') == last_make.get('role'):
        return {'code': 'independent_check',
                'detail': '检验签角色 %s 与最近制作签角色相同，不满足独立检验'
                % last_check.get('role')}
    return None


def check_verdict_per_step(ticket, route=None):
    for s in (ticket or {}).get('signatures', []) or []:
        if s.get('kind') not in ('sign', 'fail', 'rework'):
            continue
        if not (s.get('verdict') or '').strip():
            return {'code': 'verdict_per_step',
                    'detail': '工序 %s 的签名缺少结构化结论（verdict 为空）'
                    % s.get('step')}
    return None


def check_human_gate(ticket, route=None):
    resolved_steps = {a.get('step') for a in (ticket or {}).get('attention', []) or []
                      if a.get('resolved_at')}
    for s in (ticket or {}).get('signatures', []) or []:
        if s.get('verdict') != 'need_human' and s.get('kind') != 'need_human':
            continue
        if s.get('step') not in resolved_steps:
            return {'code': 'human_gate',
                    'detail': '工序 %s 存在 need_human 但没有已解决的 attention'
                    % s.get('step')}
    return None


def check_traceable(ticket, route):
    steps = (route or {}).get('steps', []) or []
    cur = steps[0].get('id') if steps else ''
    transitions = sorted((ticket or {}).get('transitions', []) or [],
                         key=lambda t: t.get('at') or '')
    for t in transitions:
        if t.get('to_step'):
            cur = t['to_step']
    if (ticket or {}).get('current_step', '') != cur:
        return {'code': 'traceable',
                'detail': 'current_step=%r 与跳转记录推导的 %r 不一致'
                % (ticket.get('current_step'), cur)}
    return None


_CHECKS = (check_independent_check, check_verdict_per_step,
           check_human_gate, check_traceable)


def all_invariants(ticket, route):
    """跑全部检查，返回 [{code, detail}]（空列表 = 通过）。"""
    violations = []
    for fn in _CHECKS:
        v = fn(ticket, route)
        if v:
            violations.append(v)
    return violations
