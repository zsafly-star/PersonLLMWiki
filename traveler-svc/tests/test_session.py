"""会话调度层测试（v1.4.0 P2）。

覆盖判据：
- A1 角色提示词真的进会话（build_prompt / run_sub_session user 回合）
- A4 会话树：主对话 parent_id=NULL，子对话指向主对话
- A5 会话全文：事件按 (chat_id, seq) 落库与分页
- A6 事件入库：--json 事件流逐行解析、非 JSON 容错、session 取 sessionId
- A7 工序签只追加不擦除（多步派发跑通）
- A11 幂等：同一工序已有 running chat 时复用，不再新建
- A12 续接/状态门禁：start/resume/cancel 的状态约束
- A16 reap_chats 僵死收口：running chat → interrupted + 工单 paused + 释放租约
- A17 中断恢复：session_not_exist → SESSION_NOT_EXIST/lost；EXEC_ERROR → interrupted
"""
import os
import threading

import yaml
import pytest

from settings import Config
from domain import store
from domain.stage import stage
from runtime import dispatch
from runtime import session_driver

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


def _seed_roles_and_route(workspace_required=True):
    for rid in ROLE_IDS:
        _write_role(rid)
    _write_route('bugfix', BUGFIX_V3_STEPS, workspace_required=workspace_required)


def _create_demand(client, title='修复登录超时'):
    resp = client.post('/api/traveler/demands', json={'title': title})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()['data']


def _create_ticket(client, demand_id, route='bugfix', workspace='D:/repo/x'):
    resp = client.post('/api/traveler/tickets', json={
        'demand_id': demand_id, 'route': route, 'workspace': workspace})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()['code'] == 200, resp.get_json()
    return resp.get_json()['data']


def _pass_events(text=None):
    text = text or ('完成\n```json\n{"verdict":"pass","summary":"ok",'
                    '"evidence":["x#L1"]}\n```')
    return [
        {'type': 'session', 'payload': {'sessionId': 'sess-1'}, 'ts': 't0', 'raw': ''},
        {'type': 'status', 'payload': {'usage': {'inputTokens': 10, 'outputTokens': 5}},
         'ts': 't1', 'raw': ''},
        {'type': 'final', 'payload': {'text': text}, 'ts': 't2', 'raw': text},
    ]


class TestBuildPrompt:
    def test_prompt_contains_role_and_mark(self, app_full):
        """A1（R2.4 拆分后）：角色规范仍在；需求/门槛不再内联；工具指令进 prompt。"""
        _seed_roles_and_route()
        route = store.load_route('bugfix')
        step = store.find_step(route, '制作')
        role = store.load_role('developer')
        ticket = {'id': 'T001', 'demand': 'RQ001'}
        demand = {'title': '修复登录超时', 'body': '正文内容'}

        p = session_driver.build_prompt(ticket, route, step, role, demand)
        assert '角色规范-developer' in p          # A1：角色规范仍在
        assert '[role-mark:' in p                  # A1 测试钩子
        assert 'traveler_verdict' in p             # R2.4：结论用工具交
        assert 'traveler_context' in p             # R2.4：上下文用工具取
        # R2.4：以下内容不再内联（防反弹反向断言）
        assert 'pytest' not in p                   # 门槛不注入
        assert '需求标题：修复登录超时' not in p    # 需求不注入
        assert '需求正文：正文内容' not in p

    def test_prompt_compact(self, app_full):
        """R2.4：prompt ≤40 行且 ≤2 KiB（防反弹）。"""
        _seed_roles_and_route()
        route = store.load_route('bugfix')
        step = store.find_step(route, '制作')
        role = store.load_role('developer')
        demand = {'title': '修复登录超时', 'body': '正文' * 5000}  # 万字正文也不进 prompt
        p = session_driver.build_prompt(
            {'id': 'T001', 'demand': 'RQ001'}, route, step, role, demand)
        assert len(p.splitlines()) <= 40
        assert len(p.encode('utf-8')) <= 2048


