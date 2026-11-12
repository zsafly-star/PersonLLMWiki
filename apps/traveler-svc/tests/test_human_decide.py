"""人工判定闭环测试（v1.4.2 P1）。

覆盖判据：
- A1 待人工信号：need_human 工单 awaiting_human 为对象；中断型 paused 为 null（反向）
- A2 通过：追加 kind=sign/by=manual/role=human，走 on.pass，原签名/证据不改，写 by=manual transition
- A3 退回：缺 reason → REASON_REQUIRED 且无写入；带 reason+target → kind=fail；target 越界 → BAD_TARGET
- A4 补充要求继续：不产生 verdict/签名，note 注入新 chat 的 prompt
- A5 徽标与 tab 计数：待人工徽标 + 工单 tab 徽标 = running + need_human
"""
import os
import time

import yaml

from settings import Config
from domain import store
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


def _mark_awaiting(tid, step='提出'):
    """把工单改造成存在未决 attention（P3 · D19 唯一待人工来源）。"""
    tk = store.load_ticket(tid)
    tk['current_step'] = step
    tk.setdefault('attention', []).append({
        'id': 'at_test01', 'step': step, 'question': '需要人工判断',
        'options': [], 'asked_by': 'cs001', 'asked_at': '2026-10-27T13:05:11',
    })
    store.save_ticket(tk)
    return tid


def _pass_events():
    text = ('完成\n```json\n{"verdict":"pass","summary":"ok",'
            '"evidence":["x#L1"]}\n```')
    return [
        {'type': 'final', 'payload': {'text': text}, 'ts': 't2', 'raw': text},
    ]


class TestAwaitingSignal:
    def test_need_human_signal_and_reverse(self, app_full, client_full):
        """A1：未决 attention → awaiting_human 携带 question/options；无 attention → null。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        _mark_awaiting(t['id'])
        det = client_full.get('/api/traveler/tickets/%s' % t['id']).get_json()['data']
        aw = det['awaiting_human']
        assert aw['step'] == '提出'
        assert aw['chat_id'] == 'cs001'
        assert aw['verdict'] == 'need_human'
        assert aw['since'] == '2026-10-27T13:05:11'
        assert aw['attention_id'] == 'at_test01'
        assert aw['question'] == '需要人工判断'

        # 反向：旧式 paused（读入归一 confirmed）无未决 attention → null
        d2 = _create_demand(client_full, title='中断需求')
        t2 = _create_ticket(client_full, d2['id'])
        tk = store.load_ticket(t2['id'])
        tk['status'] = 'paused'   # D18：读入归一为 confirmed，不构成待人工
        tk['current_step'] = '提出'
        store.save_ticket(tk)
        det2 = client_full.get('/api/traveler/tickets/%s' % t2['id']).get_json()['data']
        assert det2['awaiting_human'] is None


class TestDecidePass:
    def test_pass_append_manual_signature_and_jump(self, app_full, client_full):
        """A2：通过 → 追加 sign/by=manual/role=human，走 on.pass，原签名不改。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = _mark_awaiting(t['id'])

        before = store.load_ticket(tid)['signatures']  # attention 不产生签名

        r = client_full.post('/api/traveler/tickets/%s/step/提出/decide' % tid,
                             json={'action': 'pass'})
        assert r.status_code == 200
        assert r.get_json()['code'] == 200

        tk = store.load_ticket(tid)
        assert tk['status'] == 'confirmed'   # D18：decide 不写 running/paused
        assert tk['current_step'] == '制作'  # 提出 on.pass = 制作

        sigs = tk['signatures']
        assert len(sigs) == 1              # 仅新增的人工签
        last = sigs[-1]
        assert last['kind'] == 'sign'
        assert last['by'] == 'manual'
        assert last['role'] == 'human'
        assert last['verdict'] == 'pass'
        # 原签名一字不改（本来就没有）
        assert sigs[:-1] == before
        # 写了一条 by=manual 的 transition
        assert tk['transitions'][-1]['by'] == 'manual'
        assert tk['transitions'][-1]['verdict'] == 'pass'
        assert tk['transitions'][-1]['to_step'] == '制作'
        # attention 已被解决（D19：判定即人的回答）
        assert all(a.get('resolved_at') for a in tk['attention'])


class TestDecideFail:
    def test_fail_reason_required_no_write(self, app_full, client_full):
        """A3：退回缺 reason → 400 REASON_REQUIRED，且无任何写入。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = _mark_awaiting(t['id'])
        n_sig = len(store.load_ticket(tid)['signatures'])
        n_tr = len(store.load_ticket(tid)['transitions'])

        r = client_full.post('/api/traveler/tickets/%s/step/提出/decide' % tid,
                             json={'action': 'fail'})
        assert r.get_json()['code'] == 400
        assert 'REASON_REQUIRED' in r.get_json()['message']
        tk = store.load_ticket(tid)
        assert len(tk['signatures']) == n_sig
        assert len(tk['transitions']) == n_tr
        assert tk['status'] == 'confirmed'   # D18：不再写 paused

    def test_fail_with_target(self, app_full, client_full):
        """A3：退回填理由选目标 → 追加 kind=fail/by=manual/reason，按目标跳转。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = _mark_awaiting(t['id'])

        r = client_full.post('/api/traveler/tickets/%s/step/提出/decide' % tid,
                             json={'action': 'fail', 'reason': '退回重做', 'target': '制作'})
        assert r.get_json()['code'] == 200

        tk = store.load_ticket(tid)
        sig = tk['signatures'][-1]
        assert sig['kind'] == 'fail'
        assert sig['by'] == 'manual'
        assert sig['reason'] == '退回重做'
        assert tk['current_step'] == '制作'

    def test_fail_bad_target(self, app_full, client_full):
        """A3：target 越界 → 400 BAD_TARGET，且无写入。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = _mark_awaiting(t['id'])
        n_sig = len(store.load_ticket(tid)['signatures'])

        r = client_full.post('/api/traveler/tickets/%s/step/提出/decide' % tid,
                             json={'action': 'fail', 'reason': '理由', 'target': '不存在'})
        assert r.get_json()['code'] == 400
        assert 'BAD_TARGET' in r.get_json()['message']
        assert len(store.load_ticket(tid)['signatures']) == n_sig


class TestDecideRework:
    def test_rework_writes_kind_rework(self, app_full, client_full):
        """退回(重做) → kind=rework，走 on.rework 缺省回退。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = _mark_awaiting(t['id'])

        r = client_full.post('/api/traveler/tickets/%s/step/提出/decide' % tid,
                             json={'action': 'rework', 'reason': '重做'})
        assert r.get_json()['code'] == 200
        sig = store.load_ticket(tid)['signatures'][-1]
        assert sig['kind'] == 'rework'
        assert sig['by'] == 'manual'


