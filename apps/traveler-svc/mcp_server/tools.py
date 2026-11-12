"""MCP 八工具实现（v1.5.0 P2 七工具 + v1.5.1 P1 traveler_propose）。

共同纪律（§12.2）：
- 错误一律**零写入**：先全量校验，任一校验不过立即抛 ToolError——
  不写文件、不 append 签名、不改 current_step；
- 工单写入只经 domain/verdicts.py 单一写入函数（D11；偏离写入经
  domain/plan.py::propose，内部同样复用 verdicts.append_transition）；
- 字符串入参先 strip()，空即视为缺失；
- `traveler_context` 返回 ≤4 KiB（D14 裁剪顺序 + truncated_fields）。
"""
import json
import os
import uuid

from domain import store, transition, verdicts
from domain.stage import stage as calc_stage
from runtime import session_driver

VERDICT_VALUES = ('pass', 'fail', 'rework')
BODY_SUMMARY_MAX = 300
ROLE_PROMPT_MAX = 800
REJECTIONS_MAX = 10
OPTIONS_MAX = 8
CONTEXT_LIMIT = 4096


class ToolError(Exception):
    """业务错误：isError=true + {code, message, detail?}，HTTP 200。"""

    def __init__(self, code, message, detail=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def to_dict(self):
        d = {'code': self.code, 'message': self.message}
        if self.detail:
            d['detail'] = self.detail
        return d


def _s(value):
    """字符串入参规整：strip，None → ''。"""
    return (value or '').strip() if isinstance(value, str) else \
        ('' if value is None else str(value).strip())


def _role_id(step_def):
    """工序角色 id：v3 role 优先，旧路线 actor 映射回退（同 dispatch）。"""
    if not step_def:
        return ''
    return ((step_def.get('role') or '').strip()
            or store.ACTOR_TO_ROLE_KEY.get(step_def.get('actor', ''), ''))


def _load_ticket_or_404(ticket_id):
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        raise ToolError('TICKET_NOT_FOUND', '工单 %s 不存在' % ticket_id)
    return ticket


def _load_step_or_404(ticket, step):
    route = store.load_route(ticket.get('route'))
    step_def = store.find_step(route, step) if route else None
    if step_def is None:
        raise ToolError('STEP_NOT_FOUND',
                        '工序 %s 不在路线 %s 中' % (step, ticket.get('route')))
    return route, step_def


# ─── traveler_context（①，只读，≤4 KiB） ──────────────────────

def _rejection_rows(ticket, limit=None, step=None):
    """合并 signatures/transitions 的 fail/rework，按 at 倒序（⑥ 同源）。"""
    items = []
    for s in ticket.get('signatures', []):
        if s.get('verdict') not in ('fail', 'rework'):
            continue
        if step and s.get('step') != step:
            continue
        items.append({'at': s.get('at', ''), 'by': s.get('by', ''),
                      'verdict': s.get('verdict', ''),
                      'reason': _s(s.get('reason')) or _s(s.get('note')),
                      'chat_id': s.get('chat') or ''})
    for t in ticket.get('transitions', []):
        if t.get('verdict') not in ('fail', 'rework'):
            continue
        if step and t.get('from_step') != step:
            continue
        items.append({'at': t.get('at', ''), 'by': t.get('by', ''),
                      'verdict': t.get('verdict', ''),
                      'reason': ', '.join(str(e) for e in (t.get('evidence') or [])),
                      'chat_id': t.get('chat') or ''})
    items.sort(key=lambda r: r.get('at') or '', reverse=True)
    return items[:limit] if limit else items


def _last_manual_note(ticket):
    """最近一条人工补充（by=manual 签名的 note/reason）。"""
    for s in reversed(ticket.get('signatures', [])):
        if s.get('by') == 'manual' and (_s(s.get('note')) or _s(s.get('reason'))):
            return _s(s.get('note')) or _s(s.get('reason'))
    return ''


def _size(payload):
    return len(json.dumps(payload, ensure_ascii=False).encode('utf-8'))


def tool_context(args):
    ticket_id = _s(args.get('ticket_id'))
    step = _s(args.get('step'))
    ticket = _load_ticket_or_404(ticket_id)
    route, step_def = _load_step_or_404(ticket, step)

    demand = store.load_demand(ticket.get('demand')) or {}
    role = store.load_role(_role_id(step_def)) or {}

    truncated_fields = []
    body = _s(demand.get('body'))
    body_summary = body[:BODY_SUMMARY_MAX]
    if len(body) > len(body_summary):
        truncated_fields.append('demand.body')
    prompt = _s(role.get('prompt'))
    if len(prompt) > ROLE_PROMPT_MAX:
        prompt = prompt[:ROLE_PROMPT_MAX]
        truncated_fields.append('role.prompt')

    payload = {
        'ticket': {
            'id': ticket.get('id', ''),
            'route': ticket.get('route', ''),
            'status': ticket.get('status', ''),
            'current_step': ticket.get('current_step', ''),
            'workspace': ticket.get('workspace', ''),
            'signatures_count': len(ticket.get('signatures', [])),
        },
        'demand': {
            'id': demand.get('id') or ticket.get('demand', ''),
            'title': _s(demand.get('title')),
            'body_summary': body_summary,
        },
        'route_step': {
            'id': step_def.get('id', ''),
            'actor': step_def.get('actor') or step_def.get('role') or '',
            'type': step_def.get('type', ''),
            'exit': step_def.get('exit', ''),
            'gate': step_def.get('gate') or [],
        },
        'role': {
            'id': _role_id(step_def),
            'name': _s(role.get('name')),
            'prompt': prompt,
            # R3.7②：角色约束进结构化上下文。取舍：不回填 build_prompt
            # （P2 已把 prompt 瘦身到 ≤2 KiB，约束回填会重复且非结构化），
            # 由 agent 调本工具自取；roles.yaml 四字段原样透传。
            'can_write': list(role.get('can_write') or []),
            'forbidden': list(role.get('forbidden') or []),
            'skills_allowed': list(role.get('skills_allowed') or []),
        },
        'gate': transition._runnable_gates(step_def.get('gate')),
        'last_rejections': _rejection_rows(ticket, limit=5),
        'note': _last_manual_note(ticket),
        'truncated': False,
        'truncated_fields': truncated_fields,
    }

    # D14：整体仍超 4 KiB → 按序裁剪 last_rejections(5→1) → body → note
    if _size(payload) > CONTEXT_LIMIT:
        if len(payload['last_rejections']) > 1:
            payload['last_rejections'] = payload['last_rejections'][:1]
            if 'last_rejections' not in truncated_fields:
                truncated_fields.append('last_rejections')
        if _size(payload) > CONTEXT_LIMIT and len(body_summary) > 120:
            payload['demand']['body_summary'] = body_summary[:120]
            if 'demand.body' not in truncated_fields:
                truncated_fields.append('demand.body')
        if _size(payload) > CONTEXT_LIMIT and payload['note']:
            payload['note'] = payload['note'][:80]
            if 'note' not in truncated_fields:
                truncated_fields.append('note')
        if _size(payload) > CONTEXT_LIMIT:
            # 仍超 → 整体硬截断（保 shaped：截断后的原文放进 text 字段）
            text = json.dumps(payload, ensure_ascii=False)
            hard = {'truncated': True, 'truncated_fields': truncated_fields,
                    'text': text[:max(0, CONTEXT_LIMIT - 256)]}
            while _size(hard) > CONTEXT_LIMIT and hard['text']:
                hard['text'] = hard['text'][:max(0, len(hard['text']) - 256)]
            return hard
    payload['truncated'] = bool(truncated_fields)
    return payload


# ─── traveler_verdict（②，写，校验顺序定死） ──────────────────

def _check_role_rule(ticket, route, step_def):
    """R2.3/D13：检验类工序必须存在上一道制作签且 role(检验) ≠ role(制作签)。

    先于运行态判定（A5 的「尚未有制作签」靠它命中）。
    """
    is_check = (step_def.get('type') in store.CHECK_TYPES
                or '检验' in (step_def.get('actor') or ''))
    if not is_check:
        return
    prev_make = transition._previous_make(step_def, route.get('steps', []))
    if not prev_make:
        return  # 无前置制作工序（如 patrol）→ 不约束
    make_sigs = [s for s in ticket.get('signatures', [])
                 if s.get('step') == prev_make and s.get('kind') == 'sign']
    if not make_sigs:
        raise ToolError('ROLE_VIOLATION',
                        '检验类工序「%s」的上一道制作工序「%s」尚无制作签'
                        % (step_def.get('id'), prev_make))
    check_role = _role_id(step_def)
    if make_sigs[-1].get('role') == check_role:
        raise ToolError('ROLE_VIOLATION',
                        '检验角色 %s 与制作签角色相同，不满足独立检验' % check_role)


def tool_verdict(args):
    ticket_id = _s(args.get('ticket_id'))
    step = _s(args.get('step'))
    verdict = _s(args.get('verdict'))
    summary = _s(args.get('summary'))
    evidence = [_s(e) for e in (args.get('evidence') or []) if _s(e)]
    chat_id = _s(args.get('chat_id'))

    # 校验顺序（§12.2②，顺序错了 A5 会红）：
    ticket = _load_ticket_or_404(ticket_id)          # 1. TICKET_NOT_FOUND
    route, step_def = _load_step_or_404(ticket, step)  #    STEP_NOT_FOUND
    if verdict not in VERDICT_VALUES:                # 2. VERDICT_INVALID
        raise ToolError('VERDICT_INVALID',
                        'verdict 必须是 pass/fail/rework，收到 %r' % verdict)
    _check_role_rule(ticket, route, step_def)        # 3. ROLE_VIOLATION
    # 4. NOT_AWAITING_RUN：current_step 命中 + 该步无 sign 签 + chat 归属
    if ticket.get('current_step') != step:
        raise ToolError('NOT_AWAITING_RUN',
                        '工单当前工序是 %r，不是 %s' % (ticket.get('current_step'), step))
    if any(s.get('step') == step and s.get('kind') == 'sign'
           for s in ticket.get('signatures', [])):
        raise ToolError('NOT_AWAITING_RUN', '工序 %s 已有 sign 签名' % step)
    if chat_id:
        chat = session_driver.get_chat(chat_id)
        if not chat or chat.get('ticket_id') != ticket_id or chat.get('step') != step:
            raise ToolError('NOT_AWAITING_RUN',
                            'chat %s 不属于工单 %s 的工序 %s' % (chat_id, ticket_id, step))
    else:
        running = session_driver.find_running_chat(ticket_id, step)
        if running is None:
            raise ToolError('NOT_AWAITING_RUN',
                            '该工序没有 running 会话，须带 chat_id 指明归属')
        chat_id = running['id']

    # 5. 通过 → 单一写入函数（D11），一次 save_ticket（全有全无）
    try:
        applied = verdicts.apply_verdict(
            ticket, step, verdict, evidence, summary, chat_id, route,
            _role_id(step_def))
    except verdicts.InvariantViolated as iv:
        # D22（A14）：不写 verified；attention/last_report 已写入内存工单
        # → 落盘 + assignment 收口 + chat 标记（与 dispatch 兜底同口径；
        # attention 幂等，解析兜底再拦同 code 不会重复追加）
        from runtime import dispatch as _dispatch
        _dispatch._end_assignment(ticket, 'paused', chat_id=chat_id)
        store.save_ticket(ticket)
        session_driver.mark_chat(chat_id, 'done', verdict='fail',
                                 code='INVARIANT_VIOLATED:%s' % iv.code,
                                 finished_at=session_driver.now_iso())
        raise ToolError('INVARIANT_VIOLATED', '%s: %s' % (iv.code, iv.detail))
    store.save_ticket(ticket)
    session_driver.mark_chat(chat_id, 'done', verdict=verdict,
                             finished_at=session_driver.now_iso())
    return {'recorded': True, 'next_step': applied['next_step'],
            'transition_id': applied['tid']}


# ─── traveler_ask_human（③，写 attention） ────────────────────

def tool_ask_human(args):
    ticket_id = _s(args.get('ticket_id'))
    step = _s(args.get('step'))
    question = _s(args.get('question'))
    chat_id = _s(args.get('chat_id'))

    ticket = _load_ticket_or_404(ticket_id)
    _route, _step_def = _load_step_or_404(ticket, step)
    if not question:
        raise ToolError('QUESTION_REQUIRED', 'question 不能为空')

    options = [_s(o) for o in (args.get('options') or []) if _s(o)]
    options_truncated = False
    if len(options) > OPTIONS_MAX:
        options = options[:OPTIONS_MAX]
        options_truncated = True

    # 幂等：同 (ticket, step) 已有未解决 attention → 直接返回那一条
    for att in ticket.get('attention', []):
        if att.get('step') == step and not att.get('resolved_at'):
            return {'attention_id': att['id'], 'awaiting_human': True}

    att = {
        'id': 'att_%s' % uuid.uuid4().hex[:8],
        'step': step,
        'question': question,
        'options': options,
        'asked_by': chat_id or 'mcp',
        'asked_at': verdicts.now_ts(),
        'resolved_by': None,
        'resolved_at': None,
    }
    ticket.setdefault('attention', []).append(att)
    store.save_ticket(ticket)
    result = {'attention_id': att['id'], 'awaiting_human': True}
    if options_truncated:
        result['options_truncated'] = True
    return result


# ─── traveler_attach（④，写 attachments，全有全无） ────────────

def tool_attach(args):
    ticket_id = _s(args.get('ticket_id'))
    step = _s(args.get('step'))
    paths = [_s(p) for p in (args.get('paths') or []) if _s(p)]
    chat_id = _s(args.get('chat_id'))  # R3.7④：会话内调用记归属，缺省 'mcp'

    ticket = _load_ticket_or_404(ticket_id)
    _load_step_or_404(ticket, step)
    if not paths:
        raise ToolError('PATH_NOT_FOUND', 'paths 不能为空')
    missing = [p for p in paths if not os.path.exists(p)]
    if missing:  # 全有全无：任一不存在 → 一条都不写
        raise ToolError('PATH_NOT_FOUND', '路径不存在: %s' % ', '.join(missing))

    existing = {(a.get('step'), a.get('path'))
                for a in ticket.get('attachments', [])}
    added = 0
    for p in paths:
        if (step, p) in existing:
            continue
        ticket.setdefault('attachments', []).append(
            {'step': step, 'path': p, 'by': chat_id or 'mcp',
             'at': verdicts.now_ts()})
        existing.add((step, p))
        added += 1
    if added:
        store.save_ticket(ticket)
    return {'attached': added}


# ─── traveler_next_step（⑤，只读） ─────────────────────────────

def tool_next_step(args):
    ticket = _load_ticket_or_404(_s(args.get('ticket_id')))
    route = store.load_route(ticket.get('route')) or {}
    steps = route.get('steps', []) or []
    signed = {s.get('step') for s in ticket.get('signatures', [])
              if s.get('kind') in ('sign', 'skip')}
    cur = ticket.get('current_step') or ''
    ids = [s.get('id') for s in steps]
    start = ids.index(cur) + 1 if cur in ids else 0
    for s in steps[start:]:
        if s.get('id') not in signed:
            return {'step': s.get('id'), 'role_id': _role_id(s),
                    'gate': s.get('gate') or []}
    return {'step': None}


# ─── traveler_rejections（⑥，只读） ────────────────────────────

def tool_rejections(args):
    ticket = _load_ticket_or_404(_s(args.get('ticket_id')))
    step = _s(args.get('step')) or None
    return _rejection_rows(ticket, limit=REJECTIONS_MAX, step=step)


# ─── traveler_status（⑦，只读；P3/D24 增补 stage*，status 并存一版） ──

def tool_status(args):
    ticket = _load_ticket_or_404(_s(args.get('ticket_id')))
    chats = session_driver.list_ticket_chats(ticket['id'])
    running_chat = None
    for chat in chats:
        if chat.get('status') == 'running':
            running_chat = chat
            break
    unresolved = [a for a in ticket.get('attention', []) if not a.get('resolved_at')]
    stamps = [x.get('at') for x in ticket.get('signatures', [])
              + ticket.get('transitions', []) if x.get('at')]
    code, label, since = calc_stage(ticket, chats=chats)
    # P4/D28 口径统一：awaiting_human 只看非 invariant 未决 attention
    #（invariant 属 person_blocked），与 stage()/detail API 同源
    from domain.stage import unresolved_attention
    return {
        'ticket_id': ticket['id'],
        'ticket_status': ticket.get('status', ''),
        'stage': code, 'stage_label': label, 'stage_since': since,
        'current_step': ticket.get('current_step', ''),
        'awaiting_human': unresolved_attention(ticket) is not None,
        'running_chat_id': running_chat['id'] if running_chat else None,
        'attention_count': len(unresolved),
        'updated_at': max(stamps) if stamps else ticket.get('created_at', ''),
    }


# ─── traveler_propose（⑧，写，v1.5.1 P1 计划漂移） ─────────────

def tool_propose(args):
    """提议偏离计划（follow/jump/insert）。裁决实现统一在 domain/plan.py
    （HTTP /propose 与本工具同一实现，§11.2）；拒绝零写入。"""
    ticket_id = _s(args.get('ticket_id'))
    action = _s(args.get('action'))
    target = _s(args.get('target'))
    reason = _s(args.get('reason'))

    ticket = _load_ticket_or_404(ticket_id)
    route = store.load_route(ticket.get('route'))
    if route is None:
        raise ToolError('ROUTE_NOT_FOUND', '路线 %s 不存在' % ticket.get('route'))
    from domain import plan as _plan
    try:
        return _plan.propose(ticket, route, action, target, reason)
    except _plan.ProposeRejected as e:
        raise ToolError(e.code, e.message, e.detail)


# ─── 元工具兜底（②，A13「能调到全部 8 个」） ──────────────────

def tool_meta_tools(args):
    """只列不调：group 缺省列全部分组。"""
    from mcp_server import groups
    group = _s(args.get('group')) or None
    if group:
        names = groups.tools_in_group(group)
        if names is None:
            raise ToolError('GROUP_NOT_FOUND', '未知分组: %s' % group)
        return {'group': group, 'tools': list(names)}
    return {'tools': list(groups.ALL_TOOLS),
            'groups': {'core': list(groups.CORE), 'run': list(groups.RUN),
                       'inspect': list(groups.INSPECT)}}


def tool_meta_invoke(args):
    """调任意工具（含当前未暴露的）。"""
    name = _s(args.get('name'))
    tool_args = args.get('args') or {}
    if not isinstance(tool_args, dict):
        raise ToolError('BAD_ARGS', 'args 必须是对象')
    if name in TOOL_FUNCS:
        return TOOL_FUNCS[name](tool_args)
    raise ToolError('TOOL_NOT_FOUND', '未知工具: %s' % name)


# ─── 注册表（D10：名字固定，不带版本/工单后缀） ─────────────────

def _schema(properties, required):
    return {'type': 'object', 'properties': properties, 'required': required}


_TOOL_DEFS = [
    ('traveler_context', 'core', '取工单上下文（需求摘要/工序/角色/门槛/上一轮退回，≤4KiB）',
     _schema({'ticket_id': {'type': 'string'}, 'step': {'type': 'string'}},
             ['ticket_id', 'step']),
     tool_context),
    ('traveler_verdict', 'run', '交付工序结论（pass/fail/rework）；接口层做独立检验角色校验',
     _schema({'ticket_id': {'type': 'string'}, 'step': {'type': 'string'},
              'verdict': {'type': 'string', 'enum': list(VERDICT_VALUES)},
              'summary': {'type': 'string'},
              'evidence': {'type': 'array', 'items': {'type': 'string'}},
              'chat_id': {'type': 'string'}},
             ['ticket_id', 'step', 'verdict', 'summary', 'evidence']),
     tool_verdict),
    ('traveler_ask_human', 'run', '向人提问并挂起工单（生成待人工判断 attention）',
     _schema({'ticket_id': {'type': 'string'}, 'step': {'type': 'string'},
              'question': {'type': 'string'},
              'options': {'type': 'array', 'items': {'type': 'string'}},
              'chat_id': {'type': 'string'}},
             ['ticket_id', 'step', 'question']),
     tool_ask_human),
    ('traveler_attach', 'core', '登记产物路径到工单（全有全无）；带 chat_id 时归属该会话',
     _schema({'ticket_id': {'type': 'string'}, 'step': {'type': 'string'},
              'paths': {'type': 'array', 'items': {'type': 'string'}},
              'chat_id': {'type': 'string'}},
             ['ticket_id', 'step', 'paths']),
     tool_attach),
    ('traveler_next_step', 'run', '看下一道待做工序（角色与门槛）',
     _schema({'ticket_id': {'type': 'string'}}, ['ticket_id']),
     tool_next_step),
    ('traveler_propose', 'run', '提议偏离计划：follow=按计划下一道 / jump=跳到计划内工序 / insert=插入可选工艺（仅 adaptive 工单；jump/insert 必填理由，每次偏离留痕）',
     _schema({'ticket_id': {'type': 'string'},
              'action': {'type': 'string', 'enum': ['follow', 'jump', 'insert']},
              'target': {'type': 'string'},
              'reason': {'type': 'string'}},
             ['ticket_id', 'action']),
     tool_propose),
    ('traveler_rejections', 'inspect', '查退回/重做记录（最近 10 条）',
     _schema({'ticket_id': {'type': 'string'}, 'step': {'type': 'string'}},
             ['ticket_id']),
     tool_rejections),
    ('traveler_status', 'core', '看工单当前状态（状态/工序/是否待人工/运行会话）',
     _schema({'ticket_id': {'type': 'string'}}, ['ticket_id']),
     tool_status),
]

# {name: fn}
TOOL_FUNCS = {name: fn for name, _g, _d, _s2, fn in _TOOL_DEFS}
# {name: {description, inputSchema}}
TOOL_META = {name: {'description': desc, 'inputSchema': schema}
             for name, _g, desc, schema, _fn in _TOOL_DEFS}

# R3.7①：4 个只读工具补 annotations.readOnlyHint（MCP 规范 hint，
# tools/list 原样透传；只提示客户端，不影响 tools/call 行为）
for _ro_name in ('traveler_context', 'traveler_next_step',
                 'traveler_rejections', 'traveler_status'):
    TOOL_META[_ro_name]['annotations'] = {'readOnlyHint': True}

META_TOOL_DEFS = [
    ('traveler_tools', '列出工具分组（只列不调；默认不在 tools/list）',
     _schema({'group': {'type': 'string', 'enum': ['core', 'run', 'inspect']}}, []),
     tool_meta_tools),
    ('traveler_invoke', '调用任意工具（含未暴露的；默认不在 tools/list）',
     _schema({'name': {'type': 'string'},
              'args': {'type': 'object'}}, ['name']),
     tool_meta_invoke),
]

META_TOOL_FUNCS = {name: fn for name, _d, _s2, fn in META_TOOL_DEFS}
META_TOOL_META = {name: {'description': desc, 'inputSchema': schema}
                  for name, desc, schema, _fn in META_TOOL_DEFS}


def tool_descriptors(names):
    """tools/list 的 [{name, description, inputSchema, annotations?}]。"""
    return [dict({'name': n}, **TOOL_META[n]) for n in names]
