"""R0.6 数据工厂（v1.7.0）。

幂等造数：2 项目 / 3 工单 / 1 手工会话 / 3 篇文件型文章（标题含 R1 标记）。不写真实 ~/.personllmwiki / ~/.traveler，
数据目录与地址一律由环境变量注入（由 Playwright global-setup 或手工启动时指定）。

依赖：仅 Python 标准库（不新增依赖，A10）。手工会话不走 POST /api/traveler/chats
（该路径会真跑 DSH），改为直插 sqlite（与 traveler-svc/tests/ui_smoke.py 造数同法）。

环境变量：
  PLW_URL              PLW 服务基址（默认 http://127.0.0.1:18080）
  TRAVELER_SVC_URL     traveler-svc 基址（默认 http://127.0.0.1:18095）
  TRAVELER_SVC_HOME    traveler-svc 数据根（traveler.db 所在，默认临时目录）
  FACTORY_WORKSPACE    工单 workspace 字段用的真实目录（默认 TRAVELER_SVC_HOME/workspace）
"""
import json
import os
import re
import sqlite3
import struct
import sys
import urllib.request
import zlib

PROJECTS = [('alpha', 'ws-alpha'), ('beta', 'ws-beta')]
DEMANDS = ['工单-A（R0 造数）', '工单-B（R0 造数）', '工单-C（R0 造数）']
MANUAL_CHAT_ID = 'csR0MAN'

# R1：文件型文章（写入 ARTICLE_PATH 的 .md），标题含 R1 标记；正文覆盖
# 标题/粗体/行内代码/列表/表格/代码块，供 A2（3 标题）与 A3（markdown 渲染）判读。
R1_ARTICLES = ['R1 文章-A', 'R1 文章-B', 'R1 文章-C']

# ── R2b：图片（直写 <tmp>/resource/img/<子目录>/，根由 article_path 反推）────────
R2B_IMAGE_DIR = 'R2b 相册'
R2B_IMAGES = ['R2b 图片-1.png', 'R2b 图片-2.png', 'R2b 图片-3.png']

# ── R2b：待办（POST /api/todos，第三条 PUT done=true 标完成）────────
R2B_TODOS = ['R2b 待办-A', 'R2b 待办-B', 'R2b 待办-C']
R2B_TODO_DONE = 'R2b 待办-C'

# ── R2b：需求（POST /api/traveler/demands，走 svc）────────
R2B_DEMANDS = ['R2b 需求-A', 'R2b 需求-B']

# ── R2b：自动化（POST /api/automation/tasks；1 启用 1 停用）────────
R2B_AUTOMATIONS = [
    ('R2b 任务-A', '每天整理图片的定时任务', True),
    ('R2b 任务-B', '每周汇总待办的定时任务', False),
]

# ── R2b：记忆（POST /api/memory/remember，固定 slug 幂等）────────
R2B_MEMORIES = [
    ('r2b-memory-a', 'note', 'R2b 记忆-A 正文：这是一条用于验收记忆 tab 的造数记忆。'),
    ('r2b-memory-b', 'note', 'R2b 记忆-B 正文：第二条造数记忆，带固定 slug 以便幂等。'),
]

# ── R3b：四类工单（§16.3.5，名称固定，判据按键名查找）────────────
# queued 待启动 / working 执行中 / person_answer 待人工 / closed 已收口
R3B_EXEC_CHAT = 'csR3BEXEC'
R3B_TICKETS = [
    ('R3b 待启动', 'queued'),
    ('R3b 执行中', 'working'),
    ('R3b 待人工', 'person_answer'),
    ('R3b 待人工（无选项）', 'person_answer_empty'),
    ('R3b 已收口', 'closed'),
]
R3B_TS = '2026-11-11T10:00:00'

