"""把 `resource/artifacts/*/meta.json` 投影进 DB（v1.10.0 P4）。

三个入口共用同一段逻辑，避免"入库"和"重建"两条路写出不同结果：
  - ingest 写完文件 → `sync_one(id)`（增量，单条）
  - `POST /api/artifact/reindex` → `reindex()`（全量 + prune）
  - `python cli.py reindex` → 同上
"""
from extensions import db

from . import store
from .models import Artifact, ArtifactDerived


def _as_str(value, limit=None):
    text = '' if value is None else str(value)
    return text[:limit] if limit else text


def _apply(row, artifact_id, directory, meta):
    source = meta.get('source') or {}
    original = meta.get('original') or {}

    row.id = artifact_id
    row.kind = _as_str(meta.get('kind') or 'unknown', 32)
    row.title = _as_str(meta.get('title'), 300)
    row.author = _as_str(meta.get('author'), 200)
    row.published_at = _as_str(meta.get('published_at'), 40)

    row.source_uri = _as_str(source.get('uri'))
    row.method = _as_str(source.get('method'), 40)
    row.adapter = _as_str(source.get('adapter'), 40)
    row.adapter_ver = _as_str(source.get('adapter_ver'), 20)
    row.captured_at = _as_str(meta.get('captured_at'), 40)
    # v1.12.0：来源存活状态（由 recheck 写回 meta，再随 reindex 回流）
    row.source_status = _as_str(source.get('status'), 16)
    row.source_checked_at = _as_str(source.get('last_check'), 40)

    row.original_path = _as_str(original.get('path'))
    row.sha256 = _as_str(original.get('sha256'), 64)
    row.size_bytes = int(original.get('bytes') or 0)
    row.mime = _as_str(original.get('mime'), 100)

    row.meta_path = store.to_resource_rel(store.meta_path(directory))
    row.dir_path = store.to_resource_rel(directory)


def _replace_derived(row, meta):
    for old in list(row.derived):
        db.session.delete(old)
    db.session.flush()
    for item in meta.get('derived') or []:
        role = _as_str(item.get('role'), 24)
        if not role:
            continue
        db.session.add(ArtifactDerived(
            artifact_id=row.id,
            role=role,
            path=_as_str(item.get('path')),
            status=_as_str(item.get('status') or 'pending', 16),
            error=_as_str(item.get('error')),
            extractor_ver=_as_str(item.get('extractor_ver'), 20),
        ))


def sync_one(artifact_id):
    """单个产物：读目录里的 meta.json → upsert。返回 'created' / 'updated' / 'missing'。"""
    directory = store.artifact_dir(artifact_id)
    meta = store.read_meta(directory)
    if meta is None:
        return 'missing'

    row = db.session.get(Artifact, artifact_id)
    status = 'created'
    if row is None:
        row = Artifact(id=artifact_id)
        db.session.add(row)
        status = 'created'
    else:
        status = 'updated'

    _apply(row, artifact_id, directory, meta)
    db.session.flush()
    _replace_derived(row, meta)
    db.session.commit()
    return status


def reindex(prune=True):
    """全量重建：目录 → DB。`prune=True` 时删掉已经没有目录的行。

    幂等：同一份磁盘状态连跑两次，第二次 created=0 / updated=N / pruned=0。
    """
    seen = set()
    created = updated = 0

    for artifact_id, directory, meta in store.iter_artifacts():
        seen.add(artifact_id)
        row = db.session.get(Artifact, artifact_id)
        if row is None:
            row = Artifact(id=artifact_id)
            db.session.add(row)
            created += 1
        else:
            updated += 1
        _apply(row, artifact_id, directory, meta)
        db.session.flush()
        _replace_derived(row, meta)

    pruned = 0
    if prune:
        for row in Artifact.query.all():
            if row.id not in seen:
                db.session.delete(row)
                pruned += 1

    db.session.commit()
    return {
        'created': created,
        'updated': updated,
        'pruned': pruned,
        'total': Artifact.query.count(),
    }