class TestEventStore:
    def test_append_and_list_events(self, app_full):
        """A5：事件按 (chat_id, seq) 落库、尾部升序、before_seq 分页。"""
        _seed_roles_and_route()
        with app_full.app_context():
            chat = session_driver.create_chat('T001', step='制作', role_id='developer')
            cid = chat['id']
            session_driver.append_events(cid, [
                {'type': 'text', 'payload': {'role': 'user', 'text': 'hi'}, 'ts': 't1'},
                {'type': 'final', 'payload': {'text': 'ok'}, 'ts': 't2'},
                {'type': 'status', 'payload': {'usage': {}}, 'ts': 't3'},
            ])
            evs = session_driver.list_events(cid)
            assert [e['type'] for e in evs] == ['text', 'final', 'status']
            assert [e['seq'] for e in evs] == [1, 2, 3]
            # payload 还原为 dict
            assert evs[0]['payload']['text'] == 'hi'

            page = session_driver.list_events(cid, before_seq=3, limit=2)
            assert [e['seq'] for e in page] == [1, 2]

    def test_parse_json_events(self):
        """A6：逐行解析 --json 事件流，取 sessionId，非 JSON 行容错。"""
        from runtime import dsh as dsh_bridge
        stdout = (
            '{"type":"session","sessionId":"sess-9"}\n'
            '{"type":"status","usage":{"inputTokens":3}}\n'
            '{"type":"final","text":"done"}\n'
            'not-a-json-line\n'
        )
        events, sid = dsh_bridge._parse_json_events(stdout)
        assert sid == 'sess-9'
        assert [e['type'] for e in events] == ['session', 'status', 'final', 'unknown']
        assert events[3]['raw'] == 'not-a-json-line'
        assert events[3]['type'] == 'unknown'


class TestRunSubSession:
    def test_success_records_user_and_events(self, app_full, monkeypatch):
        """A1+A6：user 回合含 prompt，session 事件落库，token 计数。"""
        _seed_roles_and_route()

        def fake(prompt, session_id=None, cwd=None, timeout=900):
            return {'success': True, 'dsh_session_id': 'sess-1',
                    'events': _pass_events(), 'error': '', 'exit_code': 0,
                    'session_not_exist': False}
        monkeypatch.setattr('runtime.dsh.run_headless_json', fake)

        with app_full.app_context():
            chat = session_driver.create_chat('T001', step='制作', role_id='developer')
            res = session_driver.run_sub_session(chat['id'], '你好', cwd=None)
            assert res['ok'] is True
            assert res['dsh_session_id'] == 'sess-1'

            evs = session_driver.list_events(chat['id'])
            assert evs[0]['type'] == 'text'
            assert evs[0]['payload']['role'] == 'user'
            assert evs[0]['payload']['text'] == '你好'
            assert any(e['type'] == 'final' for e in evs)

            c = session_driver.get_chat(chat['id'])
            assert c['dsh_session_id'] == 'sess-1'
            assert c['tokens_in'] == 10
            assert c['tokens_out'] == 5

    def test_session_not_exist_lost(self, app_full, monkeypatch):
        """A17：续接的 session 不存在 → SESSION_NOT_EXIST / lost。"""
        _seed_roles_and_route()

        def fake(prompt, session_id=None, cwd=None, timeout=900):
            return {'success': False, 'dsh_session_id': None, 'events': [],
                    'error': 'session does not exist', 'exit_code': 1,
                    'session_not_exist': True}
        monkeypatch.setattr('runtime.dsh.run_headless_json', fake)

        with app_full.app_context():
            chat = session_driver.create_chat('T001', step='制作', role_id='developer')
            res = session_driver.run_sub_session(chat['id'], 'hi', cwd=None, session_id='sess-old')
            assert res['ok'] is False
            assert res['code'] == 'SESSION_NOT_EXIST'
            c = session_driver.get_chat(chat['id'])
            assert c['status'] == 'lost'
            assert c['code'] == 'SESSION_NOT_EXIST'

    def test_exec_error_interrupted(self, app_full, monkeypatch):
        """A17：执行失败（有 dsh_session_id）→ EXEC_ERROR / interrupted。"""
        _seed_roles_and_route()

        def fake(prompt, session_id=None, cwd=None, timeout=900):
            return {'success': False, 'dsh_session_id': 'sess-1', 'events': [],
                    'error': 'boom', 'exit_code': 1, 'session_not_exist': False}
        monkeypatch.setattr('runtime.dsh.run_headless_json', fake)

        with app_full.app_context():
            chat = session_driver.create_chat('T001', step='制作', role_id='developer')
            res = session_driver.run_sub_session(chat['id'], 'hi', cwd=None)
            assert res['ok'] is False
            assert res['code'] == 'EXEC_ERROR'
            c = session_driver.get_chat(chat['id'])
            assert c['status'] == 'interrupted'
            assert c['code'] == 'EXEC_ERROR'

    def test_first_run_session_lost(self, app_full, monkeypatch):
        """A17：首跑无 sessionId 且失败 → SESSION_LOST / lost。"""
        _seed_roles_and_route()

        def fake(prompt, session_id=None, cwd=None, timeout=900):
            return {'success': False, 'dsh_session_id': None, 'events': [],
                    'error': 'x', 'exit_code': 1, 'session_not_exist': False}
        monkeypatch.setattr('runtime.dsh.run_headless_json', fake)

        with app_full.app_context():
            chat = session_driver.create_chat('T001', step='制作', role_id='developer')
            res = session_driver.run_sub_session(chat['id'], 'hi', cwd=None)
            assert res['ok'] is False
            assert res['code'] == 'SESSION_LOST'
            assert session_driver.get_chat(chat['id'])['status'] == 'lost'


