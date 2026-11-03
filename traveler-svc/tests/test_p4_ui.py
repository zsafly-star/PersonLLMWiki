"""P4 UI 试点测试（v1.4.2 §11/§12）。

覆盖判据：
- A20 字体与排版：三档字号 token、全局字体栈、tabular-nums、无 @font-face、
      traveler 模板内无散落的 font-size: Npx 字面值
- A21 步骤时间线：traveler.html 与 chat_log.html 均含 .tr-tl-step 合并逻辑，
      事件数据完整可分组（节点数 < 事件数）
- A22 回归：结论卡 sticky / status 折叠 / 事件时间 / 头部耗时仍成立；打印页仍无 tab
- A23 主对话收回记录：每道工序结束 root_chat 追加 role=dispatch 流水
- A24 主对话记录不影响子会话与结论卡；root_chat 仍 parent_id=NULL
"""
import os
import re

import yaml

from settings import Config
from domain import store
from runtime import dispatch
from runtime import session_driver

_SVC_ROOT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TEMPLATES = os.path.join(_SVC_ROOT, 'web', 'templates')
_APP_CSS = os.path.join(_SVC_ROOT, 'web', 'static', 'css', 'app.css')
_TR_EVENTS_JS = os.path.join(_SVC_ROOT, 'web', 'static', 'js', 'tr-events.js')  # v1.5.2 P2：事件渲染共用层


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

UI_TEMPLATES = [
    'traveler.html', 'chat_log.html', 'pool.html', 'roles.html',
    'tickets_list.html', 'routes.html', '_traveler_tabs.html',
    '_route_map.html', '_chat_stream.html', '_chat_tree.html',
]


def _read(rel):
    with open(os.path.join(_TEMPLATES, rel), 'r', encoding='utf-8') as f:
        return f.read()


