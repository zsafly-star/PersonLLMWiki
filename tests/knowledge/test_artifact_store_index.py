"""产物模型 + reindex（v1.10.0 P4）：A21 / A22 / A23 / A24 / A28 的机器判定。"""
import hashlib
import os

from domains.knowledge.artifact import index as artifact_index
from domains.knowledge.artifact import store
from domains.knowledge.artifact.models import Artifact

FIXED_ID = '20260101-000000-aaaaaaaa'


def _write_fake_artifact(title='样例', artifact_id=FIXED_ID, derived=True):
    directory = store.ensure_artifact_dir(artifact_id)
    original = b'<html><body>snapshot</body></html>'
    store.write_bytes(directory, 'original.html', original)
    text_rel = ''
    if derived:
        text_rel = store.to_resource_rel(store.write_text(directory, 'text.md', '# hi\n'))
    meta = {
        'id': artifact_id,
        'kind': 'wechat',
        'title': title,
        'author': '某号',
        'published_at': '2026-01-01',
        'captured_at': '2026-01-01T00:00:00',
        'source': {'uri': 'https://mp.weixin.qq.com/s/x', 'method': 'http-get',
                   'adapter': 'wechat', 'adapter_ver': '1'},
        'original': {
            'path': store.to_resource_rel(os.path.join(directory, 'original.html')),
            'sha256': hashlib.sha256(original).hexdigest(),
            'bytes': len(original),
            'mime': 'text/html',
        },
        'derived': ([{'role': 'text', 'path': text_rel, 'status': 'ready',
                      'extractor_ver': '1', 'error': ''}] if derived else []),
    }
    store.write_meta(directory, meta)
    return meta


def test_new_id_is_readable_and_source_dependent():
    a = store.new_id('https://example.com/a')
    b = store.new_id('https://example.com/b')
    assert len(a) == len('20260101-000000-') + 8
    assert a[:8].isdigit() and a[8] == '-'
    assert a[-8:] != b[-8:]          # 不同源 → 不同后缀
    assert store.new_id('x', when=store.datetime(2026, 1, 2)) .startswith('20260102-')


def test_safe_filename_strips_illegal_chars():
    assert store.safe_filename('a/b\\c:d*e?f"g<h>i|j') == 'a_b_c_d_e_f_g_h_i_j'
    assert store.safe_filename('   ') == 'untitled'
    assert len(store.safe_filename('长' * 200)) <= 80


def test_resource_rel_roundtrip_and_traversal(resource_root):
    inside = os.path.join(str(resource_root), 'artifacts', 'x', 'text.md')
    rel = store.to_resource_rel(inside)
    assert rel == 'artifacts/x/text.md'
    assert store.from_resource_rel(rel) == os.path.normpath(inside)
    try:
        store.from_resource_rel('../../etc/passwd')
    except ValueError:
        pass
    else:
        raise AssertionError('越界路径必须被拒绝')


def test_reindex_builds_then_is_idempotent(app):
    _write_fake_artifact()

    first = artifact_index.reindex()
    assert (first['created'], first['updated'], first['pruned']) == (1, 0, 0)

    second = artifact_index.reindex()
    assert (second['created'], second['updated'], second['pruned']) == (0, 1, 0)
    assert second['total'] == 1

    row = Artifact.query.one()
    assert row.title == '样例'
    assert row.sha256 and len(row.sha256) == 64
    assert [d.role for d in row.derived] == ['text']   # 不能重复插行


def test_reindex_rebuilds_from_files_after_db_wipe(app):
    _write_fake_artifact()
    artifact_index.reindex()

    from extensions import db
    Artifact.query.delete()
    db.session.commit()
    assert Artifact.query.count() == 0

    rebuilt = artifact_index.reindex()
    assert rebuilt['created'] == 1
    row = Artifact.query.one()
    assert row.id == FIXED_ID
    assert row.derived[0].status == 'ready'


def test_reindex_prunes_only_removed_dirs(app):
    _write_fake_artifact()
    other = '20260102-000000-bbbbbbbb'
    _write_fake_artifact(title='另一个', artifact_id=other)
    artifact_index.reindex()

    import shutil
    shutil.rmtree(store.artifact_dir(other))

    result = artifact_index.reindex()
    assert result['pruned'] == 1
    assert result['total'] == 1
    assert Artifact.query.one().id == FIXED_ID


def test_reindex_does_not_touch_articles(app, resource_root):
    article = resource_root / 'article' / 'note.md'
    article.write_text('# 原文\n\n不许动我\n', encoding='utf-8')
    before = hashlib.sha256(article.read_bytes()).hexdigest()

    _write_fake_artifact()
    artifact_index.reindex()
    artifact_index.reindex()

    after = hashlib.sha256(article.read_bytes()).hexdigest()
    assert before == after


def test_meta_file_is_the_source_of_truth(app):
    _write_fake_artifact(title='旧标题')
    artifact_index.reindex()
    assert Artifact.query.one().title == '旧标题'

    directory = store.artifact_dir(FIXED_ID)
    meta = store.read_meta(directory)
    meta['title'] = '改过的标题'
    store.write_meta(directory, meta)

    artifact_index.reindex()
    assert Artifact.query.one().title == '改过的标题'


def test_broken_meta_is_skipped_not_fatal(app):
    _write_fake_artifact()
    broken = store.ensure_artifact_dir('20260103-000000-cccccccc')
    with open(store.meta_path(broken), 'w', encoding='utf-8') as f:
        f.write('{ not json')

    result = artifact_index.reindex()
    assert result['created'] == 1      # 坏目录跳过，好的照建


def test_sync_one_returns_missing_for_dir_without_meta(app):
    os.makedirs(store.artifact_dir('20260104-000000-dddddddd'), exist_ok=True)
    assert artifact_index.sync_one('20260104-000000-dddddddd') == 'missing'