# ── R4a：会话详情四条会话（§17.7，挂一张独立工单「R4a 会话详情」）────────────
# (chat_id, step, status, verdict, verdict_raw, started_at, finished_at, events)
# round 由 summary 按 step 内 id 升序聚合：csR4A_R1（制作, round1）→ csR4A_R2（制作, round2）。
R4A_TS = '2026-11-11T11:00:00'
R4A_CHATS = [
    # 正常：final 首句 + 2 evidence（round=2）
    ('csR4A_R2', '制作', 'done', 'pass', None,
     '2026-11-11T11:00:00', '2026-11-11T11:05:00', [
         (1, 'text', {'role': 'user', 'text': '请完成制作工序'}),
         (2, 'tool_call', {'name': 'edit_file', 'args': {'path': 'src/app.py'}}),
         (3, 'tool_result', {'ok': True, 'output': '已写入 src/app.py'}),
         (4, 'final', {'text': '制作完成，产出符合预期。',
                       'evidence': ['src/app.py#L10', 'tests/test_app.py#L5']}),
     ]),
    # 上一轮：同 step=制作，id 字典序更小（round=1），供「对比上一轮」
    ('csR4A_R1', '制作', 'done', 'rework', None,
     '2026-11-11T10:50:00', '2026-11-11T10:55:00', [
         (1, 'text', {'role': 'user', 'text': '开始制作'}),
         (2, 'final', {'text': '制作未通过，需要返工。', 'evidence': ['old.py#L1']}),
     ]),
    # 回退：无 final 事件，verdict_raw 直存纯 JSON（结论回退解析，A3）
    ('csR4A_FB', '自检', 'done', 'fail',
     '{"verdict":"fail","summary":"自检发现缺陷，需要修复。","evidence":["a.md#L3","b.py#L7"]}',
     '2026-11-11T11:10:00', '2026-11-11T11:12:00', [
         (1, 'text', {'role': 'user', 'text': '执行自检'}),
         (2, 'tool_call', {'name': 'run_test', 'args': {}}),
         (3, 'tool_result', {'ok': False, 'output': '2 项失败'}),
     ]),
    # 运行中：供 composer（A6 续话），末尾一条 text 事件
    ('csR4A_RUN', '收口', 'running', None, None,
     '2026-11-11T11:20:00', '', [
         (1, 'text', {'role': 'user', 'text': '开始收口'}),
         (2, 'text', {'role': 'assistant', 'text': '正在收口…'}),
     ]),
]

# ── R5c2：坏路线（A3）+ 两条不同 status/step 的会话（A5）────────────
# 坏路线：有「制作」却无检验/评审工序 → ROUTE_NO_INDEPENDENT_CHECK（valid=false）。
R5C2_BAD_ROUTE_YAML = """route: r5c2_bad
version: 3
title: R5c2 坏路线（有制作无检验）
workspace_required: false
steps:
  - id: 制作
    type: 制作
    role: developer
    on:
      pass: done
      fail: 制作
"""

# (chat_id, step, role_id, status, verdict, started_at, finished_at)
# csR5C2_A → done 筛选 / step=专检 / role=inspector；csR5C2_B → failed 筛选（lost）/ step=巡检。
R5C2_CHATS = [
    ('csR5C2_A', '专检', 'inspector', 'done', 'pass',
     '2026-11-11T12:00:00', '2026-11-11T12:03:00', [
         (1, 'text', {'role': 'user', 'text': '执行专检'}),
         (2, 'final', {'text': '专检通过，产物符合规范。', 'evidence': ['spec.md#L9']}),
     ]),
    ('csR5C2_B', '巡检', 'system', 'lost', None,
     '2026-11-11T12:10:00', '', [
         (1, 'text', {'role': 'user', 'text': '执行巡检'}),
     ]),
]


def _png_bytes(width=4, height=4, rgb=(13, 148, 136)):
    """生成一张最小可用的 PNG（RGB，纯色），不依赖外部文件。"""
    def _chunk(tag, data):
        body = tag + data
        return struct.pack('>I', len(data)) + body + struct.pack(
            '>I', zlib.crc32(body) & 0xFFFFFFFF)

    sig = b'\x89PNG\r\n\x1a\n'
    ihdr = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    raw = b''.join(b'\x00' + bytes(rgb) * width for _ in range(height))
    idat = zlib.compress(raw)
    return sig + _chunk(b'IHDR', ihdr) + _chunk(b'IDAT', idat) + _chunk(b'IEND', b'')


# ── R2a：知识库 wiki_page（直插临时 DB，表结构已实核 2026-11-10）────────────
# 5 条 approved 概念 + 2 条 pending 候选；其中 A/B/C 三条 links 互相指向（图才有边）。
# 特征串区别于 R1；body 带 h1/段落/列表，供 A3 判读 markdown 渲染。
R2_FEATURE = '这是 R2 知识库造数特征串'


