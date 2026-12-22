"""产物两张表（v1.10.0 P4）。

注意：这两张表是 `resource/artifacts/*/meta.json` 的**投影**。
写代码时永远先落文件再更新这里；`plw reindex` 可以从文件全量重建，
所以任何"只在 DB 里有"的信息都是 bug。
"""
from common.timeutil import utcnow
from extensions import db


class Artifact(db.Model):
    __tablename__ = 'artifact'

    # 主键即目录名：YYYYMMDD-HHMMSS-<源哈希8>（D14：要进路径，不能自增）
    id = db.Column(db.String(40), primary_key=True)
    kind = db.Column(db.String(32), nullable=False, index=True)   # wechat / web / pdf / video / ...
    title = db.Column(db.String(300), default='')
    author = db.Column(db.String(200), default='')
    published_at = db.Column(db.String(40), default='')

    # 来源列（第三列）
    source_uri = db.Column(db.Text, default='')
    method = db.Column(db.String(40), default='')                 # http-get / upload / local-file
    adapter = db.Column(db.String(40), default='')                # wechat / ...
    adapter_ver = db.Column(db.String(20), default='')
    captured_at = db.Column(db.String(40), default='')
    # v1.12.0：来源存活状态（网页会失效；快照本身不动）
    source_status = db.Column(db.String(16), default='')      # alive / dead / unknown / ''
    source_checked_at = db.Column(db.String(40), default='')

    # 原始件列（第一列）
    original_path = db.Column(db.Text, default='')                # 相对 resource 根
    sha256 = db.Column(db.String(64), default='', index=True)
    size_bytes = db.Column(db.Integer, default=0)
    mime = db.Column(db.String(100), default='')

    meta_path = db.Column(db.Text, default='')
    dir_path = db.Column(db.Text, default='')

    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    def to_dict(self, with_derived=False):
        data = {
            'id': self.id,
            'kind': self.kind,
            'title': self.title,
            'author': self.author,
            'published_at': self.published_at,
            'provenance': {
                'source_uri': self.source_uri,
                'method': self.method,
                'adapter': self.adapter,
                'adapter_ver': self.adapter_ver,
                'captured_at': self.captured_at,
                'status': self.source_status,
                'last_check': self.source_checked_at,
            },
            'original': {
                'path': self.original_path,
                'sha256': self.sha256,
                'bytes': self.size_bytes,
                'mime': self.mime,
            },
            'dir_path': self.dir_path,
        }
        if with_derived:
            data['derived'] = [d.to_dict() for d in self.derived]
        return data


class ArtifactDerived(db.Model):
    __tablename__ = 'artifact_derived'
    __table_args__ = (
        db.UniqueConstraint('artifact_id', 'role', name='uq_artifact_derived_role'),
    )

    id = db.Column(db.Integer, primary_key=True)
    artifact_id = db.Column(
        db.String(40), db.ForeignKey('artifact.id', ondelete='CASCADE'),
        nullable=False, index=True)
    role = db.Column(db.String(24), nullable=False)   # text / markdown / thumb / transcript
    path = db.Column(db.Text, default='')             # 相对 resource 根
    status = db.Column(db.String(16), default='pending')  # pending / ready / failed
    error = db.Column(db.Text, default='')
    extractor_ver = db.Column(db.String(20), default='')
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    artifact = db.relationship(
        'Artifact',
        backref=db.backref('derived', lazy=True, cascade='all, delete-orphan'))

    def to_dict(self):
        return {
            'role': self.role,
            'path': self.path,
            'status': self.status,
            'error': self.error,
            'extractor_ver': self.extractor_ver,
        }
