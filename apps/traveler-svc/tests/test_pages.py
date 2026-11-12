"""需求池与对话调度界面测试（v1.4.0 P3）。

覆盖判据：
- R3.1/R3.3/R3.5/R3.6 页面路径可达（pool / ticket / chat_log / routes）
- A8  同一工序两轮会话并列，两轮全文都可打开（无覆盖）
- A9  历史子会话全文 + 注入未知事件：页面 200 不报错，未知类型有占位
- A13 工单打印：7 列 + verdict 摘要 + 会话编号 + 页脚四项，无按钮/无侧栏/A4 包裹
- A18 免除：无理由→SKIP_REASON_REQUIRED；有理由→kind=skip；已签署→STEP_ALREADY_SIGNED
"""
import os

import yaml

from settings import Config
from domain import store
from domain.stage import stage
from runtime import session_driver
from runtime import dispatch

_TR_EVENTS_JS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'web', 'static', 'js', 'tr-events.js')


def _read_events_js():
    """v1.5.2 P2（R2.3）起，事件渲染字面量从模板内联 JS 移到共用层 tr-events.js。"""
    with open(_TR_EVENTS_JS, 'r', encoding='utf-8') as f:
        return f.read()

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


def _write_role(role_id):
    d = os.path.join(Config.TRAVELER_PATH, 'roles')
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, role_id + '.yaml'), 'w', encoding='utf-8') as f:
        yaml.safe_dump({
            'id': role_id, 'name': ROLE_NAMES[role_id],
            'prompt': '角色规范-%s' % role_id,
            'can_read': [], 'can_write': [], 'forbidden': [], 'skills_allowed': [],
        }, f, allow_unicode=True, sort_keys=False)


def _write_route(name, steps, workspace_required=True, version=3):
    d = os.path.join(Config.TRAVELER_PATH, 'routes')
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name + '.yaml'), 'w', encoding='utf-8') as f:
        yaml.safe_dump({
            'route': name, 'version': version, 'title': name,
            'workspace_required': workspace_required, 'steps': steps,
        }, f, allow_unicode=True, sort_keys=False)


def _seed():
    for rid in ROLE_IDS:
        _write_role(rid)
    _write_route('bugfix', BUGFIX_V3_STEPS)


def _create_demand(client, title='修复登录超时'):
    resp = client.post('/api/traveler/demands', json={'title': title})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()['data']


def _create_ticket(client, demand_id, workspace='D:/repo/x'):
    resp = client.post('/api/traveler/tickets', json={
        'demand_id': demand_id, 'route': 'bugfix', 'workspace': workspace})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()['code'] == 200, resp.get_json()
    return resp.get_json()['data']


def _append_signature(tid, step, role, kind, verdict, note='', chat='cs001',
                      dur=120, evidence=None):
    tk = store.load_ticket(tid)
    tk.setdefault('signatures', []).append({
        'step': step, 'role': role, 'kind': kind, 'at': '2026-10-27T09:00:00',
        'by': role, 'dur': dur, 'chat': chat, 'verdict': verdict,
        'evidence': evidence or ['x#L1'], 'note': note,
    })
    store.save_ticket(tk)


def _set_ticket_status(tid, status):
    tk = store.load_ticket(tid)
    tk['status'] = status
    store.save_ticket(tk)


def _set_ticket_assignment(tid, state='running', report=None):
    """P3 stage 口径造数：直接写 assignment / last_report（供 working/blocked 造数）。"""
    tk = store.load_ticket(tid)
    tk['assignment'] = {
        'id': 'as_%s' % tid, 'chat_id': '', 'state': state,
        'started_at': '2026-10-27T09:00:00',
        'ended_at': '2026-10-27T10:00:00' if state == 'ended' else '',
        'end_reason': 'paused' if state == 'ended' else '',
    }
    if report is not None:
        tk['last_report'] = {'report': report, 'at': '2026-10-27T10:00:00'}
    store.save_ticket(tk)