class TestDispatchLoop:
    def test_full_pass_accumulates_signatures(self, app_full, client_full, monkeypatch):
        """A7：多步派发跑通，每道工序追加一条 sign，不擦除；树指向主对话。"""
        _seed_roles_and_route()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']

        def fake(prompt, session_id=None, cwd=None, timeout=900):
            return {'success': True, 'dsh_session_id': 'sess-1',
                    'events': _pass_events(), 'error': '', 'exit_code': 0,
                    'session_not_exist': False}
        monkeypatch.setattr('runtime.dsh.run_headless_json', fake)
        monkeypatch.setattr('domain.transition.run_gate',
                            lambda gates, cwd=None: ('pass', ''))

        with app_full.app_context():
            root = session_driver.create_chat(tid, parent_id=None, step='', role_id='')
            tk = store.load_ticket(tid)
            tk['root_chat'] = root['id']
            tk['status'] = 'running'
            store.save_ticket(tk)
            dispatch._dispatch_loop(app_full, tid)

        with app_full.app_context():
            tk = store.load_ticket(tid)
            assert tk['status'] == 'verified'
            assert tk['current_step'] == ''
            # A7：工序签逐条追加，不擦除
            assert [s['step'] for s in tk['signatures']] == ['提出', '制作', '自检', '专检', '收口']
            assert all(s['verdict'] == 'pass' for s in tk['signatures'])
            # 每道工序一条跳转记录
            assert len(tk['transitions']) == 5

            # A4：子对话 parent_id 指向主对话
            chats = session_driver.list_ticket_chats(tid)
            assert len(chats) == 6  # 1 主对话 + 5 子对话
            root_chat = chats[0]
            assert root_chat['parent_id'] is None
            for c in chats[1:]:
                assert c['parent_id'] == root_chat['id']
                assert c['status'] == 'done'

    def test_need_human_pauses(self, app_full, client_full, monkeypatch):
        """D20：文本 need_human 归一为 fail 落地（verdict_raw 保留），停链 person_blocked。"""
        _seed_roles_and_route()
        # 专用路线：fail → pause（归一为 fail 后停链，避免自循环跑满 20 轮）
        _write_route('nh_route', [
            {'id': '提出', 'type': '开卡', 'role': 'proposer',
             'exit': '齐全', 'on': {'pass': 'done', 'fail': 'pause'}},
        ])
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'], route='nh_route')
        tid = t['id']

        def fake(prompt, session_id=None, cwd=None, timeout=900):
            text = '```json\n{"verdict":"need_human","summary":"要人","evidence":[]}\n```'
            return {'success': True, 'dsh_session_id': 'sess-1',
                    'events': [
                        {'type': 'final', 'payload': {'text': text}, 'ts': 't', 'raw': text},
                    ], 'error': '', 'exit_code': 0, 'session_not_exist': False}
        monkeypatch.setattr('runtime.dsh.run_headless_json', fake)
        monkeypatch.setattr('domain.transition.run_gate',
                            lambda gates, cwd=None: ('pass', ''))

        with app_full.app_context():
            tk = store.load_ticket(tid)
            tk['status'] = 'running'
            store.save_ticket(tk)
            dispatch._dispatch_loop(app_full, tid)

        with app_full.app_context():
            tk = store.load_ticket(tid)
            assert tk['status'] == 'confirmed'      # D18：不再写 paused
            assert tk['last_report']['report'] == 'failed'
            assert stage(tk)[0] == 'person_blocked'
            assert tk['assignment']['state'] == 'ended'
            # 归一落 fail，原值保留在 verdict_raw（A6 反向口径：final 原文含 need_human）
            c = session_driver.list_ticket_chats(tid)[0]
            assert c['verdict'] == 'fail'
            assert c['code'] == 'NEED_HUMAN_NORMALIZED'
            assert 'need_human' in c['verdict_raw']


