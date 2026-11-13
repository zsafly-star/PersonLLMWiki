"""A16（§14.5）：续话扇出（P4 · R4.1 / D25 / D26）。

- D25 反面：不许新建 chat 行；chat.status 与 dsh_session_id 不动
- D26：同 (ticket, step) 只一条 pending reply；第二条消息只追加事件
- 消费：水位后的 user 消息拼一次 prompt 续跑，结果事件回同一 chat
- 边界：无 running chat → 409 NO_RUNNING_CHAT 零写入；text 空 → 400；
  工单不存在 → 404；DSH 失败 → 作业重试（attempts 增长）
"""
import pytest

from domain import jobs, store
from runtime import session_driver
from runtime.job_runner import JobRunner, _message_prompt


def _all_jobs():
    from domain.models import TravelerJob
    return [j.to_dict() for j in TravelerJob.query.all()]


def _mk_ticket_with_running_chat(seeded, step='制作'):
    """建票 + 手工挂一条 running chat（带 dsh_session_id），返回 (tid, cs)。"""
    client = seeded.test_client()
    d = client.post('/api/traveler/demands',
                    json={'title': 'A16 续话', 'body': ''}).get_json()['data']
    resp = client.post('/api/traveler/tickets', json={
        'demand_id': d['id'], 'route': 'bugfix', 'workspace': 'D:/repo/x'})
    tid = resp.get_json()['data']['id']
    with seeded.app_context():
        chat = session_driver.create_chat(tid, step=step, role_id='developer',
                                          status='running')
        session_driver.update_chat(chat['id'], dsh_session_id='dsh-a16-001')
        cs = chat['id']
    return tid, cs


def _post_msg(client, tid, text, **extra):
    return client.post('/api/traveler/tickets/%s/message' % tid,
                       json=dict({'text': text}, **extra))


def _reply_jobs(seeded):
    with seeded.app_context():
        return [j for j in _all_jobs() if j['kind'] == 'reply']


class TestAppendMessage:
    def test_two_messages_one_job_same_chat(self, seeded_paused):
        """A16 主体：两条消息 → 无新 chat、dsh_session_id 不变、一条 pending
        reply（D26 攒批）、两条 user 事件都在该 chat。"""
        client = seeded_paused.test_client()
        tid, cs = _mk_ticket_with_running_chat(seeded_paused)
        r1 = _post_msg(client, tid, '先跑单测')
        assert r1.status_code == 200, r1.get_json()
        body1 = r1.get_json()['data']
        assert body1['queued'] is True and body1['chat_id'] == cs
        r2 = _post_msg(client, tid, '再补一条', client_msg_id='cmi-1')
        assert r2.get_json()['data']['job_id'] == body1['job_id']  # D26：同一条作业

        with seeded_paused.app_context():
            chats = session_driver.list_ticket_chats(tid)
            assert len(chats) == 1                       # D25：无新 chat 行
            assert chats[0]['id'] == cs
            assert chats[0]['status'] == 'running'
            assert chats[0]['dsh_session_id'] == 'dsh-a16-001'  # D25：不动
            evs = session_driver.list_events(cs, limit=50)
            users = [e for e in evs if e['type'] == 'text'
                     and e['payload'].get('role') == 'user']
            assert [u['payload']['text'] for u in users] == ['先跑单测', '再补一条']
            assert users[1]['payload'].get('client_msg_id') == 'cmi-1'
            first_seq = users[0]['seq']
        rjs = _reply_jobs(seeded_paused)
        assert len(rjs) == 1                             # D26：只一条
        assert rjs[0]['state'] == 'pending'
        assert rjs[0]['step'] == '制作'
        assert rjs[0]['payload']['mode'] == 'message'
        assert rjs[0]['payload']['chat_id'] == cs
        assert rjs[0]['payload']['flushed_seq'] == first_seq - 1

    def test_no_running_chat_409_zero_write(self, seeded):
        client = seeded.test_client()
        d = client.post('/api/traveler/demands',
                        json={'title': 'A16 无会话', 'body': ''}).get_json()['data']
        tid = client.post('/api/traveler/tickets', json={
            'demand_id': d['id'], 'route': 'bugfix',
            'workspace': 'D:/repo/x'}).get_json()['data']['id']
        with seeded.app_context():
            cs = session_driver.create_chat(tid, step='制作',
                                            status='interrupted')['id']
        r = _post_msg(client, tid, 'hello')
        assert r.get_json()['code'] == 409               # 本服务约定：HTTP 200 + body.code
        assert 'NO_RUNNING_CHAT' in r.get_json()['message']
        assert _reply_jobs(seeded) == []                 # 零写入：无作业
        with seeded.app_context():
            assert session_driver.list_events(cs) == []  # 零写入：无事件

    def test_empty_text_400_zero_write(self, seeded):
        client = seeded.test_client()
        tid, cs = _mk_ticket_with_running_chat(seeded)
        r = _post_msg(client, tid, '   ')
        assert r.get_json()['code'] == 400
        assert 'TEXT_REQUIRED' in r.get_json()['message']
        assert _reply_jobs(seeded) == []

    def test_ticket_not_found_404(self, seeded):
        r = _post_msg(seeded.test_client(), 'T999', 'x')
        assert r.get_json()['code'] == 404


