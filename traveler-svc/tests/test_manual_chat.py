"""手工会话（P2 线程统一）测试。

覆盖判据：
- A18 建手工会话：POST /api/traveler/chats {project, prompt} → 200/code:200，
  行 ticket_id IS NULL、project 正确，cwd 取自 projects.yaml 的 path
- A19 列表：GET /api/traveler/chats 同时含手工/工单行，每行都有 project 字段
- A20 详情：/traveler/chat/<id> 200，含消息流容器，不含执行轨/闸口
- A21 续话：POST /api/traveler/chat/<id>/message 复用 dsh_session_id、不新增行
- A23 不依赖 job：dsh 不可用时续话当场报错，traveler_job 无 pending
- A26 悬空兜底：project 指向不存在项目 → 详情页不 500
- A27 轮次不串号：两条手工会话 round 都等于 1
- A28 终态保证：reap_chats 把手工会话 running 收口为 interrupted
"""
import pytest

from domain import projects as projects_domain
from domain.models import TravelerJob
from runtime import dispatch
from runtime import session_driver


@pytest.fixture
def seeded_project(app_full, tmp_path):
    """在 app_full 数据根写入 projects.yaml：demo → 真实目录。"""
    d = tmp_path / 'repo-demo'
    d.mkdir()
    ok, item, code = projects_domain.save_project('demo', str(d))
    assert ok, (item, code)
    return {'name': 'demo', 'path': str(d)}


def _mock_dsh_ok(monkeypatch):
    """把 DSH 可执行性检查打通过（is_installed + version_ok + get_version）。"""
    monkeypatch.setattr('runtime.dsh.is_installed', lambda: True)
    monkeypatch.setattr('runtime.dsh.version_ok', lambda v: True)
    monkeypatch.setattr('runtime.dsh.get_version', lambda: '0.1.0-rc.9')


class TestCreateManualChat:
    def test_create_manual_chat(self, app_full, client_full, seeded_project, monkeypatch):
        """A18：建手工会话 → 200/code:200，行 ticket_id NULL、project 正确，cwd 取 path。"""
        captured = {}
        monkeypatch.setattr(dispatch, '_spawn_manual',
                            lambda chat_id, prompt, cwd, session_id:
                                captured.update(chat_id=chat_id, prompt=prompt,
                                                cwd=cwd, session_id=session_id))
        _mock_dsh_ok(monkeypatch)

        r = client_full.post('/api/traveler/chats',
                             json={'project': 'demo', 'prompt': '你好'})
        assert r.status_code == 200
        body = r.get_json()
        assert body['code'] == 200
        chat_id = body['data']['chat_id']
        assert chat_id

        assert captured['prompt'] == '你好'
        assert captured['cwd'] == seeded_project['path']  # cwd 取自 projects.yaml path（A18）
        assert captured['session_id'] is None  # 首跑无 session_id（D8）

        with app_full.app_context():
            chat = session_driver.get_chat(chat_id)
            assert chat['ticket_id'] is None
            assert chat['project'] == 'demo'
            assert chat['status'] == 'running'

    def test_create_requires_prompt(self, client_full, seeded_project, monkeypatch):
        _mock_dsh_ok(monkeypatch)
        r = client_full.post('/api/traveler/chats', json={'project': 'demo'})
        assert r.get_json()['code'] == 400
        assert 'PROMPT_REQUIRED' in r.get_json()['message']


class TestListManualChat:
    def test_list_has_project_field_for_all_rows(self, app_full, client_full, seeded_project):
        """A19：列表同时含手工/工单行，每行都有 project 字段（无项目为 null）。"""
        with app_full.app_context():
            session_driver.create_chat(ticket_id='T001', step='制作', role_id='developer')
            session_driver.create_chat(ticket_id=None, project='demo', status='running')

        r = client_full.get('/api/traveler/chats')
        assert r.status_code == 200
        data = r.get_json()['data']
        rows = data['rows']
        assert data['total'] == len(rows) == 2
        for row in rows:
            assert 'project' in row  # 不许缺字段（A19）

        manual = next(row for row in rows if row['ticket_id'] is None)
        ticket = next(row for row in rows if row['ticket_id'] == 'T001')
        assert manual['project'] == 'demo'
        assert ticket['project'] is None  # 无需求反查 → null


class TestManualDetail:
    def test_detail_has_stream_no_track_gate(self, app_full, client_full):
        """A20：详情 200，含消息流容器；不含 tr-track/gate-action。"""
        with app_full.app_context():
            chat = session_driver.create_chat(ticket_id=None, project='demo', status='done')
            session_driver.append_events(chat['id'], [
                {'type': 'text', 'payload': {'role': 'user', 'text': '你好'}, 'ts': 't1'},
            ])
            cid = chat['id']

        r = client_full.get('/traveler/chat/' + cid)
        assert r.status_code == 200
        html = r.get_data(as_text=True)
        assert 'tr-center' in html       # 消息流容器
        assert 'cm-page' in html         # 手工会话详情页
        assert 'tr-track' not in html    # 无执行轨（A20）
        assert 'gate-action' not in html  # 无闸口（A20）

        # 消息节点确实在事件数据里（client 渲染的数据源）
        r2 = client_full.get('/api/traveler/chats/' + cid + '/events')
        assert r2.status_code == 200
        assert any(e['type'] == 'text' for e in r2.get_json()['data'])