class TestTicketLifecycle:
    def test_run_step_reuses_running_chat(self, app_full, client_full, monkeypatch):
        """A11：同工序已有 running chat 时，手动触发复用，不再新建/不执行。"""
        _seed_roles_and_route()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']

        with app_full.app_context():
            chat = session_driver.create_chat(tid, step='提出', role_id='proposer')
            session_driver.update_chat(chat['id'], status='running')
            cid = chat['id']

        def fake(prompt, session_id=None, cwd=None, timeout=900):
            raise AssertionError('已有 running chat，不应再执行')
        monkeypatch.setattr('runtime.dsh.run_headless_json', fake)

        r = client_full.post('/api/traveler/tickets/%s/step/提出/run' % tid)
        assert r.status_code == 200
        assert r.get_json()['data']['chat_id'] == cid

    def test_start_ticket_requires_confirmed(self, app_full, client_full):
        """A12：start 只接受活跃（confirmed）；终态（verified）被拒（D18）。"""
        _seed_roles_and_route()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']
        with app_full.app_context():
            tk = store.load_ticket(tid)
            tk['status'] = 'verified'   # 旧测试用 running 造非活跃；D18 归一后须用终态
            tk['finished_at'] = '2026-11-01T00:00:00'
            store.save_ticket(tk)
        r = client_full.post('/api/traveler/tickets/%s/start' % tid)
        assert r.get_json()['code'] == 400
        assert 'TICKET_DONE' in r.get_json()['message']

    def test_resume_requires_active(self, app_full, client_full):
        """A12（P3 口径）：非终态即可 resume；终态（verified）被拒。"""
        _seed_roles_and_route()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']
        with app_full.app_context():
            tk = store.load_ticket(tid)
            tk['status'] = 'verified'
            tk['finished_at'] = '2026-11-01T00:00:00'
            store.save_ticket(tk)
        r = client_full.post('/api/traveler/tickets/%s/resume' % tid)
        assert r.get_json()['code'] == 400
        assert 'TICKET_NOT_PAUSED' in r.get_json()['message']

    def test_cancel_ticket(self, app_full, client_full):
        """Q5：取消置 cancelled，pending/running chat 置 interrupted。"""
        _seed_roles_and_route()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']
        with app_full.app_context():
            session_driver.create_chat(tid, step='提出', role_id='proposer')
        r = client_full.post('/api/traveler/tickets/%s/cancel' % tid)
        assert r.get_json()['code'] == 200
        with app_full.app_context():
            tk = store.load_ticket(tid)
            assert tk['status'] == 'cancelled'
            chats = session_driver.list_ticket_chats(tid)
            assert all(c['status'] == 'interrupted' for c in chats)

    def test_cancel_releases_demand_to_pool(self, app_full, client_full):
        """取消工单后需求回退待排，可重新排程（不再 DEMAND_NOT_POOL）。"""
        _seed_roles_and_route()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']

        with app_full.app_context():
            assert store.load_demand(d['id'])['status'] == 'scheduled'

        r = client_full.post('/api/traveler/tickets/%s/cancel' % tid)
        assert r.get_json()['code'] == 200

        with app_full.app_context():
            assert store.load_demand(d['id'])['status'] == 'pool'

        # 取消后能重新为该需求建工单，不再被 DEMAND_NOT_POOL 拒绝
        t2 = _create_ticket(client_full, d['id'])
        assert t2['id'] != tid

    def test_skip_step_requires_reason(self, app_full, client_full):
        """D15：免除工序必须带 reason。"""
        _seed_roles_and_route()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']
        r = client_full.post('/api/traveler/tickets/%s/step/提出/skip' % tid, json={})
        assert r.get_json()['code'] == 400
        assert 'SKIP_REASON_REQUIRED' in r.get_json()['message']