class TestConsumeMessage:
    def _stopped_runner(self, seeded):
        """停掉 conftest 的后台消费者，改为同步 tick（消除竞态）。"""
        seeded.extensions['job_runner'].stop(timeout=5)
        return JobRunner(seeded, interval=0.05)

    def test_flush_batch_and_events_back_to_same_chat(self, seeded, monkeypatch):
        """消费：水位后消息拼一次 prompt（两条一轮 flush），结果回同一 chat。"""
        from runtime import dsh
        runner = self._stopped_runner(seeded)  # 先停后台消费者再入队（消竞态）
        tid, cs = _mk_ticket_with_running_chat(seeded)
        client = seeded.test_client()
        _post_msg(client, tid, '先跑单测')
        _post_msg(client, tid, '再补一条')

        calls = []

        def fake_run(prompt, session_id=None, cwd=None, timeout=900):
            calls.append({'prompt': prompt, 'session_id': session_id, 'cwd': cwd})
            return {'success': True, 'dsh_session_id': session_id,
                    'events': [{'type': 'text',
                                'payload': {'role': 'assistant', 'text': '收到'},
                                'ts': '2026-11-02T12:00:00'}],
                    'error': ''}

        monkeypatch.setattr(dsh, 'run_headless_json', fake_run)
        runner = self._stopped_runner(seeded)
        with seeded.app_context():
            done = runner.tick()
        assert done == 1
        assert len(calls) == 1                           # 两条消息一轮 flush（D26）
        assert calls[0]['session_id'] == 'dsh-a16-001'   # D25：同一 dsh 会话续跑
        assert calls[0]['cwd'] == 'D:/repo/x'
        assert '1. 先跑单测' in calls[0]['prompt']
        assert '2. 再补一条' in calls[0]['prompt']

        with seeded.app_context():
            chat = session_driver.get_chat(cs)
            assert chat['status'] == 'running'           # 消费不改 chat 状态
            evs = session_driver.list_events(cs, limit=50)
            texts = [e['payload'].get('text') for e in evs
                     if e['type'] == 'text' and e['payload'].get('role') == 'assistant']
            assert texts == ['收到']                      # 结果回同一 chat
        rjs = _reply_jobs(seeded)
        assert rjs[-1]['state'] == 'done'

    def test_dsh_failure_retries(self, seeded, monkeypatch):
        """DSH 不可用 → 抛错走既有退避重试（attempts 增长，不吞）。"""
        from runtime import dsh

        def fake_run(prompt, session_id=None, cwd=None, timeout=900):
            return {'success': False, 'error': 'DSH 未启动', 'events': [],
                    'dsh_session_id': session_id, 'session_not_exist': False}

        monkeypatch.setattr(dsh, 'run_headless_json', fake_run)
        runner = self._stopped_runner(seeded)  # 先停后台消费者再入队（消竞态）
        tid, cs = _mk_ticket_with_running_chat(seeded)
        _post_msg(seeded.test_client(), tid, 'hello')
        with seeded.app_context():
            runner.tick()
            rjs = [j for j in _all_jobs() if j['kind'] == 'reply']
        assert rjs[0]['state'] == 'pending'
        assert rjs[0]['attempts'] == 1                   # 重试中（pending + attempts>0）

    def test_session_lost_marks_chat(self, seeded, monkeypatch):
        """DSH 会话真丢 → chat 标 lost，作业完成（不无限重试）。"""
        from runtime import dsh

        def fake_run(prompt, session_id=None, cwd=None, timeout=900):
            return {'success': False, 'error': 'session not exist', 'events': [],
                    'dsh_session_id': session_id, 'session_not_exist': True}

        monkeypatch.setattr(dsh, 'run_headless_json', fake_run)
        runner = self._stopped_runner(seeded)  # 先停后台消费者再入队（消竞态）
        tid, cs = _mk_ticket_with_running_chat(seeded)
        _post_msg(seeded.test_client(), tid, 'hello')
        with seeded.app_context():
            assert runner.tick() == 1
            chat = session_driver.get_chat(cs)
        assert chat['status'] == 'lost'
        assert chat['code'] == 'SESSION_NOT_EXIST'
        rjs = _reply_jobs(seeded)
        assert rjs[-1]['state'] == 'done'

    def test_message_prompt_shape(self):
        p = _message_prompt([
            {'seq': 1, 'type': 'text', 'payload': {'role': 'user', 'text': 'a'}},
            {'seq': 2, 'type': 'text', 'payload': {'role': 'user', 'text': 'b'}},
        ])
        assert p.startswith('【追加指令】用户在会话中途发来 2 条消息')
        assert '1. a' in p and '2. b' in p
