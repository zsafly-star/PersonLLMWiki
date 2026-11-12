"""计划漂移测试（v1.5.1 P1 · §11.6）。

TestRouteV5：R1.1 路线 v5 归一化与校验（D10）。
TestPropose* / TestDeviationLimit / TestZeroWrite（A1-A4 + 21 次上限 + 零写入哈希）
随 propose 交付追加。
"""
import hashlib
import json
import os

from domain import store


def _file_sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def _mk_demand(client, title='计划漂移需求'):
    resp = client.post('/api/traveler/demands', json={'title': title})
    assert resp.get_json()['code'] == 200, resp.get_data(as_text=True)
    return resp.get_json()['data']


def _mk_ticket(client, demand_id, route='bugfix_v5', route_mode=None, ws='/tmp/ws'):
    body = {'demand_id': demand_id, 'route': route, 'workspace': ws}
    if route_mode is not None:
        body['route_mode'] = route_mode
    resp = client.post('/api/traveler/tickets', json=body)
    assert resp.get_json()['code'] == 200, resp.get_data(as_text=True)
    return resp.get_json()['data']


# ─── R1.1（D10）：路线 v5 归一化与校验 ───────────────────────

class TestRouteV5:
    def test_v3_normalized(self, seeded):
        """§11.1 断言：老路线 bugfix 归一化——plan=steps[].id、allowed=[]。"""
        rt = store.load_route('bugfix')
        assert rt['plan'] == ['提出', '制作', '自检', '专检', '收口']
        assert rt['allowed'] == []

    def test_v5_plan_allowed(self, seeded_v5):
        """§11.1 断言：bugfix_v5 的 plan 5 步、allowed 三项齐全、步骤仍带 on。"""
        rt = store.load_route('bugfix_v5')
        assert rt['version'] == 5
        assert rt['plan'] == ['提出', '制作', '自检', '专检', '收口']
        assert rt['allowed'] == ['补测', '写文档', '复查']
        for s in rt['steps']:
            assert isinstance(s.get('on'), dict), s.get('id')

    def test_validate_ok(self, seeded_v5):
        """v5 样例路线：validate_route（含 on 判据）+ validate_route_plan 全过。"""
        rt = store.load_route('bugfix_v5')
        ok, code, detail = store.validate_route(rt['route'], rt['steps'],
                                                store.role_ids())
        assert ok, (code, detail)
        ok, code, detail = store.validate_route_plan(rt['route'], rt['plan'],
                                                     rt['allowed'], rt['steps'])
        assert ok, (code, detail)

    def test_validate_rejects(self):
        steps = [{'id': 'A', 'type': '制作', 'role': 'developer',
                  'on': {'pass': 'done', 'fail': 'A'}},
                 {'id': 'B', 'type': '制作', 'role': 'developer', 'optional': True,
                  'on': {'pass': 'done', 'fail': 'A'}}]
        # plan 空 / plan 引用不存在的工序
        assert store.validate_route_plan('r', [], [], steps)[1] == 'PLAN_BAD_TARGET'
        assert store.validate_route_plan('r', ['A', 'X'], [], steps)[1] == 'PLAN_BAD_TARGET'
        # plan 里含 optional 工序
        assert store.validate_route_plan('r', ['A', 'B'], [], steps)[1] == 'PLAN_HAS_OPTIONAL'
        # allowed 引用不存在的工序 / allowed 工序未声明 optional
        assert store.validate_route_plan('r', ['A'], ['X'], steps)[1] == 'ALLOWED_NOT_OPTIONAL'
        assert store.validate_route_plan('r', ['A'], ['A'], steps)[1] == 'ALLOWED_NOT_OPTIONAL'
        # 合法：plan 非可选 + allowed 可选
        assert store.validate_route_plan('r', ['A'], ['B'], steps)[0] is True

    def test_create_ticket_v5(self, client_seeded, seeded_v5):
        """v5 路线建单通过（v5 校验挂进 _resolve_ticket_input）；缺省 fixed。"""
        d = _mk_demand(client_seeded)
        t = _mk_ticket(client_seeded, d['id'])
        assert t['route'] == 'bugfix_v5'
        assert t['route_version'] == 5
        assert t['route_mode'] == 'fixed'
        assert t['deviations'] == []
        assert t['current_step'] == '提出'

    def test_create_ticket_rejects_bad_v5(self, client_seeded, seeded_v5):
        """plan 引用不在 steps 的工序 → 建单拒绝（PLAN_BAD_TARGET，零写入）。

        体码口径（v1.5.0）：错误走 JSON envelope code，HTTP 恒 200。
        坏路线补一道检验工序，先过 validate_route 再命中 v5 校验。
        """
        import yaml as _yaml
        from settings import Config
        bad = {
            'route': 'bad_v5', 'version': 5, 'title': 'bad',
            'workspace_required': False,
            'plan': ['A', '幽灵'], 'allowed': [],
            'steps': [{'id': 'A', 'type': '制作', 'role': 'developer',
                       'on': {'pass': 'C', 'fail': 'A'}},
                      {'id': 'C', 'type': '检验', 'role': 'inspector',
                       'on': {'pass': 'done', 'fail': 'A'}}],
        }
        with open('%s/routes/bad_v5.yaml' % Config.TRAVELER_PATH, 'w',
                  encoding='utf-8') as f:
            _yaml.safe_dump(bad, f, allow_unicode=True)
        d = _mk_demand(client_seeded, title='坏路线')
        resp = client_seeded.post('/api/traveler/tickets', json={
            'demand_id': d['id'], 'route': 'bad_v5'})
        body = resp.get_json()
        assert body['code'] == 400
        assert 'PLAN_BAD_TARGET' in body['message']
        # 零写入：需求仍是 pool（没被置 scheduled）、无工单文件
        assert store.load_demand(d['id'])['status'] == 'pool'
        assert not os.path.exists(store.ticket_path('T001'))