def _wiki_body(title):
    return (
        f'# {title}\n\n'
        f'{R2_FEATURE}\n\n'
        f'## 概述\n\n'
        f'{title} 的正文段落，用于验证知识库详情页的 markdown 渲染。\n\n'
        f'- 要点一\n'
        f'- 要点二\n'
    )


def _wiki_page(title, slug, summary, sources, links, review_status='approved'):
    return {
        'title': title,
        'slug': slug,
        'kind': 'concept',
        'summary': summary,
        'body': _wiki_body(title),
        'sources': sources,
        'confidence': 0.8,
        'links': links,
        'provenance_refs': [],
        'content_hash': 'r2-factory-' + slug,
        'review_status': review_status,
        'author': '',
        # SQLAlchemy SQLite DateTime 默认存储格式为 "YYYY-MM-DD HH:MM:SS"（空格分隔）
        'created_at': '2026-11-10 10:00:00',
        'updated_at': '2026-11-10 10:00:00',
    }


WIKI_PAGES = [
    _wiki_page('R2 概念-A', 'r2-concept-a', 'R2 概念-A 摘要',
               ['来源文章-甲', '来源文章-乙'], ['r2-concept-b', 'r2-concept-c']),
    _wiki_page('R2 概念-B', 'r2-concept-b', 'R2 概念-B 摘要',
               ['来源文章-乙'], ['r2-concept-c']),
    _wiki_page('R2 概念-C', 'r2-concept-c', 'R2 概念-C 摘要',
               ['来源文章-丙'], ['r2-concept-a']),
    _wiki_page('R2 概念-D', 'r2-concept-d', 'R2 概念-D 摘要',
               ['来源文章-丁'], []),
    _wiki_page('R2 概念-E', 'r2-concept-e', 'R2 概念-E 摘要',
               ['来源文章-戊'], []),
    _wiki_page('R2 候选-1', 'r2-candidate-1', 'R2 候选-1 摘要',
               ['候选来源-1'], [], review_status='pending'),
    _wiki_page('R2 候选-2', 'r2-candidate-2', 'R2 候选-2 摘要',
               ['候选来源-2'], [], review_status='pending'),
]

_WIKI_COLUMNS = (
    'title, slug, kind, summary, body, sources, confidence, links,'
    ' provenance_refs, content_hash, review_status, author, created_at, updated_at'
)


def _seed_wiki(db_path):
    """直插 wiki_page 表（幂等：按 slug 判重）。返回 (created, skipped)。"""
    if not db_path or not os.path.isfile(db_path):
        print('[factory] 未找到 PLW DB：%s' % db_path, file=sys.stderr)
        return None
    con = sqlite3.connect(db_path, timeout=10)
    created = skipped = 0
    try:
        for page in WIKI_PAGES:
            row = con.execute(
                'SELECT id FROM wiki_page WHERE slug=?', (page['slug'],)).fetchone()
            if row is not None:
                skipped += 1
                continue
            con.execute(
                'INSERT INTO wiki_page (%s) VALUES (%s)' % (
                    _WIKI_COLUMNS, ','.join(['?'] * 14)),
                (
                    page['title'], page['slug'], page['kind'], page['summary'],
                    page['body'],
                    json.dumps(page['sources'], ensure_ascii=False),
                    page['confidence'],
                    json.dumps(page['links'], ensure_ascii=False),
                    json.dumps(page['provenance_refs'], ensure_ascii=False),
                    page['content_hash'], page['review_status'], page['author'],
                    page['created_at'], page['updated_at'],
                ))
            created += 1
        con.commit()
    finally:
        con.close()
    return created, skipped


def _article_body(title):
    return f"""# {title}

这是 R1 造数正文的特征串。

## 小节标题

这是一段**粗体**与`行内代码`混排的段落。

- 列表项一
- 列表项二

| 列 A | 列 B |
| --- | --- |
| 甲 | 乙 |

```python
print("hello R1")
```
"""


