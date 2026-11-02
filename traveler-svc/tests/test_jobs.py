"""traveler_job 队列与消费者测试（v1.5.0 P3 · R3.4/D21/A9）。

覆盖：幂等键 (kind, ticket_id, step)、due 保序（kind 分组 + id 升序）、
重试节奏 2/4/8…60（注入假钟）、连续 3 次进 failed、requeue_running、
JobRunner.tick 的 complete/fail/delivery_failed 落盘与 reply 重试。
"""
from datetime import datetime, timedelta

import pytest

from domain import jobs, store
from runtime.job_runner import JobRunner

FMT = '%Y-%m-%dT%H:%M:%S'


class FakeClock:
    """可拨动的假钟（jobs/runner 全链路注入）。"""

    def __init__(self, now='2026-01-01T00:00:00'):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now = (datetime.strptime(self.now, FMT)
                    + timedelta(seconds=seconds)).strftime(FMT)


@pytest.fixture
def ctx(app_full):
    with app_full.app_context():
        yield app_full


def _mk_ticket(tid='T001', **extra):
    ticket = {
        'id': tid, 'status': 'confirmed', 'demand': '', 'route': '',
        'current_step': '', 'created_at': '2026-01-01T00:00:00',
        'signatures': [], 'transitions': [], 'attention': [],
    }
    ticket.update(extra)
    store.save_ticket(ticket)
    return store.load_ticket(tid)


# ─── enqueue 幂等（§13.4：同键同时只允许一条 pending） ────────


def test_enqueue_idempotent_same_key(ctx):
    a = jobs.enqueue('dispatch', 'T001', '', {'mode': 'start'})
    b = jobs.enqueue('dispatch', 'T001', '', {'mode': 'start'})
    assert a['created'] is True
    assert b['created'] is False
    assert a['id'] == b['id']
    assert jobs.count_by('pending') == 1


def test_enqueue_new_job_on_different_key(ctx):
    a = jobs.enqueue('dispatch', 'T001', '')
    b = jobs.enqueue('dispatch', 'T001', 'inspect')
    c = jobs.enqueue('deliver', 'T001', '')
    assert len({a['id'], b['id'], c['id']}) == 3


def test_enqueue_reuses_after_done(ctx):
    a = jobs.enqueue('dispatch', 'T001', '')
    jobs.complete(a['id'])
    b = jobs.enqueue('dispatch', 'T001', '')
    assert b['created'] is True and b['id'] != a['id']


# ─── due 保序（kind 分组 + 组内 id 升序） ────────────────────


def test_due_orders_kind_then_id(ctx):
    d1 = jobs.enqueue('dispatch', 'T001', '')
    d2 = jobs.enqueue('dispatch', 'T002', 'inspect')
    dl = jobs.enqueue('deliver', 'T001', '')
    rp = jobs.enqueue('reply', 'T001', '')
    order = [j['id'] for j in jobs.due()]
    assert order == [d1['id'], d2['id'], dl['id'], rp['id']]


def test_due_skips_future_jobs(ctx):
    clock = FakeClock()
    a = jobs.enqueue('dispatch', 'T001', '', now=clock())
    clock.advance(600)
    jobs.enqueue('deliver', 'T001', '', now=clock())
    # 第一条 next_at 在「当前时刻」之前，第二条在 600s 后
    clock = FakeClock()
    clock.advance(599)
    ids = [j['id'] for j in jobs.due(now=clock())]
    assert ids == [a['id']]


# ─── 重试节奏与终态（D21：2/4/8…60，连续 3 次 failed） ────────


def test_retry_backoff_2_4(ctx):
    clock = FakeClock()
    j = jobs.enqueue('deliver', 'T001', '', now=clock())
    jobs.claim(j['id'], now=clock())
    after1 = jobs.fail(j['id'], now=clock())   # attempts=1 → +2s
    assert after1['state'] == 'pending'
    assert after1['next_at'] == (datetime.strptime(clock.now, FMT)
                                 + timedelta(seconds=2)).strftime(FMT)
    jobs.claim(j['id'], now='2026-01-01T00:00:03')
    after2 = jobs.fail(j['id'], now='2026-01-01T00:00:05')  # attempts=2 → +4s
    assert after2['attempts'] == 2
    assert after2['next_at'] == '2026-01-01T00:00:09'


