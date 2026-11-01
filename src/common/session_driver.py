"""会话调度器（v1.4.0 P2，R2.1）。

职责：
- chat 元数据（traveler_chat）与事件（traveler_event）的读写（真源=DB）
- 首跑不带 --session-id，从 `session` 事件取 dsh_session_id 并立即落库（D8/C10）
- 消费 `--json` 事件流，逐行落 traveler_event（R2.5）
- 组装角色 prompt（A1 角色提示词真的进会话）

唯一 DSH 会话封装：spawn / resume 收敛在 dsh_bridge.run_headless_json。
本模块假定运行在 Flask app context 内。
"""
import json
import re

from sqlalchemy import func

from extensions import db

# 单事件单字符串截断阈值（PRD §14 EVENT_MAX_BYTES）
EVENT_MAX_BYTES = 8192

_CHAT_ID_RE = re.compile(r'^cs(\d+)$')


def now_iso():
    from datetime import datetime
    return datetime.now().strftime('%Y-%m-%dT%H:%M:%S')


# ─── chat 元数据 ──────────────────────────────────────────

def next_chat_id():
    """分配下一个 csNNN（ASCII，C4）。"""
    from modules.traveler.models import TravelerChat
    max_n = 0
    for (cid,) in db.session.query(TravelerChat.id).all():
        m = _CHAT_ID_RE.match(cid or '')
        if m:
            max_n = max(max_n, int(m.group(1)))
    return 'cs%03d' % (max_n + 1)


def create_chat(ticket_id, parent_id=None, step='', role_id='', status='pending'):
    """建 chat 行，返回 chat dict。"""
    from modules.traveler.models import TravelerChat
    chat = TravelerChat(
        id=next_chat_id(), ticket_id=ticket_id, parent_id=parent_id,
        step=step, role_id=role_id, status=status,
    )
    db.session.add(chat)
    db.session.commit()
    return chat.to_dict()


def get_chat(chat_id):
    from modules.traveler.models import TravelerChat
    chat = TravelerChat.query.get(chat_id)
    return chat.to_dict() if chat is not None else None


def update_chat(chat_id, **fields):
    """按字段更新 chat 行（白名单字段）。"""
    from modules.traveler.models import TravelerChat
    chat = TravelerChat.query.get(chat_id)
    if chat is None:
        return None
    for k, v in fields.items():
        if hasattr(chat, k):
            setattr(chat, k, v)
    db.session.commit()
    return chat.to_dict()


def mark_chat(chat_id, status, code=None, verdict=None, verdict_raw=None,
              finished_at=None, tokens_in=None, tokens_out=None):
    fields = {'status': status}
    if code is not None:
        fields['code'] = code
    if verdict is not None:
        fields['verdict'] = verdict
    if verdict_raw is not None:
        fields['verdict_raw'] = verdict_raw
    if finished_at is not None:
        fields['finished_at'] = finished_at
    if tokens_in is not None:
        fields['tokens_in'] = tokens_in
    if tokens_out is not None:
        fields['tokens_out'] = tokens_out
    return update_chat(chat_id, **fields)


def list_ticket_chats(ticket_id):
    """列出一张工单的全部 chat（按创建顺序）。"""
    from modules.traveler.models import TravelerChat
    chats = (TravelerChat.query
             .filter_by(ticket_id=ticket_id)
             .order_by(TravelerChat.id.asc())
             .all())
    return [c.to_dict() for c in chats]


def find_running_chat(ticket_id, step):
    """找某工序正在运行的 chat（A11 幂等重试）。"""
    from modules.traveler.models import TravelerChat
    chat = (TravelerChat.query
            .filter_by(ticket_id=ticket_id, step=step, status='running')
            .order_by(TravelerChat.id.desc())
            .first())
    return chat.to_dict() if chat is not None else None


# ─── 事件（全文） ─────────────────────────────────────────