class TestPages:
    def test_pool_page(self, client_full):
        _seed()
        resp = client_full.get('/traveler')
        assert resp.status_code == 200
        assert '需求池' in resp.data.decode('utf-8')

    def test_routes_page(self, client_full):
        _seed()
        resp = client_full.get('/traveler?tab=routes')
        assert resp.status_code == 200
        html = resp.data.decode('utf-8')
        assert '路线模板' in html
        assert 'bugfix' in html

    def test_ticket_page(self, client_full):
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        resp = client_full.get('/traveler/ticket/%s' % t['id'])
        assert resp.status_code == 200
        assert t['id'] in resp.data.decode('utf-8')

    def test_ticket_page_missing(self, client_full):
        resp = client_full.get('/traveler/ticket/T999')
        assert resp.status_code == 404

    def test_chat_page_missing(self, client_full):
        resp = client_full.get('/traveler/chat/cs999')
        assert resp.status_code == 404


class TestChatLog:
    def test_chat_log_unknown_event(self, app_full, client_full):
        """A9：未知事件在全文视图不报错（页面 200），事件流保留 type=unknown。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])

        with app_full.app_context():
            chat = session_driver.create_chat(t['id'], step='制作', role_id='developer')
            cid = chat['id']
            session_driver.append_events(cid, [
                {'type': 'text', 'payload': {'role': 'user', 'text': '你好'}, 'ts': 't1'},
                {'type': 'thinking', 'payload': {'text': '想想'}, 'ts': 't2'},
                {'type': 'tool_call', 'payload': {'name': 'skill', 'input': {}}, 'ts': 't3'},
                {'type': 'unknown', 'payload': {'_raw': '???line'}, 'ts': 't4'},
            ])

        resp = client_full.get('/traveler/chat/%s' % cid)
        assert resp.status_code == 200
        html = resp.data.decode('utf-8')
        # 未知事件占位处理存在（不白屏）；字面量在共用层 tr-events.js
        # （v1.5.2 P2/R2.3 移入，模板只引用不再内联）
        assert 'js/tr-events.js' in html
        assert '[未知事件 ' in _read_events_js()

        ev_resp = client_full.get('/api/traveler/chats/%s/events' % cid)
        assert ev_resp.status_code == 200
        types = [e['type'] for e in ev_resp.get_json()['data']]
        assert 'unknown' in types
        assert 'tool_call' in types

    def test_chat_log_two_rounds_reachable(self, app_full, client_full):
        """A8：同一工序两轮会话并存，两轮全文都能打开。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])

        with app_full.app_context():
            c1 = session_driver.create_chat(t['id'], step='制作', role_id='developer')
            c2 = session_driver.create_chat(t['id'], step='制作', role_id='developer')
            session_driver.mark_chat(c1['id'], 'done', verdict='fail')
            session_driver.mark_chat(c2['id'], 'done', verdict='pass')
            session_driver.append_events(c1['id'], [
                {'type': 'final', 'payload': {'text': 'round1'}, 'ts': 't1'}])
            session_driver.append_events(c2['id'], [
                {'type': 'final', 'payload': {'text': 'round2'}, 'ts': 't1'}])

        # 工单详情返回两轮（不覆盖）
        det = client_full.get('/api/traveler/tickets/%s' % t['id']).get_json()['data']
        step_chats = [c for c in det['chats'] if c['step'] == '制作']
        assert len(step_chats) == 2
        assert {c['verdict'] for c in step_chats} == {'fail', 'pass'}

        # 两轮全文都可达且含各自事件
        for cid in (c1['id'], c2['id']):
            r = client_full.get('/traveler/chat/%s' % cid)
            assert r.status_code == 200
        ev1 = client_full.get('/api/traveler/chats/%s/events' % c1['id']).get_json()['data']
        ev2 = client_full.get('/api/traveler/chats/%s/events' % c2['id']).get_json()['data']
        assert any('round1' in str(e['payload']) for e in ev1)
        assert any('round2' in str(e['payload']) for e in ev2)


