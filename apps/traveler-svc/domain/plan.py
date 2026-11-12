"""计划漂移域逻辑（v1.5.1 P1 · R1.2/R1.3/R1.6，§11.2-§11.3）。

职责（单工单内的计划漂移，HTTP /api/traveler/tickets/<id>/propose 与
MCP traveler_propose 共用 propose()——「同一实现」口径）：
- propose()：裁决 follow / jump / insert，校验顺序按 §11.2 表定死；
  拒绝抛 ProposeRejected（零写入），follow 只读（D8），jump/insert 才落盘；
- plan_path() / actual_path()：计划线与实际线的单一取数函数（D12）——
  API、UI 模板与 tools/replay_ticket.py 离线回放（A6）都从这两个函数取数；
- 不变量预检（R1.3/A3）：目标为收口工序时提前跑 check_independent_check
  （invariants.py 只调用不修改，C2），让 agent 有机会先补检验再提请。

写入纪律（§11.2）：jump/insert 的落盘 = deviations[] 一条 + verdicts.
append_transition(verdict='deviate') 一条（复用唯一写跳转路径）+
current_step 推进 + root_chat 一条 plan_deviate 事件，随后唯一一次
store.save_ticket；错误路径根本走不到这里。
"""
import uuid

from domain import invariants, store, transition, verdicts

PROPOSE_ACTIONS = ('follow', 'jump', 'insert')
ROUTE_MODES = ('fixed', 'adaptive')
# D13/§6：每工单偏离上限 20 次，超限提示走 traveler_ask_human
DEVIATION_LIMIT = 20


class ProposeRejected(Exception):
    """propose 拒绝（零写入）。属性 code/message/detail 与拒绝码表一致。"""

    def __init__(self, code, message, detail=None):
        super().__init__('%s: %s' % (code, message))
        self.code = code
        self.message = message
        self.detail = detail


# ─── 计划线 / 实际线（D12：UI 与回放共用的单一取数） ────────

def plan_path(route):
    """计划线：v5 直取 plan；老路线归一化结果（load_route 已归一）。"""
    route = route or {}
    if route.get('plan'):
        return list(route['plan'])
    return [s.get('id') for s in route.get('steps', []) or []]


def actual_path(ticket, route):
    """实际线：从首道工序起，按 transitions（含 deviate）逐步重放。

    与 invariants.check_traceable 同口径（起点 = route.steps[0]，即建单时
    current_step 初值；重做导致的重复到达如实保留——这是"走过的路"）。
    """
    steps = (route or {}).get('steps', []) or []
    cur = steps[0].get('id') if steps else ''
    path = [cur] if cur else []
    for t in sorted((ticket or {}).get('transitions', []) or [],
                    key=lambda x: x.get('at') or ''):
        if t.get('to_step'):
            path.append(t['to_step'])
            cur = t['to_step']
    return path


def next_follow_step(ticket, route):
    """D9：follow 的语义 = plan 中第一道没有 pass/skip 签的工序。

    不引入游标字段——「第一道未签」天然可离线重放（A6）。
    """
    signed = {s.get('step') for s in (ticket or {}).get('signatures', []) or []
              if s.get('kind') in ('sign', 'skip')}
    for sid in plan_path(route):
        if sid not in signed:
            return sid
    return None


# ─── 偏离裁决（§11.2 校验顺序定死） ──────────────────────

def _role_of(route, step_id):
    """取工序角色 id（v3 role 优先，旧 actor 映射回退）；取不到给 'agent'。"""
    step_def = store.find_step(route, step_id)
    if not step_def:
        return 'agent'
    rid = (step_def.get('role') or '').strip() \
        or store.ACTOR_TO_ROLE_KEY.get(step_def.get('actor', ''), '')
    return rid or 'agent'


def _is_closing_step(route, target):
    """目标是否收口工序（type=收口，或 pass 直达 done 的等效收口）。"""
    step_def = store.find_step(route, target)
    if step_def is None:
        return False
    if step_def.get('type') == '收口':
        return True
    action, _t = transition.resolve_jump(target, 'pass', route)
    return action == 'done'


