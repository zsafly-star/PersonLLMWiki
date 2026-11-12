"""MCP 八工具业务面测试（v1.5.0 P2 · R2.2/R2.5，判据 A4/A5/A13 + §12.3；
v1.5.1 P1 · D11 七 → 八，+traveler_propose，计数断言明账改动）。

覆盖：
- A4  traveler_context ≤4 KiB（真实长度断言）+ D14 裁剪（body>300 记 truncated）
- A5  traveler_verdict 独立检验角色校验（专检无制作签 → ROLE_VIOLATION 零写入，
      sha256 断言）；补制作签后 pass 落盘（sign 签 + transition 带 tid + chat done）
- A5-反 TICKET_NOT_FOUND / STEP_NOT_FOUND / VERDICT_INVALID / NOT_AWAITING_RUN
      各态零写入（文件哈希断言）
- A13 分组暴露：working → core+run+inspect；person_answer → core+inspect；
      core 三件两态都在；元工具 invoke 能调到未暴露工具；SSE 下发 list_changed
- D16 attention 形状（att_ 前缀 / resolved_* 可空）+ 幂等 + options 截断
- §12.3 老工单无 attention/attachments 字段 → 读回 []
"""
import hashlib
import json
import os

import yaml

from settings import Config
from domain import store
from runtime import dispatch, session_driver
from mcp_server import groups
from mcp_server.tools import ToolError

ROLE_IDS = ['proposer', 'developer', 'inspector', 'system']
ROLE_NAMES = {
    'proposer': '提出方', 'developer': '开发方',
    'inspector': '专检方', 'system': '系统',
}

BUGFIX_V3_STEPS = [
    {'id': '提出', 'type': '开卡', 'role': 'proposer',
     'exit': '齐全', 'on': {'pass': '制作', 'fail': '提出', 'need_human': 'pause'}},
    {'id': '制作', 'type': '制作', 'role': 'developer', 'gate': ['pytest'],
     'on': {'pass': '自检', 'fail': '提出'}},
    {'id': '自检', 'type': '自检', 'role': 'developer',
     'on': {'pass': '专检', 'fail': '制作'}},
    {'id': '专检', 'type': '检验', 'role': 'inspector',
     'on': {'pass': '收口', 'fail': '制作', 'rework': '制作', 'need_human': 'pause'}},
    {'id': '收口', 'type': '收口', 'role': 'system',
     'on': {'pass': 'done', 'fail': '专检'}},
]


def _write_role(role_id, prompt=None):
    d = os.path.join(Config.TRAVELER_PATH, 'roles')
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, role_id + '.yaml'), 'w', encoding='utf-8') as f:
        yaml.safe_dump({
            'id': role_id, 'name': ROLE_NAMES[role_id],
            'prompt': prompt or ('角色规范-%s' % role_id),
            'can_read': [], 'can_write': [], 'forbidden': [], 'skills_allowed': [],
        }, f, allow_unicode=True, sort_keys=False)


def _write_route(name, steps):
    d = os.path.join(Config.TRAVELER_PATH, 'routes')
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name + '.yaml'), 'w', encoding='utf-8') as f:
        yaml.safe_dump({
            'route': name, 'version': 3, 'title': name,
            'workspace_required': True, 'steps': steps,
        }, f, allow_unicode=True, sort_keys=False)


def _seed(prompt_developer=None):
    for rid in ROLE_IDS:
        _write_role(rid, prompt=(prompt_developer if rid == 'developer' else None))
    _write_route('bugfix', BUGFIX_V3_STEPS)


def _create_demand(client, title='修复登录超时', body=''):
    resp = client.post('/api/traveler/demands', json={'title': title, 'body': body})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()['data']


def _create_ticket(client, demand_id, route='bugfix', workspace='D:/repo/x'):
    resp = client.post('/api/traveler/tickets', json={
        'demand_id': demand_id, 'route': route, 'workspace': workspace})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()['code'] == 200, resp.get_json()
    return resp.get_json()['data']


# ─── /mcp tools/call helpers ──────────────────────────────────

def _rpc(client, method, params, sid=None, request_id=1):
    headers = {'Content-Type': 'application/json'}
    if sid:
        headers['Mcp-Session-Id'] = sid
    body = {'jsonrpc': '2.0', 'id': request_id, 'method': method, 'params': params}
    return client.post('/mcp', data=json.dumps(body), headers=headers)


def _init(client):
    resp = _rpc(client, 'initialize', {
        'protocolVersion': '2025-06-18', 'capabilities': {},
        'clientInfo': {'name': 't', 'version': '0'}})
    assert resp.status_code == 200
    return resp.headers.get('Mcp-Session-Id')


def _call(client, name, arguments, sid=None):
    """tools/call 一个工具 → (structuredContent, isError)。"""
    resp = _rpc(client, 'tools/call', {'name': name, 'arguments': arguments}, sid=sid)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    result = resp.get_json()['result']
    return result['structuredContent'], result['isError']