class TestPrint:
    def test_ticket_print_full(self, client_full):
        """A13：打印含 7 列 + verdict 摘要 + 会话编号 + 页脚四项，无按钮/侧栏。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        _append_signature(t['id'], '提出', 'proposer', 'sign', 'pass',
                          note='提出完成', chat='cs001', dur=120, evidence=['a#L1'])
        _append_signature(t['id'], '制作', 'developer', 'fail', 'fail',
                          note='测试没绿', chat='cs002', dur=300, evidence=['b#L1'])

        resp = client_full.get('/traveler/ticket/%s/print' % t['id'])
        assert resp.status_code == 200
        html = resp.data.decode('utf-8')

        # 工序签 7 列
        for col in ('工序', '角色', '状态', '签核人', '时间', '工时', '备注'):
            assert col in html, col
        # 每步 verdict 摘要 + 会话编号
        assert 'verdict' in html
        assert '会话编号' in html
        assert 'cs001' in html
        assert 'cs002' in html
        assert '✓ pass' in html and '✗ fail' in html
        # 页脚四项
        for item in ('生成时间', '生成者', '工单版本', '路线版本'):
            assert item in html, item
        # 无按钮、无侧栏、A4 包裹
        assert '<button' not in html
        assert 'index-aside' not in html
        assert 'item-menu' not in html
        assert 'sheet' in html

    def test_ticket_print_missing(self, client_full):
        resp = client_full.get('/traveler/ticket/T999/print')
        assert resp.status_code == 404


class TestIncrementalEvents:
    def test_after_seq_returns_only_new(self, app_full, client_full):
        """增量刷新：after_seq 只返回更新的尾部事件（升序），无新事件返回空。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        with app_full.app_context():
            chat = session_driver.create_chat(t['id'], step='制作', role_id='developer')
            cid = chat['id']
            session_driver.append_events(cid, [
                {'type': 'text', 'payload': {'role': 'user', 'text': 'a'}, 'ts': 't1'},
                {'type': 'text', 'payload': {'role': 'assistant', 'text': 'b'}, 'ts': 't2'},
                {'type': 'final', 'payload': {'text': 'c'}, 'ts': 't3'},
            ])

        full = client_full.get('/api/traveler/chats/%s/events' % cid).get_json()['data']
        assert [e['seq'] for e in full] == [1, 2, 3]

        inc = client_full.get('/api/traveler/chats/%s/events?after_seq=1' % cid).get_json()['data']
        assert [e['seq'] for e in inc] == [2, 3]

        none = client_full.get('/api/traveler/chats/%s/events?after_seq=3' % cid).get_json()['data']
        assert none == []