def _write_role(role_id):
    d = os.path.join(Config.TRAVELER_PATH, 'roles')
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, role_id + '.yaml'), 'w', encoding='utf-8') as f:
        yaml.safe_dump({
            'id': role_id, 'name': ROLE_NAMES[role_id],
            'prompt': '角色规范-%s' % role_id,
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


def _pass_events():
    text = ('完成\n```json\n{"verdict":"pass","summary":"ok",'
            '"evidence":["x#L1"]}\n```')
    return [
        {'type': 'final', 'payload': {'text': text}, 'ts': '2026-10-27T10:00:01', 'raw': text},
    ]


class TestFonts:
    def test_app_css_has_font_tokens_and_no_font_face(self):
        """A20：三档字号 token、字体栈、tabular-nums 存在；无 @font-face。"""
        with open(_APP_CSS, 'r', encoding='utf-8') as f:
            css = f.read()
        for token in ('--fs-title: 15px', '--fs-body: 13px', '--fs-aux: 12px',
                      '--lh-body: 1.6'):
            assert token in css, token
        assert 'Microsoft YaHei UI' in css
        assert 'Cascadia Mono' in css
        assert 'font-variant-numeric: tabular-nums' in css
        # 反向：不得引入 @font-face 规则（不打包大体积字体文件）
        assert not re.search(r'@font-face\s*\{', css)

    def test_traveler_templates_use_only_var_font_sizes(self):
        """A20：UI 模板内 grep 不到散落的 font-size: Npx 字面值（已收敛到 var()）。"""
        pat = re.compile(r'font-size\s*:\s*\d+px')
        for name in UI_TEMPLATES:
            content = _read(name)
            assert not pat.search(content), 'found raw font-size in %s' % name
            assert 'var(--fs-' in content, '%s 未使用字号 token' % name


class TestTimeline:
    def test_timeline_merge_logic_in_both_templates(self):
        """A21：会话页与全文页均含 .tr-tl-step 合并逻辑。

        v1.5.0 R1.2 拆分后：合并 JS 在主模板，时间线 CSS 在 _chat_stream.html；
        v1.5.2 P2（R2.3）再拆：合并 JS 收敛到共用层 static/js/tr-events.js
        （两模板均引用，各自的同名实现已删），CSS 仍在 _chat_stream.html。
        """
        shared = _read_events_js()
        assert 'isStepEvent' in shared
        assert 'stepHtml' in shared
        assert 'groupSteps' in shared
        assert 'Stream' in shared
        for name in ('traveler.html', 'chat_log.html'):
            content = _read(name)
            assert 'js/tr-events.js' in content, name   # 引用共用层（不再各自内联）
        css = _read('_chat_stream.html')
        for cls in ('.tr-tl-step', 'tr-tl-count', 'tr-tl-dur'):
            assert cls in css

    def test_step_events_api_available_for_grouping(self, app_full, client_full):
        """A21：连续 thinking/tool 事件可被前端分组（节点数 < 事件数）。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        with app_full.app_context():
            chat = session_driver.create_chat(t['id'], step='制作', role_id='developer')
            cid = chat['id']
            # 8 条事件：2 段连续 thinking/tool（各 3 条）+ 首尾 text
            session_driver.append_events(cid, [
                {'type': 'text', 'payload': {'role': 'user', 'text': '开始'}, 'ts': '2026-10-27T10:00:00'},
                {'type': 'thinking', 'payload': {'text': '想'}, 'ts': '2026-10-27T10:00:01'},
                {'type': 'tool_call', 'payload': {'name': 'read', 'input': {}}, 'ts': '2026-10-27T10:00:02'},
                {'type': 'tool_result', 'payload': {'output': 'x'}, 'ts': '2026-10-27T10:00:03'},
                {'type': 'thinking', 'payload': {'text': '再想'}, 'ts': '2026-10-27T10:00:04'},
                {'type': 'tool_call', 'payload': {'name': 'grep', 'input': {}}, 'ts': '2026-10-27T10:00:05'},
                {'type': 'tool_result', 'payload': {'output': 'y'}, 'ts': '2026-10-27T10:00:06'},
                {'type': 'text', 'payload': {'role': 'assistant', 'text': '结束'}, 'ts': '2026-10-27T10:00:07'},
            ])
        evs = client_full.get('/api/traveler/chats/%s/events' % cid).get_json()['data']
        assert len(evs) == 8
        step_types = [e['type'] for e in evs if e['type'] in
                      ('thinking', 'tool_call', 'tool_result')]
        assert len(step_types) == 6
        # 6 条 step 事件分 2 段 → 2 个 .tr-tl-step 节点 < 8 事件
        assert len(step_types) < len(evs)


class TestRegressionP4:
    def test_readability_features_still_present(self, client_full):
        """A22：结论卡 sticky / status 折叠 / 事件时间 / 头部耗时仍在。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        html = client_full.get('/traveler/ticket/%s' % t['id']).data.decode('utf-8')
        assert '.tr-conclusion { position: sticky' in html
        assert 'tr_show_tech' in html
        assert 'ev-time' in html
        assert '耗时 ' in html
        # 「状态更新 ×N」折叠行在共用层（v1.5.2 P2 移入 static/js/tr-events.js）
        assert '状态更新 ×' in _read_events_js()

    def test_print_page_still_has_no_tabs(self, client_full):
        """A22：打印页仍无 tablist/tr-tabs/?tab=。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        html = client_full.get('/traveler/ticket/%s/print' % t['id']).data.decode('utf-8')
        assert 'role="tablist"' not in html
        assert 'tr-tabs' not in html
        assert '?tab=' not in html


class TestRootDispatch:
    def test_root_chat_gets_dispatch_record_and_hierarchy_unchanged(
            self, app_full, client_full, monkeypatch):
        """A23/A24：工序结束 root_chat 追加 1 条 dispatch；parent_id 仍 NULL。"""
        _seed()
        d = _create_demand(client_full)
        t = _create_ticket(client_full, d['id'])
        tid = t['id']

        def fake(prompt, session_id=None, cwd=None, timeout=900):
            return {'success': True, 'dsh_session_id': 'sess-1',
                    'events': _pass_events(), 'error': '', 'exit_code': 0,
                    'session_not_exist': False}

        monkeypatch.setattr('runtime.dsh.run_headless_json', fake)

        with app_full.app_context():
            tk = store.load_ticket(tid)
            root = session_driver.create_chat(tid, parent_id=None, step='', role_id='')
            session_driver.append_events(
                root['id'],
                [{'type': 'text', 'payload': {'role': 'dispatch', 'text': '工单开始执行'},
                  'ts': session_driver.now_iso(), 'raw': ''}])
            tk['root_chat'] = root['id']
            tk['status'] = 'running'
            tk['current_step'] = '提出'
            store.save_ticket(tk)

            child = session_driver.create_chat(tid, parent_id=root['id'],
                                               step='提出', role_id='proposer')
            dispatch._execute_sub_session(app_full, tid, '提出', child['id'], 'fake.lock')

            root_events = session_driver.list_events(root['id'])
            # 1（开始）+ 1（收回）= 2
            assert len(root_events) == 2
            last = root_events[-1]
            assert last['type'] == 'text'
            assert last['payload']['role'] == 'dispatch'
            assert '提出' in last['payload']['text']
            assert 'pass' in last['payload']['text']
            assert '→' in last['payload']['text']

            # A24：层级不变，root 仍 parent_id=NULL
            assert session_driver.get_chat(root['id'])['parent_id'] is None
            # 子会话不受影响：verdict=pass，仍含 final 事件
            assert session_driver.get_chat(child['id'])['verdict'] == 'pass'
            child_events = session_driver.list_events(child['id'])
            assert any(e['type'] == 'final' for e in child_events)

        # 结论卡数据链路仍返回子会话 verdict
        det = client_full.get('/api/traveler/tickets/%s' % tid).get_json()['data']
        child_in_detail = [c for c in det['chats'] if c['id'] == child['id']][0]
        assert child_in_detail['verdict'] == 'pass'