def _expect_ok(client, name, arguments, sid=None):
    data, is_error = _call(client, name, arguments, sid=sid)
    assert not is_error, data
    return data


def _expect_err(client, name, arguments, code):
    data, is_error = _call(client, name, arguments)
    assert is_error, data
    assert data['code'] == code, data
    return data


# ─── 播种：把工单推到某工序并挂 running chat ─────────────────

def _move_ticket(ticket_id, step, status='running'):
    tk = store.load_ticket(ticket_id)
    tk['current_step'] = step
    tk['status'] = status
    store.save_ticket(tk)
    return tk


def _add_signature(ticket_id, step, role, kind, verdict, chat='cs001',
                   note='', at='2026-11-01T09:00:00'):
    tk = store.load_ticket(ticket_id)
    tk.setdefault('signatures', []).append({
        'step': step, 'role': role, 'kind': kind, 'at': at, 'by': role,
        'dur': 60, 'chat': chat, 'verdict': verdict,
        'evidence': ['x#L1'], 'note': note, 'reason': note,
    })
    store.save_ticket(tk)


def _running_chat(app, ticket_id, step, role_id):
    with app.app_context():
        return session_driver.create_chat(
            ticket_id, step=step, role_id=role_id, status='running')


def _digest(ticket_id):
    """工单文件 sha256（「零写入」判据用真实哈希，不接受只看返回码）。"""
    path = store.ticket_path(ticket_id)
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def _counts(ticket_id):
    tk = store.load_ticket(ticket_id)
    return (len(tk.get('signatures', [])), len(tk.get('transitions', [])),
            len(tk.get('attention', [])), len(tk.get('attachments', [])))


def _size(obj):
    return len(json.dumps(obj, ensure_ascii=False).encode('utf-8'))


# ─── A4：traveler_context ≤4 KiB + D14 裁剪 ───────────────────