class TestDispatchGuard:
    def test_loop_pauses_on_max_steps(self, app_full, client_full, monkeypatch):
        """调度循环达到派发上限时停链：D18 不写 status=paused，
        改写 assignment ended + last_report=blocked → stage=person_blocked。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tk = store.load_ticket(t['id'])
        tk['current_step'] = '提出'
        store.save_ticket(tk)

        ran = {'n': 0}

        def fake_claim(tid, step):
            return tid + '.' + step + '.lock'

        def fake_release(path):
            pass

        def fake_execute(app, tid, step, chat_id, lock_path, extra_note=None):
            ran['n'] += 1
            return {'action': 'step', 'target': step}

        monkeypatch.setattr(dispatch, 'MAX_STEPS_PER_TICKET', 3)
        monkeypatch.setattr(dispatch, '_claim', fake_claim)
        monkeypatch.setattr(dispatch, '_release', fake_release)
        monkeypatch.setattr(dispatch, '_execute_sub_session', fake_execute)

        dispatch._dispatch_loop(app_full, t['id'])

        assert ran['n'] == 3
        tk = store.load_ticket(t['id'])
        assert tk['status'] == 'confirmed'  # D18：status 不再写 paused
        a = tk.get('assignment') or {}
        assert a.get('state') == 'ended'
        assert a.get('end_reason') == 'paused'
        assert (tk.get('last_report') or {}).get('report') == 'blocked'
        assert stage(tk)[0] == 'person_blocked'


class TestRolesPage:
    def test_roles_page_and_api_list_four_roles(self, app_full, client_full):
        """A19①：角色页（/traveler?tab=roles）可达；列表 API 返回 4 个内置角色（id + 中文名）。"""
        _seed()
        resp = client_full.get('/traveler?tab=roles')
        assert resp.status_code == 200
        html = resp.data.decode('utf-8')
        assert '角色管理' in html

        data = client_full.get('/api/traveler/roles').get_json()['data']
        assert len(data) == 4
        by_id = {r['id']: r for r in data}
        assert set(by_id) == {'proposer', 'developer', 'inspector', 'system'}
        assert by_id['proposer']['name'] == '提出方'
        assert by_id['developer']['name'] == '开发方'
        assert by_id['inspector']['name'] == '专检方'
        assert by_id['system']['name'] == '系统'

    def test_roles_entry_from_pool_and_routes(self, client_full):
        """A19⑤：需求池页与路线页都能点到角色页（v1.4.1 起走 tab 导航）。"""
        _seed()
        pool = client_full.get('/traveler').data.decode('utf-8')
        assert '/traveler?tab=roles' in pool
        routes = client_full.get('/traveler?tab=routes').data.decode('utf-8')
        assert '/traveler?tab=roles' in routes

    def test_roles_save_updates_file_and_prompt(self, app_full, client_full):
        """A19②：PUT 改 developer 的 prompt → 返回 200，磁盘 yaml 的 prompt 变了。"""
        _seed()
        new_prompt = '开发方新提示词-已编辑XYZ'
        r = client_full.put('/api/traveler/roles/developer', json={
            'name': '开发方', 'prompt': new_prompt,
            'can_read': [], 'can_write': [], 'forbidden': [], 'skills_allowed': [],
        })
        assert r.status_code == 200
        assert r.get_json()['code'] == 200
        assert store.load_role('developer')['prompt'] == new_prompt

    def test_roles_edit_survives_seed_resync(self, app_full, client_full):
        """A19③：PUT 改 prompt 后再次播种，用户版本不被 seed 覆盖。

        traveler-svc 播种为首启播种（目录非空整体跳过，domain/seed.py），
        等价保证用户编辑不被覆盖；原 PLW 的 manifest 智能同步属壳层启动序列，
        随 PLW 保留，本服务不实现。
        """
        from domain.seed import seed_if_empty
        _seed()

        new_prompt = '开发方新提示词-重启后仍应保留'
        r = client_full.put('/api/traveler/roles/developer', json={
            'name': '开发方', 'prompt': new_prompt,
            'can_read': [], 'can_write': [], 'forbidden': [], 'skills_allowed': [],
        })
        assert r.status_code == 200
        assert store.load_role('developer')['prompt'] == new_prompt

        # 模拟重启：再次播种（roles 目录非空 → 不覆盖用户版本）
        seed_if_empty(Config.TRAVELER_PATH, Config.SEED_DIR)
        assert store.load_role('developer')['prompt'] == new_prompt

    def test_edited_prompt_enters_sub_session(self, app_full, client_full):
        """A19④：编辑后的 prompt 进入该角色工序的子会话 prompt。"""
        _seed()
        new_prompt = '开发方新提示词-进会话XYZ'
        client_full.put('/api/traveler/roles/developer', json={
            'name': '开发方', 'prompt': new_prompt,
            'can_read': [], 'can_write': [], 'forbidden': [], 'skills_allowed': [],
        })
        route = store.load_route('bugfix')
        step = store.find_step(route, '制作')
        role = store.load_role('developer')
        p = session_driver.build_prompt({'id': 'T001', 'demand': 'RQ001'},
                                        route, step, role, None)
        assert new_prompt in p


class TestSkip:
    def test_skip_full_flow(self, app_full, client_full):
        """A18：无理由→拒；有理由→kind=skip；已签署→STEP_ALREADY_SIGNED。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']

        # 无理由 → SKIP_REASON_REQUIRED，且不落任何事件/签
        r = client_full.post('/api/traveler/tickets/%s/step/提出/skip' % tid, json={})
        assert r.status_code == 200
        assert r.get_json()['code'] == 400
        assert 'SKIP_REASON_REQUIRED' in r.get_json()['message']
        assert store.load_ticket(tid)['signatures'] == []

        # 有理由 → 200，kind=skip + note=reason
        r = client_full.post('/api/traveler/tickets/%s/step/提出/skip' % tid,
                             json={'reason': '该步骤人工确认过，跳过'})
        assert r.status_code == 200
        sig = store.load_ticket(tid)['signatures'][0]
        assert sig['kind'] == 'skip'
        assert sig['note'] == '该步骤人工确认过，跳过'

        # 已签署工序 → STEP_ALREADY_SIGNED
        _append_signature(tid, '制作', 'developer', 'sign', 'pass')
        r = client_full.post('/api/traveler/tickets/%s/step/制作/skip' % tid,
                             json={'reason': '试试'})
        assert r.status_code == 200
        assert r.get_json()['code'] == 400
        assert 'STEP_ALREADY_SIGNED' in r.get_json()['message']