def test_retry_delay_cap_60(ctx):
    assert jobs.retry_delay(1) == 2
    assert jobs.retry_delay(2) == 4
    assert jobs.retry_delay(3) == 8
    assert jobs.retry_delay(6) == 60
    assert jobs.retry_delay(10) == 60


def test_fail_three_times_marks_failed(ctx):
    clock = FakeClock()
    j = jobs.enqueue('deliver', 'T001', '', now=clock())
    states = []
    for _ in range(3):
        jobs.claim(j['id'], now=clock())
        result = jobs.fail(j['id'], now=clock())
        states.append(result['state'])
        clock.advance(60)
    assert states == ['pending', 'pending', 'failed']
    assert jobs.claim(j['id'], now=clock()) is None  # 终态不可再领


def test_requeue_running_keeps_attempts(ctx):
    clock = FakeClock()
    j = jobs.enqueue('deliver', 'T001', '', now=clock())
    jobs.claim(j['id'], now=clock())
    jobs.fail(j['id'], now=clock())          # attempts=1
    jobs.claim(j['id'], now='2026-01-01T00:00:02')  # running（模拟进程被杀）
    assert jobs.requeue_running(now='2026-01-01T00:00:03') == 1
    after = jobs.get(j['id'])
    assert after['state'] == 'pending'
    assert after['attempts'] == 1            # 保 attempts，继续重试


# ─── JobRunner.tick（单线程消费者） ──────────────────────────


def test_runner_tick_completes_job(ctx, monkeypatch):
    seen = []

    def fake_handle(job):
        seen.append((job['kind'], job['ticket_id'], job['step'], job['payload']))

    clock = FakeClock()
    runner = JobRunner(ctx, clock=clock)
    monkeypatch.setattr(runner, '_handle', fake_handle)
    jid = jobs.enqueue('dispatch', 'T001', 'inspect',
                       {'mode': 'step', 'chat_id': 'c1'}, now=clock())['id']
    assert runner.tick() == 1
    assert jobs.get(jid)['state'] == 'done'
    assert seen == [('dispatch', 'T001', 'inspect',
                     {'mode': 'step', 'chat_id': 'c1'})]


def test_runner_deliver_fail_writes_delivery_failed(ctx, monkeypatch):
    from runtime import dispatch

    _mk_ticket('T001', root_chat='ch_root')

    def boom(*a, **kw):
        raise RuntimeError('主对话不可写')

    monkeypatch.setattr(dispatch, '_append_root_dispatch', boom)
    clock = FakeClock()
    runner = JobRunner(ctx, clock=clock)
    jid = jobs.enqueue('deliver', 'T001', 'inspect',
                       {'step': 'inspect', 'verdict': 'pass',
                        'action': 'step', 'target': 'release'}, now=clock())['id']
    for _ in range(3):
        runner.tick()
        clock.advance(60)
    assert jobs.get(jid)['state'] == 'failed'
    ticket = store.load_ticket('T001')
    assert ticket['delivery_failed']['job_id'] == jid
    assert '主对话不可写' in ticket['delivery_failed']['detail']

    # 恢复投递成功后：delivery_failed 被清除（投递失败可恢复）
    monkeypatch.setattr(dispatch, '_append_root_dispatch', lambda *a, **kw: None)
    jid2 = jobs.enqueue('deliver', 'T001', 'inspect',
                        {'step': 'inspect'}, now=clock())['id']
    runner.tick()
    assert jobs.get(jid2)['state'] == 'done'
    assert store.load_ticket('T001')['delivery_failed'] == {}


def test_runner_reply_retries_until_dsh_ready(ctx, monkeypatch):
    from runtime import dispatch

    calls = []

    def fake_resume(ticket_id, note=None):
        calls.append(note)
        if len(calls) < 2:
            return {'ok': False, 'code': 'DSH_NOT_AVAILABLE', 'detail': 'DSH 未启动'}
        return {'ok': True, 'ticket': {}}

    monkeypatch.setattr(dispatch, 'resume_ticket', fake_resume)
    clock = FakeClock()
    runner = JobRunner(ctx, clock=clock)
    jid = jobs.enqueue('reply', 'T001', 'inspect',
                       {'note': '补充：加个测试'}, now=clock())['id']
    assert runner.tick() == 0                    # 第一次失败 → 回 pending
    assert jobs.get(jid)['state'] == 'pending'
    clock.advance(2)
    assert runner.tick() == 1                    # DSH 就绪 → 完成
    assert jobs.get(jid)['state'] == 'done'
    assert calls == ['补充：加个测试', '补充：加个测试']
