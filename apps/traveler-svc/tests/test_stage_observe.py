"""A18（§14.5）：第 4 轮复核两条观察项的清账用例（P4 · R4.3/D28）。

1. stage 与 store 解耦：stage.py 不 import store；import domain.stage
   不触发 domain.store 导入；
2. 口径统一：只有 kind=invariant 的未决 attention → awaiting_human=false
   且 stage=person_blocked，HTTP detail 与 MCP traveler_status 同口径。
"""
import os
import subprocess
import sys

import pytest

_SVC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestStageStoreDecoupled:
    def test_stage_module_does_not_import_store(self):
        # 断言口径（§14.3）：源码级 grep 语义，零命中
        src = open(os.path.join(_SVC_DIR, 'domain', 'stage.py'),
                   encoding='utf-8').read()
        assert 'from domain import store' not in src
        assert 'import domain.store' not in src

    def test_import_stage_does_not_pull_store(self):
        # 干净子进程验证：import domain.stage 不触发 domain.store 导入
        code = ("import sys; sys.path.insert(0, %r);"
                "import domain.stage;"
                "print('domain.store' in sys.modules)" % _SVC_DIR)
        out = subprocess.run([sys.executable, '-c', code], capture_output=True,
                             text=True, cwd=_SVC_DIR)
        assert out.returncode == 0, out.stderr
        assert out.stdout.strip() == 'False'

    def test_unresolved_attention_is_public_and_pure(self):
        from domain.stage import unresolved_attention
        t = {'attention': [
            {'id': 'at2', 'step': '专检', 'kind': '', 'asked_at': '2026-11-02T10:00:00'},
            {'id': 'at1', 'step': '提出', 'kind': '', 'asked_at': '2026-11-02T09:00:00'},
            {'id': 'at3', 'step': '收口', 'kind': 'invariant',
             'asked_at': '2026-11-02T08:00:00'},  # invariant 不算
            {'id': 'at4', 'step': '制作', 'kind': '', 'asked_at': '2026-11-02T07:00:00',
             'resolved_at': '2026-11-02T07:30:00'},  # 已解决不算
        ]}
        att = unresolved_attention(t)
        assert att['id'] == 'at1'  # 最早未决、排除 invariant/resolved
        assert unresolved_attention({'attention': []}) is None
        assert unresolved_attention(None) is None


class TestInvariantOnlyAwaiting:
    """A18 主体：只有 kind=invariant 的未决 attention。"""

    @pytest.fixture
    def invariant_ticket(self, client_seeded):
        from domain import store
        d = client_seeded.post('/api/traveler/demands',
                               json={'title': 'A18 口径', 'body': ''}).get_json()['data']
        resp = client_seeded.post('/api/traveler/tickets', json={
            'demand_id': d['id'], 'route': 'bugfix', 'workspace': 'D:/repo/x'})
        assert resp.get_json()['code'] == 200, resp.get_json()
        tid = resp.get_json()['data']['id']
        tk = store.load_ticket(tid)
        tk['current_step'] = '收口'
        tk['attention'] = [{
            'id': 'at-inv', 'step': '收口', 'kind': 'invariant',
            'question': 'independent_check 违例', 'options': [],
            'asked_by': 'mcp', 'asked_at': '2026-11-02T10:00:00',
        }]
        store.save_ticket(tk)
        yield tid

    def _detail(self, client, tid):
        res = client.get('/api/traveler/tickets/' + tid)
        assert res.status_code == 200
        return res.get_json()['data']

    def test_http_awaiting_false_stage_blocked(self, invariant_ticket, client_seeded):
        data = self._detail(client_seeded, invariant_ticket)
        assert data['awaiting_human'] is None      # 不算待人工
        assert data['stage'] == 'person_blocked'   # 落阻塞（D22）
        assert data['stage_label'] == '阻塞 · 失败'

    def test_mcp_status_same_verdict(self, invariant_ticket, seeded):
        from mcp_server import tools
        with seeded.app_context():
            s = tools.tool_status({'ticket_id': invariant_ticket})
        assert s['awaiting_human'] is False
        assert s['stage'] == 'person_blocked'
        assert s['attention_count'] == 1           # 计数仍含 invariant（供排查）