# ─── R1.2/R1.3：propose 裁决（A1-A4，HTTP 镜像；MCP 面在 test_mcp_tools） ──

from domain import verdicts  # noqa: E402


def _propose(client, tid, action, target='', reason=''):
    return client.post('/api/traveler/tickets/%s/propose' % tid,
                       json={'action': action, 'target': target,
                             'reason': reason})


def _body(resp):
    return resp.get_json()


def _sign(tid, step, role, verdict='pass'):
    """直签一道工序（不过 verdict 工具的 chat 归属——造数用）。"""
    tk = store.load_ticket(tid)
    verdicts.append_signature(tk, step, role,
                              'sign' if verdict == 'pass' else verdict,
                              verdict, [], '', '')
    store.save_ticket(tk)


class TestProposeA1A4:
    def test_a1_fixed_not_adaptive(self, client_seeded, seeded_v5):
        """A1：fixed 工单调 propose → NOT_ADAPTIVE，零写入，current_step 不变。"""
        d = _mk_demand(client_seeded)
        t = _mk_ticket(client_seeded, d['id'], route_mode='fixed')
        path = store.ticket_path(t['id'])
        sha = _file_sha(path)
        body = _body(_propose(client_seeded, t['id'], 'insert', '补测', '想补个测'))
        assert body['code'] == 400 and 'NOT_ADAPTIVE' in body['message']
        assert body['data']['code'] == 'NOT_ADAPTIVE'       # 机器可读领域码（观察项①）
        assert _file_sha(path) == sha                       # 零写入
        assert store.load_ticket(t['id'])['current_step'] == '提出'

    def test_a2_jump_outside_plan_vs_insert_allowed(self, client_seeded, seeded_v5):
        """A2：jump 到 plan 外 → TARGET_NOT_IN_PLAN 零写入；
        insert 到 allowed 内 → 接受，1 deviations + 1 transition(deviate)。"""
        d = _mk_demand(client_seeded)
        t = _mk_ticket(client_seeded, d['id'], route_mode='adaptive')
        tid = t['id']
        path = store.ticket_path(tid)
        sha = _file_sha(path)

        body = _body(_propose(client_seeded, tid, 'jump', '复查', '想复查'))
        assert body['code'] == 400 and 'TARGET_NOT_IN_PLAN' in body['message']
        assert _file_sha(path) == sha                       # 零写入

        body = _body(_propose(client_seeded, tid, 'insert', '补测', '单测覆盖不足'))
        assert body['code'] == 200 and body['data']['accepted'] is True
        assert body['data']['deviation_id'].startswith('dv_')
        tk = store.load_ticket(tid)
        assert len(tk['deviations']) == 1
        assert tk['deviations'][0]['to'] == '补测'
        assert tk['deviations'][0]['from'] == '提出'
        assert tk['deviations'][0]['reason'] == '单测覆盖不足'
        assert tk['transitions'][-1]['verdict'] == 'deviate'
        assert tk['transitions'][-1]['to_step'] == '补测'
        assert tk['current_step'] == '补测'

    def test_a3_invariant_precheck(self, client_seeded, seeded_v5):
        """A3：未签专检时 jump 收口 → INVARIANT_PRECHECK 零写入；
        补独立检验签后同样请求 → 接受。"""
        d = _mk_demand(client_seeded)
        t = _mk_ticket(client_seeded, d['id'], route_mode='adaptive')
        tid = t['id']
        _sign(tid, '提出', 'proposer')
        _sign(tid, '制作', 'developer')
        path = store.ticket_path(tid)
        sha = _file_sha(path)

        body = _body(_propose(client_seeded, tid, 'jump', '收口', '想直接收口'))
        assert body['code'] == 400 and 'INVARIANT_PRECHECK' in body['message']
        assert '检验' in body['message']                    # detail 让 agent 看得懂
        assert _file_sha(path) == sha                       # 零写入

        _sign(tid, '专检', 'inspector')                      # 补一道独立检验签
        body = _body(_propose(client_seeded, tid, 'jump', '收口', '检验已补齐'))
        assert body['code'] == 200 and body['data']['accepted'] is True
        assert store.load_ticket(tid)['current_step'] == '收口'

    def test_a4_reason_required(self, client_seeded, seeded_v5):
        """A4：insert 且 reason 空 → REASON_REQUIRED 零写入。"""
        d = _mk_demand(client_seeded)
        t = _mk_ticket(client_seeded, d['id'], route_mode='adaptive')
        path = store.ticket_path(t['id'])
        sha = _file_sha(path)
        body = _body(_propose(client_seeded, t['id'], 'insert', '补测', '  '))
        assert body['code'] == 400 and 'REASON_REQUIRED' in body['message']
        assert _file_sha(path) == sha

    def test_bad_action(self, client_seeded, seeded_v5):
        """校验 #3：非法动作 → BAD_ACTION（ask_human 走既有工具，D7）。"""
        d = _mk_demand(client_seeded)
        t = _mk_ticket(client_seeded, d['id'], route_mode='adaptive')
        body = _body(_propose(client_seeded, t['id'], 'ask_human', '', '?'))
        assert body['code'] == 400 and 'BAD_ACTION' in body['message']

    def test_insert_not_allowed(self, client_seeded, seeded_v5):
        """校验 #4 反例：insert 目标不在 allowed（自检在 plan 里）→ TARGET_NOT_ALLOWED。"""
        d = _mk_demand(client_seeded)
        t = _mk_ticket(client_seeded, d['id'], route_mode='adaptive')
        body = _body(_propose(client_seeded, t['id'], 'insert', '自检', '跳步'))
        assert body['code'] == 400 and 'TARGET_NOT_ALLOWED' in body['message']

    def test_follow_readonly_d9(self, client_seeded, seeded_v5):
        """D8/D9：follow 只读不落痕——返回 plan 首道未签工序，哈希不变。"""
        d = _mk_demand(client_seeded)
        t = _mk_ticket(client_seeded, d['id'], route_mode='adaptive')
        tid = t['id']
        _sign(tid, '提出', 'proposer')
        _sign(tid, '制作', 'developer')
        path = store.ticket_path(tid)
        sha = _file_sha(path)
        body = _body(_propose(client_seeded, tid, 'follow'))
        assert body['code'] == 200
        assert body['data'] == {'accepted': True, 'action': 'follow',
                                'target': '', 'next_step': '自检'}
        assert 'deviation_id' not in body['data']
        assert _file_sha(path) == sha                       # follow 不写（D8）
        assert store.load_ticket(tid)['deviations'] == []

    def test_deviation_limit_21st(self, client_seeded, seeded_v5):
        """D13/反向：第 21 次偏离 → DEVIATION_LIMIT 零写入。"""
        d = _mk_demand(client_seeded)
        t = _mk_ticket(client_seeded, d['id'], route_mode='adaptive')
        tid = t['id']
        tk = store.load_ticket(tid)
        tk['deviations'] = [{'id': 'dv_%02d' % i, 'action': 'insert',
                             'from': '提出', 'to': '补测', 'reason': 'r%d' % i,
                             'by': 'agent', 'at': '2026-11-02T10:00:%02d' % i}
                            for i in range(20)]
        store.save_ticket(tk)
        path = store.ticket_path(tid)
        sha = _file_sha(path)
        body = _body(_propose(client_seeded, tid, 'insert', '补测', '再来一次'))
        assert body['code'] == 400 and 'DEVIATION_LIMIT' in body['message']
        assert 'ask_human' in body['message']               # 提示走提问工具
        assert _file_sha(path) == sha
        assert len(store.load_ticket(tid)['deviations']) == 20

    def test_route_mode_locked(self, client_seeded, seeded_v5):
        """D6/C3：建单时 route_mode 非法值拒绝；建后只能读（adaptive 落键）。"""
        d = _mk_demand(client_seeded)
        resp = client_seeded.post('/api/traveler/tickets', json={
            'demand_id': d['id'], 'route': 'bugfix_v5',
            'workspace': '/tmp/ws', 'route_mode': 'auto'})
        assert resp.get_json()['code'] == 400 and 'BAD_ROUTE_MODE' in resp.get_json()['message']
        t = _mk_ticket(client_seeded, d['id'], route_mode='adaptive')
        assert store.load_ticket(t['id'])['route_mode'] == 'adaptive'
        # fixed 缺省工单文件里不落 route_mode 键（老文件零 diff 噪声）
        with open(store.ticket_path(_mk_ticket(client_seeded, _mk_demand(client_seeded, 'b')['id'], route_mode='fixed')['id']),
                  'r', encoding='utf-8') as f:
            assert 'route_mode' not in f.read()

    def test_detail_api_paths(self, client_seeded, seeded_v5):
        """D12：detail API 出 plan_path/actual_path/deviations（模板只渲染）。"""
        d = _mk_demand(client_seeded)
        t = _mk_ticket(client_seeded, d['id'], route_mode='adaptive')
        tid = t['id']
        _propose(client_seeded, tid, 'insert', '补测', '覆盖不足')
        body = _body(client_seeded.get('/api/traveler/tickets/%s' % tid))
        data = body['data']
        assert data['plan_path'] == ['提出', '制作', '自检', '专检', '收口']
        assert data['actual_path'] == ['提出', '补测']
        assert len(data['deviations']) == 1


