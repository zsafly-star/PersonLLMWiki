"""随工单数据模型（v1.3.0 P3）。

运行流水入库（D8）：traveler_run 表只追加，不回写卡。
表结构走 common/migrate.py 的 MIGRATIONS（C6），本 model 供 ORM 读写。
"""
from datetime import datetime
from extensions import db


class TravelerRun(db.Model):
    """一道工序的一次运行记录。每次触发（人工/定时）产生一条。"""
    __tablename__ = 'traveler_run'

    id = db.Column(db.Integer, primary_key=True)
    card_id = db.Column(db.String(20), nullable=False)
    step = db.Column(db.String(50), nullable=False)
    trigger = db.Column(db.String(20), default='manual')  # manual | cron
    status = db.Column(db.String(20), default='running')  # running | ok | error | interrupted
    result = db.Column(db.Text, default='')  # JSON 结构化回执 {ok, code, detail, artifacts, exit_code}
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