class TestTabs:
    def test_all_tabs_render_and_active(self, client_full):
        """A1：四 tab 均 200；href=/traveler?tab=xxx；当前 tab is-active + aria-selected=true。"""
        _seed()
        for key in ('pool', 'run', 'routes', 'roles'):
            resp = client_full.get('/traveler?tab=%s' % key)
            assert resp.status_code == 200
            html = resp.data.decode('utf-8')
            assert 'href="/traveler?tab=%s"' % key in html
            assert 'tr-tab is-active' in html
            assert 'aria-selected="true"' in html
            # 刷新后仍停在该 tab（重新 GET 同 URL 仍 200）
            resp2 = client_full.get('/traveler?tab=%s' % key)
            assert resp2.status_code == 200

    def test_tickets_list_stage_filter(self, client_full):
        """A2：默认（无 stage）看板列出全部泳道（P4 卡片墙）；stage=closed 仍可聚焦。"""
        _seed()
        d1 = _create_demand(client_full, title='已收口需求')
        t1 = _create_ticket(client_full, d1['id'])
        _set_ticket_status(t1['id'], 'verified')
        d2 = _create_demand(client_full, title='运行中需求')
        t2 = _create_ticket(client_full, d2['id'])
        _set_ticket_assignment(t2['id'], 'running')

        # 默认（无 stage）= 全部：已收口 + 执行中都在（首屏不丢泳道）
        html = client_full.get('/traveler?tab=run').data.decode('utf-8')
        assert t1['id'] in html
        assert t2['id'] in html
        assert '/traveler/ticket/%s?stage=全部' % t1['id'] in html

        # 已收口：聚焦只有 closed 工单（反向判据：不能只有执行中可见）
        html = client_full.get('/traveler?tab=run&stage=closed').data.decode('utf-8')
        assert t1['id'] in html
        assert t2['id'] not in html
        # 工单卡详情链接保留当前筛选，返回列表不丢泳道（P4/R4.2 领域词标签）
        assert '/traveler/ticket/%s?stage=已收口' % t1['id'] in html

        # 显式全部：都列出
        html = client_full.get('/traveler?tab=run&stage=all').data.decode('utf-8')
        assert t1['id'] in html and t2['id'] in html
        assert '/traveler/ticket/%s?stage=全部' % t1['id'] in html

    def test_ticket_detail_inline_has_tabs_and_back(self, client_full):
        """A3：?tab=run&ticket=TNNN 渲染执行页，tab bar 仍在，返回列表保留
        stage（P4/R4.2：URL 用领域词标签，响应不出 stage 码）。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        resp = client_full.get('/traveler?tab=run&ticket=%s&stage=closed' % t['id'])
        assert resp.status_code == 200
        html = resp.data.decode('utf-8')
        assert t['id'] in html
        assert 'tr-tabs' in html  # tab bar 仍在
        assert '/traveler?tab=run&stage=已收口' in html  # 返回列表保留筛选态（标签）

    def test_ticket_page_preserves_stage(self, client_full):
        """直达详情（/traveler/ticket/T?stage=Y）返回链接保留筛选泳道（P4/R4.2）。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        resp = client_full.get('/traveler/ticket/%s?stage=已收口' % t['id'])
        assert resp.status_code == 200
        html = resp.data.decode('utf-8')
        assert '/traveler?tab=run&stage=已收口' in html
        # 不带 stage 时返回默认列表，不携带 stage 参数
        html2 = client_full.get('/traveler/ticket/%s' % t['id']).data.decode('utf-8')
        assert '/traveler?tab=run&stage=' not in html2

    def test_print_has_no_tabs(self, client_full):
        """A4：打印页无 tablist/tr-tabs/?tab= 链接，无按钮。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        html = client_full.get('/traveler/ticket/%s/print' % t['id']).data.decode('utf-8')
        assert 'role="tablist"' not in html
        assert 'tr-tabs' not in html
        assert '?tab=' not in html
        assert '<button' not in html

    def test_legacy_routes_compat(self, client_full):
        """A5：/traveler 不 302；routes/roles 302；ticket 直连 200。"""
        _seed()
        r = client_full.get('/traveler')
        assert r.status_code == 200
        assert '需求池' in r.data.decode('utf-8')

        r = client_full.get('/traveler/routes')
        assert r.status_code == 302
        assert '/traveler?tab=routes' in r.headers.get('Location', '')
        r = client_full.get('/traveler/roles')
        assert r.status_code == 302
        assert '/traveler?tab=roles' in r.headers.get('Location', '')

        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        r = client_full.get('/traveler/ticket/%s' % t['id'])
        assert r.status_code == 200
        assert t['id'] in r.data.decode('utf-8')

    def test_tickets_api(self, client_full):
        """A6：空目录→items=[]；非法 status→400 BAD_STATUS；all→items 数组。"""
        r = client_full.get('/api/traveler/tickets?status=all')
        assert r.status_code == 200
        assert r.get_json()['data']['items'] == []

        r = client_full.get('/api/traveler/tickets?status=bogus')
        assert r.status_code == 200
        assert r.get_json()['code'] == 400
        assert 'BAD_STATUS' in r.get_json()['message']

        _seed()
        d = _create_demand(client_full, title='修复登录超时')
        _create_ticket(client_full, d['id'])
        r = client_full.get('/api/traveler/tickets?status=all')
        assert r.status_code == 200
        items = r.get_json()['data']['items']
        assert isinstance(items, list)
        assert len(items) == 1
        assert items[0]['title'] == '修复登录超时'

    def test_tab_badges(self, client_full):
        """A7（P3 口径）：2 待排 + 1 执行中 → 需求池徽标 2、工单徽标 1；归零后不显示。"""
        _seed()
        d1 = _create_demand(client_full, title='待排1')
        d2 = _create_demand(client_full, title='待排2')
        d3 = _create_demand(client_full, title='用于工单')
        t = _create_ticket(client_full, d3['id'])
        _set_ticket_assignment(t['id'], 'running')

        html = client_full.get('/traveler?tab=pool').data.decode('utf-8')
        assert 'tr-tab-badge">2' in html  # 需求池待排 2
        assert 'tr-tab-badge">1' in html  # 工单执行中 1

        # 归零：待排需求全排程 + 工单不再执行中（去掉 assignment → queued）
        for did in (d1['id'], d2['id']):
            dem = store.load_demand(did)
            dem['status'] = 'scheduled'
            store.save_demand(dem)
        tk = store.load_ticket(t['id'])
        tk.pop('assignment', None)
        store.save_ticket(tk)

        html = client_full.get('/traveler?tab=pool').data.decode('utf-8')
        assert '<span class="tr-tab-badge">' not in html  # 0 不显示徽标


class TestStageSingleSource:
    """A7（P3）：列表行 / 详情头 / 打印状态行三处同变（都取 stage() 的 label）。"""

    def test_list_detail_print_share_stage_label(self, client_full):
        _seed()
        d = _create_demand(client_full, title='三处同变')
        t = _create_ticket(client_full, d['id'])
        _set_ticket_assignment(t['id'], 'running')

        # working：列表行 + 详情 API + 打印状态行
        html = client_full.get('/traveler?tab=run&stage=working').data.decode('utf-8')
        assert t['id'] in html
        assert '执行中' in html
        det = client_full.get('/api/traveler/tickets/%s' % t['id']).get_json()['data']
        assert det['stage'] == 'working'
        assert det['stage_label'] == '执行中'
        phtml = client_full.get('/traveler/ticket/%s/print' % t['id']).data.decode('utf-8')
        assert '状态：执行中' in phtml

        # 收口后三处同变为 closed（改一处 stage()，三处同变）
        tk = store.load_ticket(t['id'])
        tk['status'] = 'verified'
        tk['finished_at'] = '2026-10-27T12:00:00'
        store.save_ticket(tk)
        html = client_full.get('/traveler?tab=run&stage=closed').data.decode('utf-8')
        assert t['id'] in html
        assert '已收口' in html
        det = client_full.get('/api/traveler/tickets/%s' % t['id']).get_json()['data']
        assert det['stage'] == 'closed'
        assert det['stage_label'] == '已收口'
        phtml = client_full.get('/traveler/ticket/%s/print' % t['id']).data.decode('utf-8')
        assert '状态：已收口' in phtml


class TestReadability:
    """v1.4.2 P2：结论卡置顶 / status 折叠 / 事件时间 / 头部耗时。"""

    def test_conclusion_card_sticky_and_fallback(self, app_full, client_full):
        """A6：结论卡 position:sticky；无 final 显示「尚无结论」；数据含 verdict/verdict_raw。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        html = client_full.get('/traveler/ticket/%s' % t['id']).data.decode('utf-8')
        # 结论卡置顶（CSS sticky）
        assert '.tr-conclusion { position: sticky' in html
        # 无 final 回退文案
        assert '尚无结论（' in html

        # 数据层：结论卡渲染所需 verdict/verdict_raw 由 API 返回
        with app_full.app_context():
            chat = session_driver.create_chat(t['id'], step='制作', role_id='developer')
            session_driver.mark_chat(chat['id'], 'done', verdict='pass',
                                     verdict_raw='```json\n{"verdict":"pass","summary":"完成制作","evidence":["x#L1"]}\n```')
        det = client_full.get('/api/traveler/tickets/%s' % t['id']).get_json()['data']
        c = [c for c in det['chats'] if c['id'] == chat['id']][0]
        assert c['verdict'] == 'pass'
        assert '完成制作' in c['verdict_raw']

    def test_status_fold_event_time_and_tech_toggle(self, app_full, client_full):
        """A7：status 折叠为「状态更新 ×N」、事件行带时间、技术流水开关持久化键。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        html = client_full.get('/traveler/ticket/%s' % t['id']).data.decode('utf-8')
        assert 'tr_show_tech' in html      # localStorage 持久化键
        assert '显示技术流水' in html       # 开关文案
        # 连续 status 折叠行的字面量在共用层（v1.5.2 P2/R2.3 移入 tr-events.js）
        assert '状态更新 ×' in _read_events_js()
        assert 'ev-time' in html           # 事件行时间 span（CSS 随 _chat_stream 注入）

        # 事件数据带 ts，供前端渲染 HH:MM:SS
        with app_full.app_context():
            chat = session_driver.create_chat(t['id'], step='制作', role_id='developer')
            session_driver.append_events(chat['id'], [
                {'type': 'status', 'payload': {'usage': {}}, 'ts': '2026-10-27T09:00:01'},
                {'type': 'status', 'payload': {'usage': {}}, 'ts': '2026-10-27T09:00:02'},
                {'type': 'status', 'payload': {'usage': {}}, 'ts': '2026-10-27T09:00:03'},
            ])
        evs = client_full.get('/api/traveler/chats/%s/events' % chat['id']).get_json()['data']
        assert [e['ts'] for e in evs] == ['2026-10-27T09:00:01', '2026-10-27T09:00:02',
                                          '2026-10-27T09:00:03']

    def test_header_duration_marker_and_chat_timestamps(self, app_full, client_full):
        """A8：头部耗时渲染；chat 的 started_at/finished_at 经 API 返回供耗时计算。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        html = client_full.get('/traveler/ticket/%s' % t['id']).data.decode('utf-8')
        assert '耗时 ' in html

        with app_full.app_context():
            chat = session_driver.create_chat(t['id'], step='制作', role_id='developer')
            session_driver.update_chat(chat['id'],
                                       started_at='2026-10-27T09:00:00',
                                       finished_at='2026-10-27T09:12:34')
        det = client_full.get('/api/traveler/tickets/%s' % t['id']).get_json()['data']
        c = [c for c in det['chats'] if c['id'] == chat['id']][0]
        assert c['started_at'] == '2026-10-27T09:00:00'
        assert c['finished_at'] == '2026-10-27T09:12:34'