# ─── D11：MCP 面 traveler_propose（tools/call 层） ─────────────

def _mcp_init(client):
    resp = client.post('/mcp', data=json.dumps({
        'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
        'params': {'protocolVersion': '2025-06-18', 'capabilities': {},
                   'clientInfo': {'name': 't', 'version': '0'}}}),
        headers={'Content-Type': 'application/json'})
    assert resp.status_code == 200
    return resp.headers.get('Mcp-Session-Id')


def _mcp_call(client, sid, name, arguments):
    resp = client.post('/mcp', data=json.dumps({
        'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
        'params': {'name': name, 'arguments': arguments}}),
        headers={'Content-Type': 'application/json', 'Mcp-Session-Id': sid})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    result = resp.get_json()['result']
    return result['structuredContent'], result['isError']


class TestProposeMCP:
    def test_tools_list_has_propose(self, client_full, seeded_v5):
        """D11：tools/list 8 个名字，traveler_propose 在列。"""
        sid = _mcp_init(client_full)
        resp = client_full.post('/mcp', data=json.dumps({
            'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}}),
            headers={'Content-Type': 'application/json', 'Mcp-Session-Id': sid})
        tools = resp.get_json()['result']['tools']
        assert len(tools) == 8
        assert 'traveler_propose' in [t['name'] for t in tools]

    def test_propose_via_mcp(self, client_full, seeded_v5):
        """D11：MCP propose 与 HTTP 镜像同一实现——adaptive insert 接受；
        fixed → isError、体码 NOT_ADAPTIVE、零写入。"""
        d = _mk_demand(client_full)
        t = _mk_ticket(client_full, d['id'], route_mode='adaptive')
        sid = _mcp_init(client_full)

        data, is_error = _mcp_call(client_full, sid, 'traveler_propose',
                                   {'ticket_id': t['id'], 'action': 'insert',
                                    'target': '补测', 'reason': '单测不足'})
        assert not is_error, data
        assert data['accepted'] is True
        assert data['deviation_id'].startswith('dv_')
        assert len(store.load_ticket(t['id'])['deviations']) == 1

        tf = _mk_ticket(client_full, _mk_demand(client_full, 'f')['id'],
                        route_mode='fixed')
        path = store.ticket_path(tf['id'])
        sha = _file_sha(path)
        data, is_error = _mcp_call(client_full, sid, 'traveler_propose',
                                   {'ticket_id': tf['id'], 'action': 'insert',
                                    'target': '补测', 'reason': '想补'})
        assert is_error
        assert data['code'] == 'NOT_ADAPTIVE'
        assert _file_sha(path) == sha                       # 零写入


# ─── R1.4/R1.5（A5）：UI 双线数据 + 打印偏离记录 ───────────────

_TPL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        '..', 'web', 'templates')


def _tpl(name):
    with open(os.path.join(_TPL_DIR, name), encoding='utf-8') as f:
        return f.read()


class TestA5UI:
    def test_a5_print_three_deviation_rows(self, client_seeded, seeded_v5):
        """A5：3 次偏离 → 打印「计划偏离记录」3 行（from/to/action/reason/at）；
        API 双线数据齐（计划 5 步 + 实际 4 步 + 3 条偏离）。"""
        d = _mk_demand(client_seeded)
        t = _mk_ticket(client_seeded, d['id'], route_mode='adaptive')
        tid = t['id']
        _propose(client_seeded, tid, 'insert', '补测', '单测覆盖不足')
        _propose(client_seeded, tid, 'insert', '写文档', '变更未记录')
        _propose(client_seeded, tid, 'jump', '制作', '回到制作重跑')

        data = _body(client_seeded.get('/api/traveler/tickets/%s' % tid))['data']
        assert data['plan_path'] == ['提出', '制作', '自检', '专检', '收口']
        assert data['actual_path'] == ['提出', '补测', '写文档', '制作']
        assert len(data['deviations']) == 3

        html = client_seeded.get('/traveler/ticket/%s/print' % tid)\
            .get_data(as_text=True)
        assert '计划偏离记录' in html
        assert html.count('deviate-row') == 3
        assert '单测覆盖不足' in html and '变更未记录' in html

    def test_a5_no_deviation_section_hidden(self, client_seeded, seeded_v5):
        """A5-反：无偏离工单 → 打印不渲染「计划偏离记录」节（安静优先）。"""
        d = _mk_demand(client_seeded)
        t = _mk_ticket(client_seeded, d['id'])
        html = client_seeded.get('/traveler/ticket/%s/print' % t['id'])\
            .get_data(as_text=True)
        assert '计划偏离记录' not in html
        assert 'deviate-row' not in html

    def test_a5_template_hooks(self):
        """R1.4/D12：模板钩子——双线类/⇢ 徽章/模式行齐全；
        路径取 res.data.plan_path|actual_path（JS 不重算路径）。"""
        src = _tpl('traveler.html')
        assert 'plan_path' in src and 'actual_path' in src   # D12 后端取数
        assert 'plan-line' in src and 'actual-line' in src   # 双线
        assert 'tr-deviate' in src and '⇢' in src            # 偏离徽章 + 树节点
        assert '模式：' in src and '自适应' in src            # 工单头模式行
        assert 'tr-tree-deviate' in src                      # 会话树偏离节点
        assert 'resolveJumpTo' in src                        # 既有逻辑未被破坏
        css = _tpl('_route_map.html')
        assert 'plan-line' in css and 'tr-deviate' in css
        assert 'tr-tree-deviate' in _tpl('_chat_tree.html')
        assert 'deviate-row' in _tpl('ticket_print.html')
