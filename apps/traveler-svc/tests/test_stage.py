"""stage() 单一推导测试（v1.5.0 P3 · R3.1/D17/A7）。

纯函数直测：构造 ticket dict 调 stage()，不依赖 Flask/DB/文件。
覆盖 8 个 stage 各至少一例 + 两条优先级冲突（closed 压 person_*；
person_answer 压 queued）+ D22（invariant attention 落 person_blocked）。
"""
from domain.stage import stage, stage_of, STAGE_LABELS


def _ticket(**extra):
    base = {
        'id': 'T001', 'status': 'confirmed', 'current_step': '提出',
        'created_at': '2026-01-01T00:00:00', 'signatures': [],
        'transitions': [], 'attention': [],
        'assignment': {}, 'last_report': None, 'delivery_failed': {},
    }
    base.update(extra)
    return base


def _attention(step='提出', kind='', resolved=False, asked_at='2026-01-02T00:00:00'):
    return {
        'id': 'at_1', 'step': step, 'question': 'q', 'options': [],
        'asked_by': 'cs001', 'asked_at': asked_at, 'kind': kind,
        'resolved_by': 'manual' if resolved else '',
        'resolved_at': '2026-01-03T00:00:00' if resolved else '',
    }


class TestEightStages:
    def test_closed_verified_and_cancelled(self):
        assert stage(_ticket(status='verified',
                             finished_at='2026-01-05T00:00:00'))[:2] == ('closed', '已收口')
        assert stage(_ticket(status='cancelled',
                             finished_at='2026-01-05T00:00:00'))[:2] == ('closed', '已取消')

    def test_person_delivery(self):
        t = _ticket(delivery_failed={'job_id': 9, 'at': '2026-01-04T00:00:00'})
        code, label, since = stage(t)
        assert (code, label) == ('person_delivery', '投递失败')
        assert since == '2026-01-04T00:00:00'

    def test_person_answer(self):
        t = _ticket(attention=[_attention()])
        code, label, since = stage(t)
        assert (code, label) == ('person_answer', '待人工判断')
        assert since == '2026-01-02T00:00:00'

    def test_person_review(self):
        t = _ticket(last_report={'report': 'ready', 'at': '2026-01-04T00:00:00'})
        code, label, since = stage(t)
        assert (code, label) == ('person_review', '待验收')
        assert since == '2026-01-04T00:00:00'

    def test_person_blocked_on_failed_report(self):
        t = _ticket(last_report={'report': 'failed', 'at': '2026-01-04T00:00:00'})
        assert stage(t)[:2] == ('person_blocked', '阻塞 · 失败')

    def test_person_blocked_cleared_by_manual_sign(self):
        # report failed 之后有更新的 by=manual 签 → 不再 person_blocked
        t = _ticket(
            last_report={'report': 'failed', 'at': '2026-01-04T00:00:00'},
            signatures=[{'step': '提出', 'by': 'manual', 'at': '2026-01-05T00:00:00'}],
            assignment={'id': 'a', 'chat_id': '', 'state': 'ended',
                        'started_at': '', 'ended_at': '2026-01-05T00:00:00',
                        'end_reason': 'done'})
        assert stage(t)[0] == 'idle'   # 落到 assignment ended → 等待触发

    def test_queed_no_assignment(self):
        assert stage(_ticket())[0] == 'queued'

    def test_queued_pending_assignment(self):
        t = _ticket(assignment={'id': 'a', 'chat_id': '', 'state': 'pending',
                                'started_at': '', 'ended_at': '', 'end_reason': ''})
        assert stage(t)[:2] == ('queued', '排队中')

    def test_idle_waiting_report(self):
        # waiting 优先于 working：assignment running + report waiting → idle
        t = _ticket(
            last_report={'report': 'waiting', 'at': '2026-01-04T00:00:00'},
            assignment={'id': 'a', 'chat_id': 'c1', 'state': 'running',
                        'started_at': '2026-01-03T00:00:00',
                        'ended_at': '', 'end_reason': ''})
        code, label, since = stage(t)
        assert (code, label) == ('idle', '等待触发')
        assert since == '2026-01-04T00:00:00'

    def test_idle_assignment_ended(self):
        t = _ticket(assignment={'id': 'a', 'chat_id': 'c1', 'state': 'ended',
                                'started_at': '2026-01-02T00:00:00',
                                'ended_at': '2026-01-04T00:00:00',
                                'end_reason': 'interrupted'})
        code, label, since = stage(t)
        assert (code, label) == ('idle', '等待触发')
        assert since == '2026-01-04T00:00:00'

    def test_working_assignment_running(self):
        t = _ticket(assignment={'id': 'a', 'chat_id': 'c1', 'state': 'running',
                                'started_at': '2026-01-04T00:00:00',
                                'ended_at': '', 'end_reason': ''})
        code, label, since = stage(t)
        assert (code, label) == ('working', '执行中')
        assert since == '2026-01-04T00:00:00'

    def test_working_fallback_running_chat(self):
        # assignment 脏值但仍有 running chat → working 兜底
        t = _ticket(assignment={'id': 'a', 'chat_id': 'c1', 'state': 'weird',
                                'started_at': '', 'ended_at': '', 'end_reason': ''})
        chats = [{'id': 'c1', 'status': 'running', 'started_at': '2026-01-04T00:00:00'}]
        assert stage(t, chats=chats)[0] == 'working'


class TestPriorityConflicts:
    def test_closed_beats_person_stages(self):
        # A7 冲突 1：终态 + 未决 attention/delivery_failed → 仍 closed
        t = _ticket(status='verified', finished_at='2026-01-05T00:00:00',
                    attention=[_attention()],
                    delivery_failed={'job_id': 1, 'at': '2026-01-05T00:00:00'})
        assert stage(t)[0] == 'closed'

    def test_person_answer_beats_queued(self):
        # A7 冲突 2：未决 attention + 无 assignment（queued 条件）→ person_answer
        t = _ticket(attention=[_attention()], assignment={})
        assert stage(t)[0] == 'person_answer'

    def test_invariant_attention_falls_to_person_blocked(self):
        # D22：未决 invariant attention 不算 person_answer，落 person_blocked
        t = _ticket(attention=[_attention(kind='invariant')])
        assert stage(t)[0] == 'person_blocked'

    def test_resolved_attention_does_not_block(self):
        t = _ticket(attention=[_attention(resolved=True)],
                    assignment={'id': 'a', 'chat_id': '', 'state': 'pending',
                                'started_at': '', 'ended_at': '', 'end_reason': ''})
        assert stage(t)[0] == 'queued'


class TestHelpers:
    def test_stage_of_returns_awaiting(self):
        # P4/D28：stage_of 不再回调 store，awaiting 为 bool（判定同 unresolved_attention）
        t = _ticket(attention=[_attention()])
        code, label, since, awaiting = stage_of(t)
        assert code == 'person_answer'
        assert awaiting is True
        t2 = _ticket()
        assert stage_of(t2)[3] is False

    def test_all_labels_present(self):
        assert set(STAGE_LABELS) == {'closed', 'person_delivery', 'person_answer',
                                     'person_review', 'person_blocked', 'queued',
                                     'idle', 'working'}

    def test_stage_is_readonly(self):
        t = _ticket(attention=[_attention()])
        snapshot = repr(t)
        stage(t)
        assert repr(t) == snapshot   # 纯函数：不改入参（§13.10）

    def test_empty_ticket_queued(self):
        assert stage(None)[0] == 'queued'