def http_json(url, payload=None, method=None):
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    req = urllib.request.Request(
        url, data=data, method=method or ('POST' if data is not None else 'GET'))
    req.add_header('Content-Type', 'application/json')
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _data(resp):
    return resp.get('data')


def _patch_ticket_md(svc_home, tid, set_fields=None, replace_lines=None, insert_block=None):
    """改工单 frontmatter（只碰新建工单，幂等由调用方按需求标题判重保证）。

    set_fields: {key: yaml_scalar} 整行替换，缺键则插到闭合 --- 前；
    replace_lines: {旧整行: 新块} 精确字符串替换（如 attention: [] → 多行列表）；
    insert_block: 追加到 frontmatter 闭合 --- 前的多行 YAML 块。
    """
    tp = os.path.join(svc_home, 'tickets', tid + '.md')
    with open(tp, 'r', encoding='utf-8') as f:
        raw = f.read()
    for key, value in (set_fields or {}).items():
        pat = re.compile(r'(?m)^%s: .*$' % re.escape(key))
        if pat.search(raw):
            raw = pat.sub('%s: %s' % (key, value), raw, count=1)
        else:
            raw = raw.replace('\n---\n', '\n%s: %s\n---\n' % (key, value), 1)
    for old, new in (replace_lines or {}).items():
        raw = raw.replace(old, new, 1)
    if insert_block:
        raw = raw.replace('\n---\n', '\n' + insert_block + '\n---\n', 1)
    with open(tp, 'w', encoding='utf-8') as f:
        f.write(raw)