def _serialize_payload(payload):
    """payload 序列化为 JSON 字符串；>8KiB 截断并置 truncated 标记（R2.5/C7）。"""
    if isinstance(payload, dict):
        data = payload
    elif isinstance(payload, (list, tuple)):
        data = {'items': list(payload)}
    else:
        data = {'text': str(payload)}
    try:
        s = json.dumps(data, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        s = json.dumps({'raw': str(payload)}, ensure_ascii=False)
    truncated = False
    if len(s.encode('utf-8')) > EVENT_MAX_BYTES:
        s = s[:EVENT_MAX_BYTES]
        truncated = True
    if truncated:
        s = json.dumps({'truncated': True, 'partial': s}, ensure_ascii=False)
    return s


def append_events(chat_id, events):
    """把事件追加到 traveler_event（seq 自增，从 1）。"""
    from modules.traveler.models import TravelerEvent
    max_seq = (db.session.query(func.max(TravelerEvent.seq))
               .filter(TravelerEvent.chat_id == chat_id).scalar()) or 0
    for ev in (events or []):
        max_seq += 1
        etype = ev.get('type') or 'unknown'
        payload_s = _serialize_payload(ev.get('payload'))
        row = TravelerEvent(
            chat_id=chat_id, seq=max_seq, type=etype,
            payload=payload_s, ts=ev.get('ts') or now_iso(),
        )
        db.session.add(row)
    db.session.commit()
    return max_seq


def list_events(chat_id, before_seq=None, after_seq=None, limit=50):
    """按 (chat_id, seq) 分页：before_seq 尾部向前翻页；after_seq 增量向后取新。"""
    from modules.traveler.models import TravelerEvent
    q = TravelerEvent.query.filter_by(chat_id=chat_id)
    if after_seq is not None:
        q = q.filter(TravelerEvent.seq > after_seq).order_by(TravelerEvent.seq.asc())
        rows = q.limit(limit).all()
    else:
        if before_seq is not None:
            q = q.filter(TravelerEvent.seq < before_seq)
        rows = q.order_by(TravelerEvent.seq.desc()).limit(limit).all()
        rows = list(reversed(rows))
    return [r.to_dict() for r in rows]


def count_skill_calls(events):
    """统计事件流中 skill 类的 tool_call 条数（D12/A12 校验）。"""
    n = 0
    for ev in (events or []):
        if ev.get('type') != 'tool_call':
            continue
        p = ev.get('payload')
        if not isinstance(p, dict):
            continue
        tool = p.get('tool') or p.get('name') or ''
        if tool == 'skill':
            n += 1
    return n


# ─── prompt 组装（A1） ────────────────────────────────────

def build_prompt(ticket, route, step_def, role, demand=None):
    """组装工序子会话 prompt（PRD §8.4）。

    [角色规范] → [禁止项] → [工单上下文] → [输出要求] → 测试钩子。
    """
    role = role or {}
    lines = ['【角色规范】', role.get('prompt', '') or '（无）', '']

    lines.append('【禁止项】')
    lines.append('不要调用 skill 工具；只使用随工单上下文。')
    for f in (role.get('forbidden') or []):
        lines.append('- ' + str(f))
    lines.append('')

    lines.append('【工单上下文】')
    lines.append('工单 %s · 需求 %s' % (ticket.get('id'), ticket.get('demand')))
    if demand:
        lines.append('需求标题：%s' % demand.get('title', ''))
        if demand.get('body'):
            lines.append('需求正文：%s' % demand.get('body'))
    lines.append('路线：%s@v%s（%s）' % (
        route.get('route'), route.get('version'), route.get('title', '')))
    lines.append('本工序：%s' % step_def.get('id', ''))
    if step_def.get('gate'):
        lines.append('门槛：%s' % ', '.join(str(g) for g in step_def['gate']))
    if step_def.get('exit'):
        lines.append('出口判据：%s' % step_def.get('exit'))
    can_write = (role.get('can_write') or [])
    if can_write:
        lines.append('可写范围：%s' % ', '.join(str(w) for w in can_write))
    lines.append('')

    lines.append('【输出要求】')
    lines.append('完成任务后，在回复末尾用 ```json 代码块输出结构化结论：')
    lines.append('```json')
    lines.append('{"verdict": "pass|fail|rework|need_human", "summary": "一句话", "evidence": ["path#L1"]}')
    lines.append('```')
    lines.append('--')
    import uuid
    lines.append('[role-mark:%s]' % uuid.uuid4().hex)
    return '\n'.join(lines)


# ─── 运行子会话 ──────────────────────────────────────────

def _sum_tokens(events):
    tokens_in = tokens_out = 0
    for ev in (events or []):
        if ev.get('type') != 'status':
            continue
        p = ev.get('payload') or {}
        if not isinstance(p, dict):
            continue
        usage = p.get('usage') or p.get('step_end', {}).get('usage') or {}
        if isinstance(usage, dict):
            tokens_in += int(usage.get('inputTokens') or usage.get('input_tokens') or 0)
            tokens_out += int(usage.get('outputTokens') or usage.get('output_tokens') or 0)
    return tokens_in, tokens_out


def run_sub_session(chat_id, prompt, cwd, session_id=None):
    """运行一道工序的子会话（首跑或续接），落事件并返回结果。

    Returns dict:
        {ok, dsh_session_id, events, error, code, session_not_exist}
    """
    update_chat(chat_id, status='running', started_at=now_iso())
    # 记录 user 回合（A1：角色提示词须出现在 user 消息）
    append_events(chat_id, [{'type': 'text',
                             'payload': {'role': 'user', 'text': prompt},
                             'ts': now_iso(), 'raw': ''}])

    from common import dsh_bridge
    res = dsh_bridge.run_headless_json(prompt, session_id=session_id, cwd=cwd)

    if res.get('dsh_session_id'):
        update_chat(chat_id, dsh_session_id=res['dsh_session_id'])
    append_events(chat_id, res.get('events') or [])
    tokens_in, tokens_out = _sum_tokens(res.get('events') or [])

    if not res.get('success'):
        if res.get('session_not_exist'):
            code, status = 'SESSION_NOT_EXIST', 'lost'
        elif session_id is None and not res.get('dsh_session_id'):
            code, status = 'SESSION_LOST', 'lost'
        else:
            code, status = 'EXEC_ERROR', 'interrupted'
        mark_chat(chat_id, status, code=code, finished_at=now_iso(),
                  tokens_in=tokens_in, tokens_out=tokens_out)
        return {'ok': False, 'code': code, 'session_not_exist': res.get('session_not_exist'),
                'dsh_session_id': res.get('dsh_session_id'),
                'events': res.get('events') or [], 'error': res.get('error')}

    update_chat(chat_id, tokens_in=tokens_in, tokens_out=tokens_out)
    return {'ok': True, 'dsh_session_id': res.get('dsh_session_id'),
            'events': res.get('events') or [], 'error': ''}