class TestContextA4:
    def test_body_over_300_marks_truncated(self, client_full):
        """A4：万正字需求正文 → body 摘要 ≤300、truncated=true、
        truncated_fields 含 demand.body、整段正文不出现、整体 ≤4 KiB。"""
        _seed()
        body = '甲' * 10000
        d = _create_demand(client_full, body=body)
        t = _create_ticket(client_full, d['id'])
        _move_ticket(t['id'], '制作')

        result = _expect_ok(client_full, 'traveler_context',
                            {'ticket_id': t['id'], 'step': '制作'})

        assert _size(result) <= 4096                      # 真实长度断言
        assert result['truncated'] is True
        assert 'demand.body' in result['truncated_fields']
        assert len(result['demand']['body_summary']) <= 300
        full_text = json.dumps(result, ensure_ascii=False)
        assert '甲' * 400 not in full_text                # 无整段正文
        # 关键字段齐（§12.2①）
        assert result['ticket']['id'] == t['id']
        assert result['route_step']['id'] == '制作'
        assert result['role']['id'] == 'developer'
        assert result['gate'] == ['pytest']
        assert isinstance(result['last_rejections'], list)

    def test_hard_cap_with_long_everything(self, client_full):
        """A4 极端：长正文 + 长角色规范 + 多条退回 → 整体仍 ≤4 KiB。"""
        _seed(prompt_developer='角色规范-开发方。' + '细则' * 800)  # ~2400 字
        d = _create_demand(client_full, body='乙' * 10000)
        t = _create_ticket(client_full, d['id'])
        _move_ticket(t['id'], '制作')
        for i in range(8):  # 多条退回记录
            _add_signature(t['id'], '制作', 'developer', 'fail', 'fail',
                           chat='cs00%d' % i, note='退回原因-%d-细节补充说明' % i)

        result = _expect_ok(client_full, 'traveler_context',
                            {'ticket_id': t['id'], 'step': '制作'})
        assert _size(result) <= 4096
        assert result['truncated'] is True
        assert 'demand.body' in result['truncated_fields']
        assert 'role.prompt' in result['truncated_fields']
        assert len(result['role']['prompt']) <= 800

    def test_small_ticket_not_truncated(self, client_full):
        """A4 反：常规工单 → truncated=false、退回记录带 reason。"""
        _seed()
        d = _create_demand(client_full, body='常规正文')
        t = _create_ticket(client_full, d['id'])
        _move_ticket(t['id'], '制作')
        _add_signature(t['id'], '制作', 'developer', 'fail', 'fail',
                       note='测试没绿')

        result = _expect_ok(client_full, 'traveler_context',
                            {'ticket_id': t['id'], 'step': '制作'})
        assert result['truncated'] is False
        assert result['demand']['body_summary'] == '常规正文'
        assert result['last_rejections'][0]['verdict'] == 'fail'
        assert '测试没绿' in result['last_rejections'][0]['reason']

    def test_context_not_found_errors_zero_write(self, client_full):
        """A4 反：假工单/假工序 → TICKET_NOT_FOUND / STEP_NOT_FOUND。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        before = _digest(t['id'])

        _expect_err(client_full, 'traveler_context',
                    {'ticket_id': 'T999', 'step': '制作'}, 'TICKET_NOT_FOUND')
        _expect_err(client_full, 'traveler_context',
                    {'ticket_id': t['id'], 'step': '不存在的工序'},
                    'STEP_NOT_FOUND')
        assert _digest(t['id']) == before

    def test_role_constraints_in_context_not_prompt(self, client_full):
        """R3.7②：forbidden/can_write/skills_allowed 进 traveler_context.role
        （结构化）；build_prompt 不回填（取舍断言——prompt 保持 ≤2 KiB）。"""
        _seed()
        # developer 补上真实约束字段
        role_path = os.path.join(Config.TRAVELER_PATH, 'roles', 'developer.yaml')
        with open(role_path, 'w', encoding='utf-8') as f:
            yaml.safe_dump({
                'id': 'developer', 'name': '开发方', 'prompt': '角色规范-developer',
                'can_read': ['src/**'],
                'can_write': ['src/**', 'tests/**'],
                'forbidden': ['不得改动 desktop.spec'],
                'skills_allowed': ['superpowers'],
            }, f, allow_unicode=True, sort_keys=False)
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        _move_ticket(t['id'], '制作')

        result = _expect_ok(client_full, 'traveler_context',
                            {'ticket_id': t['id'], 'step': '制作'})
        role = result['role']
        assert role['id'] == 'developer'
        assert role['can_write'] == ['src/**', 'tests/**']
        assert role['forbidden'] == ['不得改动 desktop.spec']
        assert role['skills_allowed'] == ['superpowers']

        # 取舍的另一半：build_prompt 不内联约束
        tk = store.load_ticket(t['id'])
        route = store.load_route(tk['route'])
        step_def = store.find_step(route, '制作')
        prompt = session_driver.build_prompt(tk, route, step_def,
                                             store.load_role('developer'))
        assert 'desktop.spec' not in prompt
        assert 'can_write' not in prompt


# ─── A5：traveler_verdict 独立检验 + 零写入 ───────────────────

class TestVerdictA5:
    def _setup_inspect_ticket(self, app, client):
        """建票 → 推到专检（不签制作）→ 挂专检 running chat。"""
        _seed()
        d = _create_demand(client)
        t = _create_ticket(client, d['id'])
        _add_signature(t['id'], '提出', 'proposer', 'sign', 'pass')
        _add_signature(t['id'], '制作', 'developer', 'sign', 'pass')
        _add_signature(t['id'], '自检', 'developer', 'sign', 'pass')
        _move_ticket(t['id'], '专检')
        chat = _running_chat(app, t['id'], '专检', 'inspector')
        return t, chat

    def test_role_violation_when_no_make_sign(self, app_full, client_full):
        """A5 正判据（反面路径）：专检时制作签被抹（模拟越权/乱序）→
        ROLE_VIOLATION 且工单文件 sha256 前后一致、条目数不变。"""
        t, chat = self._setup_inspect_ticket(app_full, client_full)
        # 抹掉制作 sign 签（模拟「上一道制作尚无制作签」）
        tk = store.load_ticket(t['id'])
        tk['signatures'] = [s for s in tk['signatures']
                            if not (s.get('step') == '制作'
                                    and s.get('kind') == 'sign')]
        store.save_ticket(tk)

        before = _digest(t['id'])
        counts = _counts(t['id'])
        data = _expect_err(client_full, 'traveler_verdict', {
            'ticket_id': t['id'], 'step': '专检', 'verdict': 'pass',
            'summary': '通过', 'evidence': ['x#L1'], 'chat_id': chat['id'],
        }, 'ROLE_VIOLATION')
        assert '制作' in data['message']
        assert _digest(t['id']) == before          # 零写入：文件哈希断言
        assert _counts(t['id']) == counts

    def test_role_violation_same_role(self, app_full, client_full):
        """A5：制作签与检验同角色 → ROLE_VIOLATION（不满足独立检验）。"""
        t, chat = self._setup_inspect_ticket(app_full, client_full)
        # 制作签改成 inspector 角色
        tk = store.load_ticket(t['id'])
        for s in tk['signatures']:
            if s.get('step') == '制作' and s.get('kind') == 'sign':
                s['role'] = s['by'] = 'inspector'
        store.save_ticket(tk)

        before = _digest(t['id'])
        _expect_err(client_full, 'traveler_verdict', {
            'ticket_id': t['id'], 'step': '专检', 'verdict': 'pass',
            'summary': '通过', 'evidence': ['x#L1'], 'chat_id': chat['id'],
        }, 'ROLE_VIOLATION')
        assert _digest(t['id']) == before

    def test_verdict_pass_records_all(self, app_full, client_full):
        """A5 正：制作签在（role=developer≠inspector）→ pass 落盘：
        sign 签 + transition 带 tid + current_step 推进 + chat done。"""
        t, chat = self._setup_inspect_ticket(app_full, client_full)
        make_sigs = [s for s in store.load_ticket(t['id'])['signatures']
                     if s.get('step') == '制作' and s.get('kind') == 'sign']
        assert make_sigs and make_sigs[-1]['role'] == 'developer'

        result = _expect_ok(client_full, 'traveler_verdict', {
            'ticket_id': t['id'], 'step': '专检', 'verdict': 'pass',
            'summary': '专检通过', 'evidence': ['x#L2'], 'chat_id': chat['id'],
        })
        assert result['recorded'] is True
        assert result['next_step'] == '收口'
        assert result['transition_id'].startswith('t')

        tk = store.load_ticket(t['id'])
        assert tk['current_step'] == '收口'
        sig = tk['signatures'][-1]
        assert (sig['step'], sig['kind'], sig['verdict'], sig['role']) == \
            ('专检', 'sign', 'pass', 'inspector')
        tr = tk['transitions'][-1]
        assert tr['tid'] == result['transition_id']
        assert (tr['from_step'], tr['to_step'], tr['verdict']) == \
            ('专检', '收口', 'pass')
        with app_full.app_context():
            c = session_driver.get_chat(chat['id'])
        assert c['status'] == 'done' and c['verdict'] == 'pass'

    def test_invalid_and_not_awaiting_zero_write(self, app_full, client_full):
        """A5-反：VERDICT_INVALID / STEP_NOT_FOUND / TICKET_NOT_FOUND /
        NOT_AWAITING_RUN（工序不对·chat 属他单·无 running 且无 chat_id），
        每条都是零写入。"""
        _seed()
        d1 = _create_demand(client_full)
        ta = _create_ticket(client_full, d1['id'])
        _move_ticket(ta['id'], '制作')  # current_step=制作
        chat_a = _running_chat(app_full, ta['id'], '制作', 'developer')

        d2 = _create_demand(client_full, title='另一张')
        tb = _create_ticket(client_full, d2['id'])
        _move_ticket(tb['id'], '制作')

        base = {'ticket_id': ta['id'], 'step': '制作',
                'summary': 's', 'evidence': ['x#L1']}

        before = _digest(ta['id'])
        counts = _counts(ta['id'])
        # verdict 非法
        _expect_err(client_full, 'traveler_verdict',
                    dict(base, verdict='maybe', chat_id=chat_a['id']),
                    'VERDICT_INVALID')
        # 工序不在路线
        _expect_err(client_full, 'traveler_verdict',
                    dict(base, verdict='pass', step='没有这步',
                         chat_id=chat_a['id']), 'STEP_NOT_FOUND')
        # 工单不存在
        _expect_err(client_full, 'traveler_verdict',
                    dict(base, ticket_id='T999', verdict='pass'),
                    'TICKET_NOT_FOUND')
        # current_step 不是该步（用票 B：无 running chat 也无 chat_id 双触发）
        _expect_err(client_full, 'traveler_verdict',
                    {'ticket_id': tb['id'], 'step': '自检', 'verdict': 'pass',
                     'summary': 's', 'evidence': ['x#L1']}, 'NOT_AWAITING_RUN')
        # chat 属于票 A 的制作，却对票 B 报结论
        _expect_err(client_full, 'traveler_verdict',
                    {'ticket_id': tb['id'], 'step': '制作', 'verdict': 'pass',
                     'summary': 's', 'evidence': ['x#L1'],
                     'chat_id': chat_a['id']}, 'NOT_AWAITING_RUN')
        # 无 chat_id 且该工序没有 running chat（先关掉 A 的 running）
        with app_full.app_context():
            session_driver.mark_chat(chat_a['id'], 'done', verdict='pass')
        _expect_err(client_full, 'traveler_verdict',
                    dict(base, verdict='pass'), 'NOT_AWAITING_RUN')

        assert _digest(ta['id']) == before
        assert _counts(ta['id']) == counts


# ─── D16：traveler_ask_human ─────────────────────────────────

class TestAskHuman:
    def _ticket(self, client):
        _seed()
        d = _create_demand(client)
        t = _create_ticket(client, d['id'])
        _move_ticket(t['id'], '制作')
        return t

    def test_question_required_zero_write(self, client_full):
        t = self._ticket(client_full)
        before = _digest(t['id'])
        _expect_err(client_full, 'traveler_ask_human',
                    {'ticket_id': t['id'], 'step': '制作', 'question': '  '},
                    'QUESTION_REQUIRED')
        assert _digest(t['id']) == before

    def test_attention_shape_and_idempotent(self, client_full):
        """D16：形状定死（att_ 前缀/resolved_* 可空）；同工序未决 → 幂等。"""
        t = self._ticket(client_full)
        r1 = _expect_ok(client_full, 'traveler_ask_human', {
            'ticket_id': t['id'], 'step': '制作', 'question': '走哪条分支？',
            'options': ['A', 'B'], 'chat_id': 'cs001'})
        assert r1['attention_id'].startswith('att_')
        assert len(r1['attention_id']) == len('att_') + 8

        att = store.load_ticket(t['id'])['attention']
        assert len(att) == 1
        a = att[0]
        assert set(a) == {'id', 'step', 'question', 'options', 'asked_by',
                          'asked_at', 'resolved_by', 'resolved_at'}
        assert (a['step'], a['question'], a['options']) == \
            ('制作', '走哪条分支？', ['A', 'B'])
        assert a['asked_by'] == 'cs001' and a['asked_at']
        assert a['resolved_by'] is None and a['resolved_at'] is None

        # 幂等：同工序再问 → 同一条，不新增
        r2 = _expect_ok(client_full, 'traveler_ask_human', {
            'ticket_id': t['id'], 'step': '制作', 'question': '换个问题'})
        assert r2['attention_id'] == r1['attention_id']
        assert len(store.load_ticket(t['id'])['attention']) == 1

    def test_options_truncated_to_8(self, client_full):
        t = self._ticket(client_full)
        r = _expect_ok(client_full, 'traveler_ask_human', {
            'ticket_id': t['id'], 'step': '制作', 'question': 'q',
            'options': ['o%d' % i for i in range(10)]})
        assert r.get('options_truncated') is True
        a = store.load_ticket(t['id'])['attention'][0]
        assert a['options'] == ['o%d' % i for i in range(8)]


# ─── traveler_attach（全有全无） ─────────────────────────────

class TestAttach:
    def _ticket(self, client):
        _seed()
        d = _create_demand(client)
        return _create_ticket(client, d['id'])

    def test_all_or_nothing(self, client_full, tmp_path):
        t = self._ticket(client_full)
        good = tmp_path / 'report.md'
        good.write_text('x', encoding='utf-8')
        before = _digest(t['id'])

        _expect_err(client_full, 'traveler_attach', {
            'ticket_id': t['id'], 'step': '制作',
            'paths': [str(good), 'D:/no/such/file.txt']}, 'PATH_NOT_FOUND')
        assert _digest(t['id']) == before          # 全有全无：一条都不写
        assert store.load_ticket(t['id'])['attachments'] == []

    def test_empty_paths(self, client_full):
        t = self._ticket(client_full)
        _expect_err(client_full, 'traveler_attach', {
            'ticket_id': t['id'], 'step': '制作', 'paths': []},
            'PATH_NOT_FOUND')

    def test_attach_and_dedupe(self, client_full, tmp_path):
        t = self._ticket(client_full)
        f1 = tmp_path / 'a.txt'
        f2 = tmp_path / 'b.txt'
        f1.write_text('1', encoding='utf-8')
        f2.write_text('2', encoding='utf-8')

        r = _expect_ok(client_full, 'traveler_attach', {
            'ticket_id': t['id'], 'step': '制作', 'paths': [str(f1), str(f2)]})
        assert r['attached'] == 2
        att = store.load_ticket(t['id'])['attachments']
        assert [(a['step'], os.path.basename(a['path'])) for a in att] == \
            [('制作', 'a.txt'), ('制作', 'b.txt')]
        assert att[0]['by'] == 'mcp' and att[0]['at']

        r2 = _expect_ok(client_full, 'traveler_attach', {
            'ticket_id': t['id'], 'step': '制作', 'paths': [str(f1)]})
        assert r2['attached'] == 0                  # 去重：不重复登记
        assert len(store.load_ticket(t['id'])['attachments']) == 2

    def test_attach_by_chat_id_or_mcp(self, app_full, client_full, tmp_path):
        """R3.7④：带 chat_id → attachments[].by=chat_id；不带 → 'mcp'（老客户端）。"""
        t = self._ticket(client_full)
        chat = _running_chat(app_full, t['id'], '制作', 'developer')
        f1 = tmp_path / 'a.txt'
        f2 = tmp_path / 'b.txt'
        f1.write_text('1', encoding='utf-8')
        f2.write_text('2', encoding='utf-8')

        r1 = _expect_ok(client_full, 'traveler_attach', {
            'ticket_id': t['id'], 'step': '制作', 'paths': [str(f1)],
            'chat_id': chat['id']})
        assert r1['attached'] == 1
        r2 = _expect_ok(client_full, 'traveler_attach', {
            'ticket_id': t['id'], 'step': '制作', 'paths': [str(f2)]})
        assert r2['attached'] == 1
        att = store.load_ticket(t['id'])['attachments']
        assert att[0]['by'] == chat['id']
        assert att[1]['by'] == 'mcp'


# ─── traveler_status / next_step / rejections ────────────────

class TestStatusNextRejections:
    def _ticket(self, app, client):
        _seed()
        d = _create_demand(client)
        t = _create_ticket(client, d['id'])
        _move_ticket(t['id'], '制作')
        chat = _running_chat(app, t['id'], '制作', 'developer')
        return t, chat

    def test_status_shape_and_stage_keys(self, app_full, client_full):
        """D24（P3）：增补 stage*（与 ticket_status 并存一版）；
        running_chat_id / awaiting_human / attention_count。"""
        t, chat = self._ticket(app_full, client_full)

        s = _expect_ok(client_full, 'traveler_status', {'ticket_id': t['id']})
        assert s['ticket_id'] == t['id']
        assert s['current_step'] == '制作'
        assert s['running_chat_id'] == chat['id']
        assert s['awaiting_human'] is False
        assert s['attention_count'] == 0
        assert s['updated_at']
        # P3/D24：stage 三键来自 stage()（本造数无 assignment → queued；
        # running_chat_id 与 stage 并存不矛盾，兜底只在 assignment 脏值分支生效）
        assert s['stage'] == 'queued'
        assert s['stage_label'] == '排队中'
        assert 'stage_since' in s

        _expect_ok(client_full, 'traveler_ask_human', {
            'ticket_id': t['id'], 'step': '制作', 'question': 'q?'})

        s2 = _expect_ok(client_full, 'traveler_status', {'ticket_id': t['id']})
        assert s2['awaiting_human'] is True
        assert s2['attention_count'] == 1
        assert s2['stage'] == 'person_answer'

    def test_next_step_after_current(self, client_full):
        """⑤：current_step 之后的下一道无签工序（新票 → 制作，带门槛）。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        assert store.load_ticket(t['id'])['current_step'] == '提出'

        r = _expect_ok(client_full, 'traveler_next_step', {'ticket_id': t['id']})
        assert r['step'] == '制作'
        assert r['role_id'] == 'developer'
        assert r['gate'] == ['pytest']

        # 收口已签（skip）→ 跳过它；自检未签 → 仍指向自检后的下一道
        _add_signature(t['id'], '制作', 'developer', 'sign', 'pass')
        r2 = _expect_ok(client_full, 'traveler_next_step', {'ticket_id': t['id']})
        assert r2['step'] == '自检'

        # 全签 → step None
        _add_signature(t['id'], '自检', 'developer', 'sign', 'pass')
        _add_signature(t['id'], '专检', 'inspector', 'sign', 'pass')
        _add_signature(t['id'], '收口', 'system', 'skip', 'skip')
        r3 = _expect_ok(client_full, 'traveler_next_step', {'ticket_id': t['id']})
        assert r3 == {'step': None}

    def test_rejections_desc_and_step_filter(self, client_full):
        """⑥：倒序 ≤10；step 过滤。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        for i in range(12):
            _add_signature(t['id'], '制作' if i % 2 == 0 else '自检',
                           'developer', 'fail' if i % 2 == 0 else 'rework',
                           'fail' if i % 2 == 0 else 'rework',
                           chat='cs%02d' % i, note='原因%d' % i,
                           at='2026-11-01T10:%02d:00' % i)

        rows = _expect_ok(client_full, 'traveler_rejections',
                          {'ticket_id': t['id']})
        assert isinstance(rows, list)                 # 裸列表（§12.2⑥）
        assert len(rows) == 10                        # 上限 10
        ats = [r['at'] for r in rows]
        assert ats == sorted(ats, reverse=True)       # 倒序

        only = _expect_ok(client_full, 'traveler_rejections',
                          {'ticket_id': t['id'], 'step': '自检'})
        assert only and all(r['verdict'] == 'rework' for r in only)
        assert all('原因' in r['reason'] for r in only)


# ─── §12.3：attention / attachments 存储回环 ─────────────────

class TestStoreFields:
    def test_old_ticket_missing_fields_default_empty(self, client_full):
        """老工单（无新字段）→ 读回 []；写入后回环保持。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])

        tk = store.load_ticket(t['id'])
        assert tk['attention'] == []
        assert tk['attachments'] == []

        _expect_ok(client_full, 'traveler_ask_human', {
            'ticket_id': t['id'], 'step': '提出', 'question': 'q'})
        tk2 = store.load_ticket(t['id'])
        assert len(tk2['attention']) == 1
        assert tk2['attachments'] == []

        # 决议后 resolved_* 落盘（D16：decide 顺带写 resolved_at）
        tk2['attention'][0]['resolved_by'] = 'human'
        tk2['attention'][0]['resolved_at'] = '2026-11-01T12:00:00'
        store.save_ticket(tk2)
        tk3 = store.load_ticket(t['id'])
        assert tk3['attention'][0]['resolved_at'] == '2026-11-01T12:00:00'