class TestResumeManual:
    def test_resume_reuses_session_id_no_new_row(self, app_full, client_full,
                                                 seeded_project, monkeypatch):
        """A21：续话复用同一 dsh_session_id，traveler_chat 不新增行。"""
        with app_full.app_context():
            chat = session_driver.create_chat(ticket_id=None, project='demo', status='done')
            session_driver.update_chat(chat['id'], dsh_session_id='sess-1')
            cid = chat['id']

        captured = {}
        monkeypatch.setattr(dispatch, '_spawn_manual',
                            lambda chat_id, prompt, cwd, session_id:
                                captured.update(chat_id=chat_id, session_id=session_id))
        _mock_dsh_ok(monkeypatch)

        with app_full.app_context():
            before = len(session_driver.list_chats())

        r = client_full.post('/api/traveler/chat/' + cid + '/message',
                             json={'text': '继续'})
        assert r.status_code == 200
        assert r.get_json()['code'] == 200
        assert captured['session_id'] == 'sess-1'  # 复用 dsh_session_id（A21）

        with app_full.app_context():
            assert len(session_driver.list_chats()) == before  # 不新增行（A21）

    def test_resume_dsh_unavailable_returns_error(self, app_full, client_full,
                                                  seeded_project, monkeypatch):
        """A23：dsh 不可用时续话当场报错；traveler_job 无 pending 行。"""
        with app_full.app_context():
            chat = session_driver.create_chat(ticket_id=None, project='demo', status='done')
            session_driver.update_chat(chat['id'], dsh_session_id='sess-1')
            cid = chat['id']

        monkeypatch.setattr('runtime.dsh.is_installed', lambda: False)

        r = client_full.post('/api/traveler/chat/' + cid + '/message',
                             json={'text': '继续'})
        assert r.get_json()['code'] == 400
        assert 'DSH_NOT_FOUND' in r.get_json()['message']

        with app_full.app_context():
            assert TravelerJob.query.filter_by(state='pending').count() == 0


class TestManualEdgeCases:
    def test_manual_chat_excluded_from_ticket_swimlane(self, app_full, client_full,
                                                       seeded_project):
        """A22：手工会话不参与 stage/泳道——加手工会话前后工单会话列表完全相等。"""
        with app_full.app_context():
            session_driver.create_chat(ticket_id='T001', step='制作', role_id='developer')
            before = session_driver.list_ticket_chats('T001')
            session_driver.create_chat(ticket_id=None, project='demo', status='running')
            after = session_driver.list_ticket_chats('T001')
            assert after == before  # 手工会话 ticket_id NULL，不进工单泳道

    def test_dangling_project_no_500(self, app_full, client_full):
        """A26：project 指向不存在项目 → 详情页不 500；列表仍返回该行。"""
        with app_full.app_context():
            chat = session_driver.create_chat(ticket_id=None, project='ghost', status='done')
            cid = chat['id']

        r = client_full.get('/traveler/chat/' + cid)
        assert r.status_code == 200  # 悬空兜底（A26）

        r2 = client_full.get('/api/traveler/chats')
        rows = r2.get_json()['data']['rows']
        manual = next(row for row in rows if row['id'] == cid)
        assert manual['project'] == 'ghost'  # 原样返回，「未归属」分组由壳前端处理

    def test_manual_round_always_one(self, app_full, client_full):
        """A27：两条手工会话 round 都等于 1（不串号）。"""
        with app_full.app_context():
            session_driver.create_chat(ticket_id=None, project='demo', status='done')
            session_driver.create_chat(ticket_id=None, project='demo', status='done')

        r = client_full.get('/api/traveler/chats')
        rows = r.get_json()['data']['rows']
        manual = [row for row in rows if row['ticket_id'] is None]
        assert len(manual) == 2
        assert all(row['round'] == 1 for row in manual)

    def test_chats_overview_manual_row_no_none(self, app_full, client_full):
        """A29：会话总览页手工会话不渲染 None/主对话，工单行仍是 T001 可点链接。"""
        with app_full.app_context():
            session_driver.create_chat(ticket_id=None, project='demo', status='done')
            session_driver.create_chat(ticket_id='T001', step='制作', role_id='developer')

        r = client_full.get('/traveler?tab=chats')
        assert r.status_code == 200
        html = r.get_data(as_text=True)
        assert '>None<' not in html          # 手工会话工单列不再是 None 链接（A29）
        assert '手工' in html                # 手工会话工序列标「手工」（A29）
        assert '/traveler?tab=run&ticket=T001' in html  # 工单行仍是可点链接（A29）

    def test_reap_manual_running(self, app_full):
        """A28：reap_chats 把手工会话 running 收口为 interrupted。"""
        with app_full.app_context():
            chat = session_driver.create_chat(ticket_id=None, project='demo', status='running')
            cid = chat['id']
            n = dispatch.reap_chats()
            assert n == 1
            c = session_driver.get_chat(cid)
            assert c['status'] == 'interrupted'
            assert c['code'] == 'INTERRUPTED'