class TestDecideResume:
    def test_resume_no_signature_and_note_passed(self, app_full, client_full, monkeypatch):
        """A4：补充要求继续不产生签名；note 经 reply job 传给 resume_ticket（R3.4）。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = _mark_awaiting(t['id'])
        n_sig = len(store.load_ticket(tid)['signatures'])

        captured = {}

        def fake_resume(tid2, note=None):
            captured['note'] = note
            return {'ok': True, 'ticket': store.load_ticket(tid2)}

        monkeypatch.setattr(dispatch, 'resume_ticket', fake_resume)

        r = client_full.post('/api/traveler/tickets/%s/step/提出/decide' % tid,
                             json={'action': 'resume', 'note': '补充XYZ'})
        assert r.get_json()['code'] == 200
        # reply job 由 conftest 的 JobRunner（interval=0.05s）消费
        deadline = time.time() + 5
        while 'note' not in captured and time.time() < deadline:
            time.sleep(0.02)
        assert captured['note'] == '补充XYZ'
        # 无任何新签名
        assert len(store.load_ticket(tid)['signatures']) == n_sig

    def test_resume_requires_note(self, app_full, client_full):
        """A4：补充要求缺 note → NOTE_REQUIRED。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = _mark_awaiting(t['id'])
        r = client_full.post('/api/traveler/tickets/%s/step/提出/decide' % tid,
                             json={'action': 'resume'})
        assert r.get_json()['code'] == 400
        assert 'NOTE_REQUIRED' in r.get_json()['message']

    def test_execute_sub_session_injects_extra_note(self, app_full, client_full, monkeypatch):
        """A4：note 注入子会话 prompt（【补充要求】段）。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']

        seen = {}

        def fake(prompt, session_id=None, cwd=None, timeout=900):
            seen['prompt'] = prompt
            return {'success': True, 'dsh_session_id': 'sess-1',
                    'events': _pass_events(), 'error': '', 'exit_code': 0,
                    'session_not_exist': False}

        monkeypatch.setattr('runtime.dsh.run_headless_json', fake)

        with app_full.app_context():
            tk = store.load_ticket(tid)
            tk['status'] = 'running'
            store.save_ticket(tk)
            chat = session_driver.create_chat(tid, step='提出', role_id='proposer')
            dispatch._execute_sub_session(
                app_full, tid, '提出', chat['id'], 'fake.lock', extra_note='补充XYZ')

        assert '【补充要求】' in seen['prompt']
        assert '补充XYZ' in seen['prompt']


class TestBadgeAndTabCount:
    def test_tab_badge_and_list_label(self, app_full, client_full):
        """A5（P3 口径）：工单 tab 徽标 = working + person_answer；列表行用 stage 标签。"""
        _seed()
        d1 = _create_demand(client_full, title='运行中需求')
        t1 = _create_ticket(client_full, d1['id'])
        tk = store.load_ticket(t1['id'])
        tk['assignment'] = {'id': 'as_badge1', 'chat_id': '', 'state': 'running',
                            'started_at': '2026-10-27T09:00:00', 'ended_at': '', 'end_reason': ''}
        store.save_ticket(tk)

        d2 = _create_demand(client_full, title='待人工需求')
        t2 = _create_ticket(client_full, d2['id'])
        _mark_awaiting(t2['id'])

        # 工单 tab 徽标 = working 1 + person_answer 1 = 2
        html = client_full.get('/traveler?tab=run').data.decode('utf-8')
        assert 'tr-tab-badge">2' in html

        # person_answer 列表里 need_human 工单显示「待人工判断」
        html = client_full.get('/traveler?tab=run&stage=person_answer').data.decode('utf-8')
        assert t2['id'] in html
        assert '待人工判断' in html

        # 反向：普通阻塞（无 attention）显示「阻塞 · 失败」，不进徽标
        d3 = _create_demand(client_full, title='普通阻塞需求')
        t3 = _create_ticket(client_full, d3['id'])
        tk = store.load_ticket(t3['id'])
        tk['last_report'] = {'report': 'blocked', 'at': '2026-10-27T10:00:00'}
        tk['assignment'] = {'id': 'as_badge3', 'chat_id': '', 'state': 'ended',
                            'started_at': '2026-10-27T09:30:00',
                            'ended_at': '2026-10-27T10:00:00', 'end_reason': 'paused'}
        store.save_ticket(tk)
        html = client_full.get('/traveler?tab=run&stage=person_blocked').data.decode('utf-8')
        assert t3['id'] in html
        assert '阻塞 · 失败' in html
        # 徽标数不变（blocked 不计）
        html = client_full.get('/traveler?tab=run&stage=person_blocked').data.decode('utf-8')
        assert 'tr-tab-badge">2' in html