class TestSidebarDedup:
    def test_ops_sidebar_has_no_ticket_item(self, client_full):
        """A9（traveler-svc 语义）：独立壳不渲染 PLW 侧栏导航；工单入口仍在 tab。

        v1.5.0 R1.1 起随工单页用自有 base.html（无 PLW 侧栏），「侧栏无工单项」
        由「不渲染任何侧栏导航」自然保证；PLW 壳的侧栏断言留在 PLW test_routes。
        """
        _seed()
        html = client_full.get('/traveler').data.decode('utf-8')
        # 独立壳：无 PLW 侧栏导航类
        assert 'item-menu' not in html
        assert 'aria-label="工单"' not in html
        # 工单入口仍在 tab（去重不丢入口）
        assert 'href="/traveler?tab=run"' in html


class TestFragMode:
    """v1.6.0 P1（§13.1 A3 修订）：frag=1 片段输出 vs 外壳标记。

    PLW 壳经同源代理取 ?frag=1 注入 #pane；外部直连仍出完整页。
    """

    def test_pool_frag_clean_and_full_marked(self, client_full):
        _seed()
        html = client_full.get('/traveler?tab=pool&frag=1').data.decode('utf-8')
        for bad in ('<!--frame-->', '<!DOCTYPE', '<!doctype', '<html', '<body'):
            assert bad not in html, f'frag 泄漏外壳标记：{bad}'
        assert '需求池' in html  # 页面独有文本

        full = client_full.get('/traveler?tab=pool').data.decode('utf-8')
        assert full.startswith('<!--frame-->')  # 外壳第一个字节
        for need in ('<!DOCTYPE', '<html', '<body'):
            assert need in full, f'整页缺少 {need}'
        assert '需求池' in full

    def test_ticket_detail_frag(self, client_full):
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        html = client_full.get('/traveler/ticket/%s?frag=1' % t['id']).data.decode('utf-8')
        assert '<html' not in html and '<body' not in html
        assert t['id'] in html