class TestReapChats:
    def test_reap_chats(self, app_full, client_full):
        """A16+A8：reap_chats 收口 chat + assignment(interrupted) + report blocked。"""
        _seed_roles_and_route()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']

        lock_path = dispatch._claim(tid, '制作')
        assert lock_path is not None

        with app_full.app_context():
            tk = store.load_ticket(tid)
            tk['status'] = 'running'
            tk['assignment'] = {          # 模拟派发中（R3.2 写点）
                'id': 'as_reap', 'chat_id': '', 'state': 'running',
                'started_at': '2026-11-01T00:00:00',
                'ended_at': '', 'end_reason': '',
            }
            store.save_ticket(tk)
            chat = session_driver.create_chat(tid, step='制作', role_id='developer')
            session_driver.update_chat(chat['id'], status='running')

        with app_full.app_context():
            n = dispatch.reap_chats()
            assert n == 1
            c = session_driver.list_ticket_chats(tid)[0]
            assert c['status'] == 'interrupted'
            assert c['code'] == 'INTERRUPTED'
            tk = store.load_ticket(tid)
            assert tk['status'] == 'confirmed'          # D18：不再写 paused
            assert tk['assignment']['state'] == 'ended'
            assert tk['assignment']['end_reason'] == 'interrupted'
            assert tk['last_report']['report'] == 'blocked'
            assert stage(tk)[0] == 'person_blocked'    # A8：stage ∈ person_*

        # 租约已释放
        assert not os.path.isfile(lock_path)


class TestConcurrency:
    def test_same_step_concurrent_run_conflict(self, app_full, client_full, monkeypatch):
        """A6：同一工单同一工序并发派发两次 → 一次 CLAIM_CONFLICT、只产生一个 chat。"""
        _seed_roles_and_route()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']

        # 后台线程不做真实执行（不依赖 DSH），也不释放锁/改 status，
        # 确保第二次派发命中租约冲突而非 A11 幂等复用。
        monkeypatch.setattr(dispatch, '_execute_sub_session',
                            lambda *a, **k: {'action': 'pause', 'target': '提出'})

        with app_full.app_context():
            r1 = dispatch.run_ticket_step(tid, '提出')
            r2 = dispatch.run_ticket_step(tid, '提出')

        assert r1['ok'] is True
        assert r2['ok'] is False
        assert r2['code'] == 'CLAIM_CONFLICT'

        with app_full.app_context():
            step_chats = [c for c in session_driver.list_ticket_chats(tid)
                          if c['step'] == '提出']
            assert len(step_chats) == 1