def propose(ticket, route, action, target='', reason=''):
    """裁决一次偏离提议并（jump/insert 时）落盘（§11.2）。

    校验顺序（顺序错 A1/A2/A3 会串）：
      1. route_mode == adaptive（NOT_ADAPTIVE）
      2. action ∈ {follow, jump, insert}（BAD_ACTION）
      3. reason 非空，follow 除外（REASON_REQUIRED）
      4. jump 目标 ∈ plan（TARGET_NOT_IN_PLAN）；insert 目标 ∈ allowed（TARGET_NOT_ALLOWED）
      5. 目标为收口 → 预检 independent_check（INVARIANT_PRECHECK，R1.3）
      6. deviations < 20（DEVIATION_LIMIT，D13）
      7. 写入（唯一一次 save_ticket）
    follow（D8/D9）只返回 next_step，不写任何东西。
    成功返回 {accepted: True, action, target, next_step, deviation_id?}。
    """
    # 1. 模式闸门（A1：fixed 工单一切提议都拒，先于其余校验）
    if ticket.get('route_mode') != 'adaptive':
        raise ProposeRejected(
            'NOT_ADAPTIVE',
            '工单 %s 是 fixed 模式（route_mode 建单锁定，C3），不接受计划偏离'
            % ticket.get('id'))
    # 2. 动作枚举
    action = (action or '').strip()
    if action not in PROPOSE_ACTIONS:
        raise ProposeRejected('BAD_ACTION',
                              'action 必须是 follow/jump/insert，收到 %r' % action)
    target = (target or '').strip()
    reason = (reason or '').strip()
    # 3. 理由必填（follow 除外，A4）
    if action != 'follow' and not reason:
        raise ProposeRejected('REASON_REQUIRED',
                              '%s 必须附偏离理由（会随事件落盘供审计）' % action)
    # follow：只读（D8），按 D9 口径返回下一道计划工序
    if action == 'follow':
        return {'accepted': True, 'action': 'follow', 'target': '',
                'next_step': next_follow_step(ticket, route)}
    # 4. 目标归属（A2）
    plan_ids = plan_path(route)
    allowed_ids = list((route or {}).get('allowed') or [])
    if action == 'jump' and target not in plan_ids:
        raise ProposeRejected(
            'TARGET_NOT_IN_PLAN',
            'jump 目标「%s」不在 plan（%s）里；插入计划外工艺请用 insert'
            % (target or '（空）', '→'.join(plan_ids)))
    if action == 'insert' and target not in allowed_ids:
        raise ProposeRejected(
            'TARGET_NOT_ALLOWED',
            'insert 目标「%s」不在 allowed（%s）里；工艺库只由人/评审扩充（C1）'
            % (target or '（空）', '、'.join(allowed_ids) or '空'))
    # 5. 收口预检（R1.3/A3）：提前发现、可自我纠正，别等收口那一刻才炸
    if _is_closing_step(route, target):
        v = invariants.check_independent_check(ticket, route)
        if v is not None:
            raise ProposeRejected(
                'INVARIANT_PRECHECK',
                '跳到收口前必须已有独立检验签', detail=v.get('detail'))
    # 6. 偏离上限（D13）
    if len(ticket.get('deviations') or []) >= DEVIATION_LIMIT:
        raise ProposeRejected(
            'DEVIATION_LIMIT',
            '偏离已达上限 %d 次；请改用 traveler_ask_human 提请人工裁决'
            % DEVIATION_LIMIT)

    # 7. 写入（全有全无：以下只有一次 save_ticket）
    frm = ticket.get('current_step') or ''
    dev = {
        'id': 'dv_%s' % uuid.uuid4().hex[:8],
        'action': action,
        'from': frm,
        'to': target,
        'reason': reason,
        'by': _role_of(route, frm),
        'at': verdicts.now_ts(),
    }
    ticket.setdefault('deviations', []).append(dev)
    verdicts.append_transition(ticket, frm, target, 'deviate', [],
                               dev['by'], ticket.get('root_chat') or '')
    ticket['current_step'] = target
    store.save_ticket(ticket)
    _append_root_event(ticket, dev)
    return {'accepted': True, 'action': action, 'target': target,
            'next_step': target, 'deviation_id': dev['id']}


def _append_root_event(ticket, dev):
    """root_chat 追加 plan_deviate 事件（会话树渲染用；尽力而为）。

    C4：离线回放只依赖工单文件（plan + deviate + transition），事件丢失
    不影响回放，故失败静默（工单文件才是真源）。
    """
    chat_id = ticket.get('root_chat') or ''
    if not chat_id:
        return
    try:
        from runtime import session_driver
        session_driver.append_events(chat_id, [{
            'type': 'plan_deviate',
            'payload': {'from': dev['from'], 'to': dev['to'],
                        'action': dev['action'], 'reason': dev['reason'],
                        'deviation_id': dev['id']},
            'ts': dev['at'],
        }])
    except Exception:
        pass


# ─── 离线回放（R1.6/A6） ────────────────────────────────

def replay(ticket, route):
    """只凭工单文件 + 路线重建路径（C4/A6，与 API/UI 同源取数）。"""
    return {
        'ticket': (ticket or {}).get('id', ''),
        'route': (route or {}).get('route', ''),
        'plan_path': plan_path(route),
        'actual_path': actual_path(ticket, route),
        'deviations': list((ticket or {}).get('deviations') or []),
        'current_step': (ticket or {}).get('current_step', ''),
    }