# ─── R3.7①：只读工具 annotations.readOnlyHint ────────────────

class TestReadOnlyAnnotations:
    def test_read_only_tools_hinted(self, client_full):
        """R3.7①：tools/list 中 4 个只读工具带 annotations.readOnlyHint=true；
        4 个写工具（verdict/ask_human/attach/propose）不带。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        sid = _init(client_full)          # 未绑定 → 全量 8 个（D11：7→8）
        resp = _rpc(client_full, 'tools/list', {}, sid=sid)
        tools = resp.get_json()['result']['tools']
        assert len(tools) == 8

        hinted = {x['name'] for x in tools
                  if (x.get('annotations') or {}).get('readOnlyHint') is True}
        assert hinted == {'traveler_context', 'traveler_next_step',
                          'traveler_rejections', 'traveler_status'}
        for x in tools:                   # 写工具零 hint
            if x['name'] in ('traveler_verdict', 'traveler_ask_human',
                             'traveler_attach', 'traveler_propose'):
                assert not x.get('annotations'), x['name']


# ─── A13：分组暴露 + 元工具 + SSE list_changed ────────────────

class TestGroupingA13:
    def test_working_vs_person_answer(self, app_full, client_full):
        """A13：working → core+run+inspect（8，D11 +propose）；person_answer → core+inspect（4）；
        core 三件两态都在；verdict 不出现在 person_answer 态。"""
        _seed()
        da = _create_demand(client_full, title='A')
        ta = _create_ticket(client_full, da['id'])
        _move_ticket(ta['id'], '制作')
        _running_chat(app_full, ta['id'], '制作', 'developer')   # → working

        sid_a = _init(client_full)
        _expect_ok(client_full, 'traveler_context',
                   {'ticket_id': ta['id'], 'step': '制作'}, sid=sid_a)  # 绑定
        resp = _rpc(client_full, 'tools/list', {}, sid=sid_a)
        names_a = [x['name'] for x in resp.get_json()['result']['tools']]
        assert sorted(names_a) == sorted(groups.ALL_TOOLS)       # 8 个
        for core_tool in groups.CORE:
            assert core_tool in names_a

        db = _create_demand(client_full, title='B')
        tb = _create_ticket(client_full, db['id'])
        _move_ticket(tb['id'], '制作')
        sid_b = _init(client_full)
        _expect_ok(client_full, 'traveler_ask_human', {
            'ticket_id': tb['id'], 'step': '制作', 'question': '问？'},
            sid=sid_b)                                            # 绑定 + person_answer

        resp_b = _rpc(client_full, 'tools/list', {}, sid=sid_b)
        names_b = [x['name'] for x in resp_b.get_json()['result']['tools']]
        assert sorted(names_b) == sorted(groups.CORE + groups.INSPECT)
        assert 'traveler_verdict' not in names_b
        assert 'traveler_ask_human' not in names_b
        for core_tool in groups.CORE:                             # core 两态都在
            assert core_tool in names_b

    def test_d23_stage_driven_grouping(self, app_full, client_full):
        """D23：分组状态源换 stage()——queued → 全量 8（D11）；
        person_review / person_blocked / closed → core+inspect（无 run 组）。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']

        sid = _init(client_full)
        _expect_ok(client_full, 'traveler_context',
                   {'ticket_id': tid, 'step': '提出'}, sid=sid)   # 绑定会话

        def exposed():
            resp = _rpc(client_full, 'tools/list', {}, sid=sid)
            return sorted(x['name'] for x in resp.get_json()['result']['tools'])

        assert exposed() == sorted(groups.ALL_TOOLS)   # 新票 queued → 全量

        def _set(fields):
            tk = store.load_ticket(tid)
            tk.update(fields)
            store.save_ticket(tk)

        _set({'last_report': {'report': 'ready', 'at': '2026-11-02T10:00:00'}})
        assert exposed() == sorted(groups.CORE + groups.INSPECT)   # person_review

        _set({'last_report': {'report': 'blocked', 'at': '2026-11-02T11:00:00'}})
        assert exposed() == sorted(groups.CORE + groups.INSPECT)   # person_blocked

        _set({'status': 'verified', 'finished_at': '2026-11-02T12:00:00'})
        assert exposed() == sorted(groups.CORE + groups.INSPECT)   # closed

    def test_meta_invoke_reaches_hidden_tool(self, app_full, client_full):
        """A13：person_answer 态下 next_step 未暴露，但 traveler_invoke 调得到；
        traveler_tools 列全 8 个（能调到全部 8 个的口径，D11 +propose）。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        _move_ticket(t['id'], '制作')
        sid = _init(client_full)
        _expect_ok(client_full, 'traveler_ask_human', {
            'ticket_id': t['id'], 'step': '制作', 'question': '问？'}, sid=sid)

        resp = _rpc(client_full, 'tools/list', {}, sid=sid)
        names = [x['name'] for x in resp.get_json()['result']['tools']]
        assert 'traveler_next_step' not in names

        # 元工具不在 tools/list（TRAVELER_MCP_META 未设）但 tools/call 可调
        assert 'traveler_invoke' not in names
        r = _expect_ok(client_full, 'traveler_invoke', {
            'name': 'traveler_next_step', 'args': {'ticket_id': t['id']}})
        assert r['step'] == '自检'                                 # 制作之后下一道

        listing = _expect_ok(client_full, 'traveler_tools', {})
        assert len(listing['tools']) == 8
        assert listing['groups']['run'] == list(groups.RUN)

        _expect_err(client_full, 'traveler_invoke',
                    {'name': 'traveler_no_such'}, 'TOOL_NOT_FOUND')

    def test_sse_list_changed_notification(self, app_full, client_full):
        """A13：分组变化 → SSE 流下发 notifications/tools/list_changed。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        _move_ticket(t['id'], '制作')

        sid = _init(client_full)
        # 先建 SSE 流（生成器尚未消费），再触发组变化
        resp = client_full.get('/mcp', headers={'Mcp-Session-Id': sid})
        assert resp.status_code == 200
        chunks = resp.response

        first = next(chunks).decode('utf-8')
        assert first.startswith(': connect')

        _expect_ok(client_full, 'traveler_ask_human', {
            'ticket_id': t['id'], 'step': '制作', 'question': '问？'}, sid=sid)

        second = next(chunks).decode('utf-8')      # 队列里的 list_changed
        assert 'event: message' in second
        assert 'notifications/tools/list_changed' in second


