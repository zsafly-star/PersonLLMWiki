"""随工单数据模型（v1.4.0 → traveler-svc v0.1.0 搬迁）。

真源划分（PRD §3.1）：
- role / route / demand / ticket 的**唯一真源是文件**（roles/routes/demands/tickets）
- chat / event 的**唯一真源是 DB**（traveler_chat / traveler_event）

- TravelerRun：v1.3.0 遗留运行流水，保留仅作历史，新代码不再写。
- AutomationTask：v1.3.0 遗留「挂定时」落库（A15 只读工序巡检）， traveler-svc
  只保留落库与校验语义；cron 执行器属 PLW 自动化，本服务不实现（见 README）。
- TravelerChat：会话元数据（主对话 parent_id=NULL，子对话指向主对话）。
- TravelerEvent：会话事件（全文，按 (chat_id, seq) 分页）。

表结构走 domain/migrate.py 的 MIGRATIONS（traveler 两表），遗留表由
db.create_all() 建，本 model 供 ORM 读写。
"""
from datetime import datetime

from extensions import db


class TravelerRun(db.Model):
    """一道工序的一次运行记录（v1.3.0 遗留，仅历史）。"""
    __tablename__ = 'traveler_run'

    id = db.Column(db.Integer, primary_key=True)
    card_id = db.Column(db.String(20), nullable=False)
    step = db.Column(db.String(50), nullable=False)
    trigger = db.Column(db.String(20), default='manual')  # manual | cron
    status = db.Column(db.String(20), default='running')  # running | ok | error | interrupted
    result = db.Column(db.Text, default='')
    started_at = db.Column(db.DateTime, default=datetime.utcnow)
    finished_at = db.Column(db.DateTime, nullable=True)

    def to_dict(self):
        return {
            'id': self.id,
            'card_id': self.card_id,
            'step': self.step,
            'trigger': self.trigger,
            'status': self.status,
            'result': (self.result or '')[:2000],
            'started_at': self.started_at.isoformat() if self.started_at else None,
            'finished_at': self.finished_at.isoformat() if self.finished_at else None,
        }


class AutomationTask(db.Model):
    """v1.3.0 遗留「挂定时」落库（A15）：traveler-svc 只保留校验 + 落库语义。"""
    __tablename__ = 'automation_task'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    prompt = db.Column(db.Text, nullable=False)
    cron_expression = db.Column(db.String(100), default='0 9 * * *')
    schedule_config = db.Column(db.Text, default='')
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'prompt': self.prompt,
            'cron_expression': self.cron_expression,
            'schedule_config': self.schedule_config,
            'is_active': self.is_active,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class TravelerJob(db.Model):
    """存储先行的作业队列（v1.5.0 P3 · R3.4/D21，运行态入 DB，C3）。

    kind ∈ dispatch | deliver | reply；state ∈ pending | running | done | failed。
    幂等键 (kind, ticket_id, step)：同键同时只允许一条 pending/running。
    """
    __tablename__ = 'traveler_job'

    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(20), nullable=False)
    ticket_id = db.Column(db.String(20), nullable=False)
    step = db.Column(db.String(50), nullable=False, default='')
    payload = db.Column(db.Text, nullable=False, default='{}')
    state = db.Column(db.String(20), nullable=False, default='pending')
    attempts = db.Column(db.Integer, nullable=False, default=0)
    next_at = db.Column(db.String(40), nullable=True)
    created_at = db.Column(db.String(40), nullable=False)
    updated_at = db.Column(db.String(40), nullable=False)

    def to_dict(self):
        import json as _json
        try:
            payload = _json.loads(self.payload or '{}')
        except (ValueError, TypeError):
            payload = {}
        return {
            'id': self.id,
            'kind': self.kind,
            'ticket_id': self.ticket_id,
            'step': self.step,
            'payload': payload,
            'state': self.state,
            'attempts': self.attempts,
            'next_at': self.next_at,
            'created_at': self.created_at,
            'updated_at': self.updated_at,
        }


class TravelerChat(db.Model):
    """会话元数据：主对话（parent_id=NULL）与子对话（parent_id=主对话 id）。"""
    __tablename__ = 'traveler_chat'

    id = db.Column(db.String(20), primary_key=True)
    ticket_id = db.Column(db.String(20), nullable=True)  # 手工会话可空（P2 D10）
    project = db.Column(db.String(100), nullable=True)  # 手工会话所属项目名（P2 D10）
    parent_id = db.Column(db.String(20), nullable=True)
    step = db.Column(db.String(50), nullable=False, default='')  # 主对话为空串
    role_id = db.Column(db.String(50), nullable=False, default='')
    dsh_session_id = db.Column(db.String(100), nullable=True)  # 由 DSH 首跑产出，自造即错（D8）
    status = db.Column(db.String(20), nullable=False, default='pending')  # pending/running/done/interrupted/lost
    verdict = db.Column(db.String(20), nullable=True)  # pass/fail/rework/need_human
    verdict_raw = db.Column(db.Text, nullable=True)
    code = db.Column(db.String(40), nullable=True)  # VERDICT_UNPARSABLE/GATE_OVERRIDDEN 等
    started_at = db.Column(db.String(40), nullable=True)
    finished_at = db.Column(db.String(40), nullable=True)
    tokens_in = db.Column(db.Integer, default=0)
    tokens_out = db.Column(db.Integer, default=0)

    def to_dict(self):
        return {
            'id': self.id,
            'ticket_id': self.ticket_id,
            'project': self.project,
            'parent_id': self.parent_id,
            'step': self.step,
            'role_id': self.role_id,
            'dsh_session_id': self.dsh_session_id,
            'status': self.status,
            'verdict': self.verdict,
            'verdict_raw': (self.verdict_raw or '')[:2000],
            'code': self.code,
            'started_at': self.started_at,
            'finished_at': self.finished_at,
            'tokens_in': self.tokens_in,
            'tokens_out': self.tokens_out,
        }


class TravelerEvent(db.Model):
    """会话事件（全文），主键 (chat_id, seq)。"""
    __tablename__ = 'traveler_event'

    chat_id = db.Column(db.String(20), primary_key=True)
    seq = db.Column(db.Integer, primary_key=True)
    type = db.Column(db.String(30), nullable=False)  # session/status/thinking/tool_call/tool_result/text/final/unknown
    payload = db.Column(db.Text, nullable=False, default='{}')
    ts = db.Column(db.String(40), nullable=False)

    def to_dict(self):
        import json as _json
        try:
            payload = _json.loads(self.payload or '{}')
        except (ValueError, TypeError):
            payload = {'_raw': self.payload}
        return {
            'chat_id': self.chat_id,
            'seq': self.seq,
            'type': self.type,
            'payload': payload,
            'ts': self.ts,
        }
