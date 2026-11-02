"""traveler_job 存储先行队列（v1.5.0 P3 · R3.4/D21）。

enqueue 只写表（失败即未受理）；消费由 runtime/job_runner 的单线程消费者
负责：按 kind 分组（dispatch < deliver < reply）、组内 id 升序（保序），
不许并发消费同 kind。

重试节奏（D21）：2/4/8…上限 60s（delay = 2**attempts，cap 60）；
连续 3 次失败标 failed（deliver 的 failed 由 stage 判 person_delivery）。

时钟可注入：全部函数接受 now（ISO 字符串），测试用假时钟验证节奏。
"""
import json
from datetime import datetime, timedelta

from extensions import db
from domain.models import TravelerJob

KINDS = ('dispatch', 'deliver', 'reply')
KIND_ORDER = {k: i for i, k in enumerate(KINDS)}

RETRY_CAP_SECONDS = 60
MAX_ATTEMPTS = 3  # 连续 3 次失败 → failed

ACTIVE_STATES = ('pending', 'running')


def _now(now=None):
    return now or datetime.now().strftime('%Y-%m-%dT%H:%M:%S')


def retry_delay(attempts):
    """第 attempts 次失败后的重试间隔秒数：2/4/8…上限 60。"""
    return min(2 ** attempts, RETRY_CAP_SECONDS)


def _shift(now, seconds):
    t = datetime.strptime(now, '%Y-%m-%dT%H:%M:%S')
    return (t + timedelta(seconds=seconds)).strftime('%Y-%m-%dT%H:%M:%S')


def enqueue(kind, ticket_id, step='', payload=None, now=None):
    """入队（只写表）。幂等：同 (kind, ticket_id, step) 已有 pending/running
    作业 → 返回那一条（created=False，payload 不覆盖）。

    返回 {'id', 'created'}；须在 app context 内。
    """
    ts = _now(now)
    existing = (TravelerJob.query
                .filter(TravelerJob.kind == kind,
                        TravelerJob.ticket_id == ticket_id,
                        TravelerJob.step == step,
                        TravelerJob.state.in_(ACTIVE_STATES))
                .order_by(TravelerJob.id.desc())
                .first())
    if existing is not None:
        return {'id': existing.id, 'created': False}
    job = TravelerJob(
        kind=kind, ticket_id=ticket_id, step=step,
        payload=json.dumps(payload or {}, ensure_ascii=False),
        state='pending', attempts=0, next_at=ts,
        created_at=ts, updated_at=ts,
    )
    db.session.add(job)
    db.session.commit()
    return {'id': job.id, 'created': True}


def due(now=None, limit=None):
    """到期可消费的 pending 作业，按 kind 分组 + 组内 id 升序（保序口径）。"""
    ts = _now(now)
    q = (TravelerJob.query
         .filter(TravelerJob.state == 'pending',
                 TravelerJob.next_at.isnot(None),
                 TravelerJob.next_at <= ts)
         .all())
    jobs = sorted(q, key=lambda j: (KIND_ORDER.get(j.kind, 99), j.id))
    if limit is not None:
        jobs = jobs[:limit]
    return [j.to_dict() for j in jobs]


def claim(job_id, now=None):
    """领取一条到期作业（pending → running）。不到期/不存在返回 None。"""
    ts = _now(now)
    job = TravelerJob.query.get(job_id)
    if job is None or job.state != 'pending':
        return None
    if job.next_at and job.next_at > ts:
        return None
    job.state = 'running'
    job.updated_at = ts
    db.session.commit()
    return job.to_dict()


def complete(job_id, now=None):
    job = TravelerJob.query.get(job_id)
    if job is None:
        return None
    job.state = 'done'
    job.updated_at = _now(now)
    db.session.commit()
    return job.to_dict()


def fail(job_id, now=None):
    """失败计一次：attempts+1；达到 MAX_ATTEMPTS → failed，否则回 pending
    并按 2/4/8…排下次 next_at。返回作业 dict（state 可判断终态）。"""
    ts = _now(now)
    job = TravelerJob.query.get(job_id)
    if job is None:
        return None
    job.attempts = (job.attempts or 0) + 1
    if job.attempts >= MAX_ATTEMPTS:
        job.state = 'failed'
        job.next_at = None
    else:
        job.state = 'pending'
        job.next_at = _shift(ts, retry_delay(job.attempts))
    job.updated_at = ts
    db.session.commit()
    return job.to_dict()


def requeue_running(now=None):
    """启动收口：把上次进程被杀遗留的 running 作业放回 pending（保 attempts）。

    A9：强杀服务进程后再启动，pending/遗留作业继续被消费到终态。
    """
    ts = _now(now)
    n = 0
    for job in TravelerJob.query.filter_by(state='running').all():
        job.state = 'pending'
        job.next_at = ts
        job.updated_at = ts
        n += 1
    if n:
        db.session.commit()
    return n


def count_by(state=None):
    """按 state 计数（排查用）；state=None 返回全量 dict。"""
    q = TravelerJob.query
    if state:
        return q.filter_by(state=state).count()
    counts = {}
    for job in q.all():
        counts[job.state] = counts.get(job.state, 0) + 1
    return counts


def get(job_id):
    job = TravelerJob.query.get(job_id)
    return job.to_dict() if job is not None else None