# ─── R3.7③：防双写（recorded_via_tool） ──────────────────────

class TestNoDoubleWrite:
    def test_tool_signed_session_skips_second_write(
            self, app_full, client_full, monkeypatch):
        """R3.7③：该 chat 已有工具签（traveler_verdict 落盘）→
        _execute_sub_session 走 recorded_via_tool 分支：不写第二份签/transition，
        chat 以工具结论收口，续跑动作按工具已写的 transition 推导。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']
        _move_ticket(tid, '提出')
        chat = _running_chat(app_full, tid, '提出', 'proposer')

        # agent 在子会话中先用工具落 pass 签（提出 → pass → 制作）
        r = _expect_ok(client_full, 'traveler_verdict', {
            'ticket_id': tid, 'step': '提出', 'verdict': 'pass',
            'summary': '工具落签', 'evidence': ['x#L1'], 'chat_id': chat['id']})
        assert r['recorded'] is True and r['next_step'] == '制作'
        tk = store.load_ticket(tid)
        assert len([s for s in tk['signatures'] if s.get('chat') == chat['id']]) == 1
        assert len([x for x in tk['transitions'] if x.get('chat') == chat['id']]) == 1

        # 子会话随后收尾：模型在自由文本里又给了一遍 pass → 不得二次写
        def fake(prompt, session_id=None, cwd=None, timeout=900):
            text = ('完成\n```json\n{"verdict":"pass","summary":"ok",'
                    '"evidence":["x#L1"]}\n```')
            return {'success': True, 'dsh_session_id': 'sess-1',
                    'events': [{'type': 'final', 'payload': {'text': text},
                                'ts': '2026-11-02T10:00:01', 'raw': text}],
                    'error': '', 'exit_code': 0, 'session_not_exist': False}
        monkeypatch.setattr('runtime.dsh.run_headless_json', fake)

        with app_full.app_context():
            result = dispatch._execute_sub_session(
                app_full, tid, '提出', chat['id'], 'fake.lock')
            c = session_driver.get_chat(chat['id'])

        assert result == {'action': 'step', 'target': '制作'}
        assert c['status'] == 'done' and c['verdict'] == 'pass'
        tk2 = store.load_ticket(tid)
        # 防双写：签与 transition 仍是工具写的那一份，current_step 不回卷
        assert len([s for s in tk2['signatures']
                    if s.get('chat') == chat['id']]) == 1
        assert len([x for x in tk2['transitions']
                    if x.get('chat') == chat['id']]) == 1
        assert tk2['current_step'] == '制作'

    def test_text_only_still_writes_once(self, app_full, client_full, monkeypatch):
        """R3.7③ 反：没调工具（无工具签）→ 解析兜底照常写一份签。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']
        _move_ticket(tid, '提出')
        chat = _running_chat(app_full, tid, '提出', 'proposer')

        def fake(prompt, session_id=None, cwd=None, timeout=900):
            text = ('完成\n```json\n{"verdict":"pass","summary":"ok",'
                    '"evidence":["x#L1"]}\n```')
            return {'success': True, 'dsh_session_id': 'sess-2',
                    'events': [{'type': 'final', 'payload': {'text': text},
                                'ts': '2026-11-02T10:00:02', 'raw': text}],
                    'error': '', 'exit_code': 0, 'session_not_exist': False}
        monkeypatch.setattr('runtime.dsh.run_headless_json', fake)

        with app_full.app_context():
            result = dispatch._execute_sub_session(
                app_full, tid, '提出', chat['id'], 'fake.lock')

        assert result == {'action': 'step', 'target': '制作'}
        tk = store.load_ticket(tid)
        assert len([s for s in tk['signatures']
                    if s.get('chat') == chat['id']]) == 1   # 兜底写了一份
        assert tk['current_step'] == '制作'