class TestWorkspaceLock:
    def test_no_workspace_patch_interface(self, client_full):
        """A10：工单无修改 workspace 的接口（PATCH → 405），workspace 创建后不可改。"""
        _seed_roles_and_route()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'], workspace='D:/repo/x')
        resp = client_full.patch('/api/traveler/tickets/%s' % t['id'],
                                 json={'workspace': 'D:/other'})
        assert resp.status_code == 405
        assert store.load_ticket(t['id'])['workspace'] == 'D:/repo/x'

    def test_sub_session_cwd_is_workspace(self, app_full, client_full, monkeypatch):
        """A10：子会话以工单 workspace 为 cwd（会话落该 cwd 分区，D9）。"""
        _seed_roles_and_route()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'], workspace='D:/repo/real')
        tid = t['id']

        seen = {}

        def fake(prompt, session_id=None, cwd=None, timeout=900):
            seen['cwd'] = cwd
            return {'success': True, 'dsh_session_id': 'sess-1',
                    'events': _pass_events(), 'error': '', 'exit_code': 0,
                    'session_not_exist': False}
        monkeypatch.setattr('runtime.dsh.run_headless_json', fake)

        with app_full.app_context():
            chat = session_driver.create_chat(tid, step='提出', role_id='proposer')
            dispatch._execute_sub_session(app_full, tid, '提出', chat['id'], 'fake.lock')

        assert seen['cwd'] == 'D:/repo/real'


class TestSkillGovernance:
    def test_prompt_disables_skill(self, app_full):
        """A12：角色 prompt 显式禁用 skill 工具（D12 第一步）。"""
        _seed_roles_and_route()
        route = store.load_route('bugfix')
        step = store.find_step(route, '制作')
        role = store.load_role('developer')
        p = session_driver.build_prompt({'id': 'T001', 'demand': 'RQ001'},
                                        route, step, role, None)
        assert '不要调用 skill 工具' in p

    def test_pure_conversation_has_zero_skill_calls(self, app_full, monkeypatch):
        """A12：纯对话工序跑完，事件流里 skill 类 tool_call 条数为 0。"""
        _seed_roles_and_route()

        def fake(prompt, session_id=None, cwd=None, timeout=900):
            return {'success': True, 'dsh_session_id': 'sess-1',
                    'events': [
                        {'type': 'text', 'payload': {'role': 'assistant', 'text': 'ok'}, 'ts': 't1'},
                        {'type': 'final', 'payload': {'text': '```json\n{"verdict":"pass"}\n```'}, 'ts': 't2'},
                    ], 'error': '', 'exit_code': 0, 'session_not_exist': False}
        monkeypatch.setattr('runtime.dsh.run_headless_json', fake)

        with app_full.app_context():
            chat = session_driver.create_chat('T001', step='制作', role_id='developer')
            session_driver.run_sub_session(chat['id'], '纯对话', cwd=None)
            evs = session_driver.list_events(chat['id'])
            assert session_driver.count_skill_calls(evs) == 0

    def test_count_skill_calls_detects_pollution(self):
        """A12：计数函数能识别 skill 污染（保证校验不是空转）。"""
        evs = [
            {'type': 'tool_call', 'payload': {'tool': 'skill', 'name': 'personllmwiki-memory'}, 'ts': 't1'},
            {'type': 'tool_call', 'payload': {'tool': 'read_file', 'name': 'read'}, 'ts': 't2'},
        ]
        assert session_driver.count_skill_calls(evs) == 1