def main():
    plw = os.environ.get('PLW_URL', 'http://127.0.0.1:18080').rstrip('/')
    svc = os.environ.get('TRAVELER_SVC_URL', 'http://127.0.0.1:18095').rstrip('/')
    svc_home = os.environ.get('TRAVELER_SVC_HOME')
    workspace = os.environ.get('FACTORY_WORKSPACE')
    plw_db_path = os.environ.get('PLW_DB_PATH')

    if not svc_home:
        print('[factory] 缺少 TRAVELER_SVC_HOME', file=sys.stderr)
        return 2
    if not plw_db_path:
        print('[factory] 缺少 PLW_DB_PATH', file=sys.stderr)
        return 2
    if not workspace:
        workspace = os.path.join(svc_home, 'workspace')
    os.makedirs(workspace, exist_ok=True)

    created = {'projects': 0, 'tickets': 0, 'manual_chats': 0, 'articles': 0, 'wiki_pages': 0,
               'images': 0, 'todos': 0, 'demands': 0, 'automations': 0, 'memories': 0,
               'routes': 0, 'r5c2_chats': 0}
    skipped = {'projects': 0, 'tickets': 0, 'manual_chats': 0, 'articles': 0, 'wiki_pages': 0,
               'images': 0, 'todos': 0, 'demands': 0, 'automations': 0, 'memories': 0,
               'routes': 0, 'r5c2_chats': 0}

    # ── 1) 项目：按 name upsert（save_project 自身幂等，但先查避免反复写）──
    existing_projects = {p.get('name') for p in (_data(http_json(svc + '/api/traveler/projects')) or [])}
    for name, subdir in PROJECTS:
        if name in existing_projects:
            skipped['projects'] += 1
            continue
        path = os.path.join(workspace, subdir)
        os.makedirs(path, exist_ok=True)
        http_json(svc + '/api/traveler/projects', {'name': name, 'path': path})
        created['projects'] += 1

    # ── 2) 工单：需求 + 工单（按需求标题幂等）──
    existing_demands = {d.get('title') for d in (_data(http_json(svc + '/api/traveler/demands')) or [])}
    for title in DEMANDS:
        if title in existing_demands:
            skipped['tickets'] += 1
            continue
        demand = _data(http_json(svc + '/api/traveler/demands', {'title': title, 'body': 'R0 造数'}) )
        http_json(svc + '/api/traveler/tickets', {
            'demand_id': demand['id'],
            'route': 'bugfix_v5',
            'workspace': workspace,
            'route_mode': 'fixed',
        })
        created['tickets'] += 1

    # ── 3) 手工会话：直插 sqlite（ticket_id=NULL 即手工，project 关联项目）──
    db_path = os.path.join(svc_home, 'traveler.db')
    if not os.path.isfile(db_path):
        print('[factory] 未找到 traveler.db：%s' % db_path, file=sys.stderr)
        return 2
    con = sqlite3.connect(db_path, timeout=10)
    row = con.execute(
        'SELECT id FROM traveler_chat WHERE id=?', (MANUAL_CHAT_ID,)).fetchone()
    if row is None:
        now = '2026-11-10T10:00:00'
        con.execute(
            'INSERT INTO traveler_chat'
            ' (id, ticket_id, project, step, role_id, dsh_session_id, status,'
            '  started_at, finished_at)'
            " VALUES (?, NULL, 'alpha', '', 'dispatch', 'dsh-r0-man', 'done', ?, ?)",
            (MANUAL_CHAT_ID, now, now))
        con.execute(
            'INSERT OR REPLACE INTO traveler_event (chat_id, seq, type, payload, ts)'
            ' VALUES (?, 1, ?, ?, ?)',
            (MANUAL_CHAT_ID, 'text',
             json.dumps({'role': 'user', 'text': 'R0 工厂手工会话'}, ensure_ascii=False), now))
        created['manual_chats'] += 1
    else:
        skipped['manual_chats'] += 1
    con.commit()
    con.close()

    # ── 3.5) R3b 四类工单（§16.3.5）：queued / working / person_answer / closed 各 ≥1 ──
    # 只碰新建工单（按需求标题判重幂等）；执行中工单的会话/事件直插 sqlite，不真跑 DSH。
    r3b_working_tid = None
    for r3b_title, kind in R3B_TICKETS:
        if r3b_title in existing_demands:
            skipped['tickets'] += 1
            continue
        demand = _data(http_json(svc + '/api/traveler/demands',
                                 {'title': r3b_title, 'body': 'R3b 造数'}))
        ticket = _data(http_json(svc + '/api/traveler/tickets', {
            'demand_id': demand['id'],
            'route': 'bugfix_v5',
            'workspace': workspace,
            'route_mode': 'fixed',
        }))
        tid = ticket['id']
        if kind == 'working':
            r3b_working_tid = tid
            _patch_ticket_md(svc_home, tid, {'current_step': '制作'}, insert_block=(
                "assignment:\n"
                "  id: as_r3b_exec\n"
                "  chat_id: '" + R3B_EXEC_CHAT + "'\n"
                "  state: running\n"
                "  started_at: '" + R3B_TS + "'\n"
                "  ended_at: ''\n"
                "  end_reason: ''"
            ))
        elif kind == 'person_answer':
            _patch_ticket_md(svc_home, tid, replace_lines={
                'attention: []': (
                    "attention:\n"
                    "- id: att_r3b_human\n"
                    "  step: 提出\n"
                    "  kind: ask\n"
                    "  question: 是否保留旧接口？\n"
                    "  options: [保留, 删除]\n"
                    "  asked_by: mcp\n"
                    "  asked_at: '" + R3B_TS + "'\n"
                    "  resolved_by: null\n"
                    "  resolved_at: null"
                )
            })
        elif kind == 'person_answer_empty':
            _patch_ticket_md(svc_home, tid, replace_lines={
                'attention: []': (
                    "attention:\n"
                    "- id: att_r3b_human_empty\n"
                    "  step: 提出\n"
                    "  kind: ask\n"
                    "  question: 是否继续推进？\n"
                    "  options: []\n"
                    "  asked_by: mcp\n"
                    "  asked_at: '" + R3B_TS + "'\n"
                    "  resolved_by: null\n"
                    "  resolved_at: null"
                )
            })
        elif kind == 'closed':
            _patch_ticket_md(svc_home, tid, {
                'status': 'verified',
                'finished_at': "'" + R3B_TS + "'",
            })
        created['tickets'] += 1

    if r3b_working_tid:
        con = sqlite3.connect(db_path, timeout=10)
        con.execute(
            'INSERT OR REPLACE INTO traveler_chat'
            ' (id, ticket_id, step, role_id, status, started_at, finished_at,'
            '  tokens_in, tokens_out) VALUES (?,?,?,?,?,?,?,?,?)',
            (R3B_EXEC_CHAT, r3b_working_tid, '制作', 'developer', 'running',
             R3B_TS, '', 128, 64))
        for seq, etype, payload in [
            (1, 'text', {'role': 'user', 'text': '执行 制作'}),
            (2, 'tool_call', {'name': 'edit_file', 'args': {'path': 'src/app.py'}}),
            (3, 'tool_result', {'ok': True, 'output': '已写入 src/app.py'}),
        ]:
            con.execute(
                'INSERT OR REPLACE INTO traveler_event (chat_id, seq, type, payload, ts)'
                ' VALUES (?,?,?,?,?)',
                (R3B_EXEC_CHAT, seq, etype,
                 json.dumps(payload, ensure_ascii=False),
                 R3B_TS[:-2] + '%02d' % seq))
        con.commit()
        con.close()

    # ── 3.6) R4a 会话详情（§17.7）：四条会话挂一张独立工单，直插 sqlite 幂等 ──
    r4a_tid = None
    if 'R4a 会话详情' not in existing_demands:
        demand = _data(http_json(svc + '/api/traveler/demands',
                                 {'title': 'R4a 会话详情', 'body': 'R4a 造数'}))
        ticket = _data(http_json(svc + '/api/traveler/tickets', {
            'demand_id': demand['id'],
            'route': 'bugfix_v5',
            'workspace': workspace,
            'route_mode': 'fixed',
        }))
        r4a_tid = ticket['id']
        created['tickets'] += 1
    else:
        items = (_data(http_json(svc + '/api/traveler/tickets?limit=200')) or {}).get('items', [])
        for t in items:
            if t.get('title') == 'R4a 会话详情':
                r4a_tid = t['id']
                break
        skipped['tickets'] += 1

    if r4a_tid:
        con = sqlite3.connect(db_path, timeout=10)
        for cid, step, status, verdict, verdict_raw, started, finished, events in R4A_CHATS:
            con.execute(
                'INSERT OR REPLACE INTO traveler_chat'
                ' (id, ticket_id, step, role_id, status, verdict, verdict_raw,'
                '  started_at, finished_at, tokens_in, tokens_out)'
                ' VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                (cid, r4a_tid, step, 'developer', status, verdict, verdict_raw,
                 started, finished, 128, 64))
            for seq, etype, payload in events:
                con.execute(
                    'INSERT OR REPLACE INTO traveler_event (chat_id, seq, type, payload, ts)'
                    ' VALUES (?,?,?,?,?)',
                    (cid, seq, etype, json.dumps(payload, ensure_ascii=False),
                     R4A_TS[:-2] + '%02d' % seq))
        con.commit()
        con.close()

    # ── 3.7) R5c2 坏路线（A3）：写一条「有制作无检验」的坏路线进 routes/ ──
    routes_dir = os.path.join(svc_home, 'routes')
    os.makedirs(routes_dir, exist_ok=True)
    bad_route_path = os.path.join(routes_dir, 'r5c2_bad.yaml')
    if os.path.isfile(bad_route_path):
        skipped['routes'] += 1
    else:
        with open(bad_route_path, 'w', encoding='utf-8') as f:
            f.write(R5C2_BAD_ROUTE_YAML)
        created['routes'] += 1

    # ── 3.8) R5c2 两条会话（A5）：手工（ticket_id=NULL）直插 sqlite，不同 status/step ──
    con = sqlite3.connect(db_path, timeout=10)
    for cid, step, role_id, status, verdict, started, finished, events in R5C2_CHATS:
        row = con.execute(
            'SELECT id FROM traveler_chat WHERE id=?', (cid,)).fetchone()
        if row is not None:
            skipped['r5c2_chats'] += 1
            continue
        project = 'alpha' if cid == 'csR5C2_A' else 'beta'
        con.execute(
            'INSERT INTO traveler_chat'
            ' (id, ticket_id, project, step, role_id, status, verdict,'
            '  started_at, finished_at, tokens_in, tokens_out)'
            ' VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (cid, project, step, role_id, status, verdict, started, finished, 64, 32))
        for seq, etype, payload in events:
            con.execute(
                'INSERT OR REPLACE INTO traveler_event (chat_id, seq, type, payload, ts)'
                ' VALUES (?,?,?,?,?)',
                (cid, seq, etype, json.dumps(payload, ensure_ascii=False),
                 '2026-11-11T12:%02d:%02d' % (seq, seq)))
        created['r5c2_chats'] += 1
    con.commit()
    con.close()

    # ── 4) 文章：写入 ARTICLE_PATH 的 .md（文件型，按文件名幂等）──
    init = _data(http_json(plw + '/api/article/init-paths', {}))
    article_path = init.get('article_path') if init else None
    if not article_path:
        print('[factory] 未取得 article_path', file=sys.stderr)
        return 2
    os.makedirs(article_path, exist_ok=True)
    for title in R1_ARTICLES:
        fpath = os.path.join(article_path, title + '.md')
        if os.path.isfile(fpath):
            skipped['articles'] += 1
            continue
        with open(fpath, 'w', encoding='utf-8') as f:
            f.write(_article_body(title))
        created['articles'] += 1

    # ── 5) 知识库：确保 wiki 目录存在（approve 会写 index.md），再直插 wiki_page ──
    wiki_root = os.path.join(os.path.dirname(article_path), 'wiki')
    os.makedirs(wiki_root, exist_ok=True)
    os.makedirs(os.path.join(wiki_root, 'concepts'), exist_ok=True)
    os.makedirs(os.path.join(wiki_root, 'queries'), exist_ok=True)

    wiki_result = _seed_wiki(plw_db_path)
    if wiki_result is None:
        return 2
    created['wiki_pages'], skipped['wiki_pages'] = wiki_result

    # ── 6) 图片：直写 <tmp>/resource/img/<子目录>/（根由 article_path 反推）──
    image_root = os.path.join(os.path.dirname(article_path), 'img')
    image_dir = os.path.join(image_root, R2B_IMAGE_DIR)
    os.makedirs(image_dir, exist_ok=True)
    png = _png_bytes()
    for name in R2B_IMAGES:
        fpath = os.path.join(image_dir, name)
        if os.path.isfile(fpath):
            skipped['images'] += 1
            continue
        with open(fpath, 'wb') as f:
            f.write(png)
        created['images'] += 1

    # ── 7) 待办：POST /api/todos，第三条 PUT done=true ──
    existing_todos = {t.get('title') for t in (_data(http_json(plw + '/api/todos')) or [])}
    for title in R2B_TODOS:
        if title in existing_todos:
            skipped['todos'] += 1
            continue
        http_json(plw + '/api/todos', {'title': title})
        created['todos'] += 1
    todo_items = _data(http_json(plw + '/api/todos')) or []
    for t in todo_items:
        if t.get('title') == R2B_TODO_DONE and not t.get('done'):
            http_json(plw + '/api/todos/%d' % t['id'], {'done': True}, method='PUT')

    # ── 8) 需求：POST /api/traveler/demands（走 svc）──
    existing_r2b_demands = {d.get('title') for d in (_data(http_json(svc + '/api/traveler/demands')) or [])}
    for title in R2B_DEMANDS:
        if title in existing_r2b_demands:
            skipped['demands'] += 1
            continue
        http_json(svc + '/api/traveler/demands', {'title': title, 'body': 'R2b 造数需求'})
        created['demands'] += 1

    # ── 9) 自动化：POST /api/automation/tasks（1 启用 1 停用）──
    existing_tasks = {t.get('name') for t in (_data(http_json(plw + '/api/automation/tasks')) or [])}
    for name, prompt, is_active in R2B_AUTOMATIONS:
        if name in existing_tasks:
            skipped['automations'] += 1
            continue
        http_json(plw + '/api/automation/tasks', {'name': name, 'prompt': prompt, 'is_active': is_active})
        created['automations'] += 1

    # ── 10) 记忆：POST /api/memory/remember（固定 slug 幂等）──
    memory_resp = _data(http_json(plw + '/api/memory/list')) or {}
    existing_memories = {m.get('slug') for m in (memory_resp.get('items') or [])}
    for slug, kind, body in R2B_MEMORIES:
        if slug in existing_memories:
            skipped['memories'] += 1
            continue
        http_json(plw + '/api/memory/remember', {'body': body, 'kind': kind, 'slug': slug})
        created['memories'] += 1

    print('[factory] 完成：created=%s skipped=%s' % (json.dumps(created, ensure_ascii=False),
                                                     json.dumps(skipped, ensure_ascii=False)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
