"""数据根迁移（common/data_root.py）安全测试。

覆盖：完整迁移且源保留、目标非空跳过、prefer_legacy 备份旧目标、空目录接管、
校验失败回滚且不破坏旧目标、迁移记录防重复/防切换路径后误带旧数据。
"""
import json
import os

import common.data_root as data_root
from common.data_root import DATA_SUBDIRS, migrate_legacy_data


def _make_legacy(anchor):
    (anchor / 'instance').mkdir(parents=True)
    (anchor / 'instance' / 'sseditor.db').write_bytes(b'live-db-bytes')
    (anchor / 'config').mkdir()
    (anchor / 'config' / 'llm.json').write_text('{"providers": []}', encoding='utf-8')
    (anchor / 'mcp' / 'pdf-mcp').mkdir(parents=True)
    (anchor / 'mcp' / 'pdf-mcp' / 'server.py').write_text('print(1)', encoding='utf-8')
    (anchor / 'skills').mkdir()
    (anchor / 'skills' / 'demo' / 'SKILL.md').parent.mkdir()
    (anchor / 'skills' / 'demo' / 'SKILL.md').write_text('# demo', encoding='utf-8')
    (anchor / 'shared').mkdir()
    (anchor / 'shared' / 'INDEX.md').write_text('# shared', encoding='utf-8')
    # 无关目录只应原样保留，不被迁移
    (anchor / 'traveler').mkdir()
    (anchor / 'traveler' / 'old.txt').write_text('legacy', encoding='utf-8')
    (anchor / '.env').write_text('RESOURCE_BASE_PATH=x\n', encoding='utf-8')


def test_migrates_all_dirs_and_keeps_source(tmp_path):
    anchor = tmp_path / 'anchor'
    resource = tmp_path / 'resource'
    anchor.mkdir()
    _make_legacy(anchor)

    report = migrate_legacy_data(str(anchor), str(resource), timestamp='T1')

    assert report['errors'] == []
    assert report['backups'] == []
    assert report['marker_written'] is True
    assert sorted(i['name'] for i in report['migrated']) == sorted(DATA_SUBDIRS)
    for name in DATA_SUBDIRS:
        assert os.path.isdir(resource / name)
        # 源目录保留（本地备份），内容仍在
        assert os.path.isdir(anchor / name)
    assert (resource / 'instance' / 'sseditor.db').read_bytes() == b'live-db-bytes'
    assert (anchor / 'instance' / 'sseditor.db').read_bytes() == b'live-db-bytes'
    assert (resource / 'config' / 'llm.json').read_text(encoding='utf-8') == '{"providers": []}'
    assert (resource / 'mcp' / 'pdf-mcp' / 'server.py').exists()
    assert (resource / 'skills' / 'demo' / 'SKILL.md').exists()
    assert (resource / 'shared' / 'INDEX.md').exists()
    # 无关目录不迁移、不删除
    assert (anchor / 'traveler' / 'old.txt').exists()
    assert not (resource / 'traveler').exists()
    # 迁移记录写入锚点
    marker = json.loads((anchor / data_root._MARKER_NAME).read_text(encoding='utf-8'))
    assert set(marker['migrated'].keys()) == set(DATA_SUBDIRS)

    # 幂等：再次执行不会重复搬运
    again = migrate_legacy_data(str(anchor), str(resource), timestamp='T2')
    assert again['migrated'] == []
    assert all(s['reason'] == 'already_migrated' for s in again['skipped'])


def test_marker_prevents_remigrating_when_switching_to_new_resource(tmp_path):
    anchor = tmp_path / 'anchor'
    old_resource = tmp_path / 'resource-a'
    new_resource = tmp_path / 'resource-b'
    anchor.mkdir()
    _make_legacy(anchor)

    first = migrate_legacy_data(str(anchor), str(old_resource), timestamp='T1')
    assert first['errors'] == []

    # 用户切换 RESOURCE_BASE_PATH 到全新目录：锚点旧数据不能再被自动带入
    second = migrate_legacy_data(str(anchor), str(new_resource), timestamp='T2')
    assert second['migrated'] == []
    assert second['errors'] == []
    assert sorted(s['reason'] for s in second['skipped']) == ['already_migrated'] * len(DATA_SUBDIRS)
    assert not new_resource.exists()


def test_skips_non_empty_target_by_default(tmp_path):
    anchor = tmp_path / 'anchor'
    resource = tmp_path / 'resource'
    (anchor / 'instance').mkdir(parents=True)
    (anchor / 'instance' / 'live.txt').write_text('new', encoding='utf-8')
    (resource / 'instance').mkdir(parents=True)
    (resource / 'instance' / 'old.txt').write_text('old', encoding='utf-8')

    report = migrate_legacy_data(str(anchor), str(resource), timestamp='T1')

    assert report['errors'] == []
    assert report['migrated'] == []
    assert report['backups'] == []
    assert report['skipped'] == [{'name': 'instance', 'reason': 'target_non_empty'}]
    # 目标原有数据不被覆盖，源数据也仍在
    assert (resource / 'instance' / 'old.txt').read_text(encoding='utf-8') == 'old'
    assert not (resource / 'instance' / 'live.txt').exists()
    assert (anchor / 'instance' / 'live.txt').read_text(encoding='utf-8') == 'new'


def test_prefer_legacy_backs_up_existing_target(tmp_path):
    anchor = tmp_path / 'anchor'
    resource = tmp_path / 'resource'
    (anchor / 'instance').mkdir(parents=True)
    (anchor / 'instance' / 'live.txt').write_text('new', encoding='utf-8')
    (resource / 'instance').mkdir(parents=True)
    (resource / 'instance' / 'old.txt').write_text('old', encoding='utf-8')

    report = migrate_legacy_data(
        str(anchor), str(resource), prefer_legacy=True, timestamp='T2')

    assert report['errors'] == []
    assert [i['name'] for i in report['migrated']] == ['instance']
    backup = resource / 'instance.pre-migration-T2'
    assert report['backups'] == [{
        'name': 'instance',
        'from': str(resource / 'instance'),
        'to': str(backup),
    }]
    # 旧目标完整备份到备份目录，新目标为锚点数据，源数据保留
    assert (backup / 'old.txt').read_text(encoding='utf-8') == 'old'
    assert (resource / 'instance' / 'live.txt').read_text(encoding='utf-8') == 'new'
    assert not (resource / 'instance' / 'old.txt').exists()
    assert (anchor / 'instance' / 'live.txt').read_text(encoding='utf-8') == 'new'


def test_empty_target_dir_is_filled(tmp_path):
    anchor = tmp_path / 'anchor'
    resource = tmp_path / 'resource'
    (anchor / 'config').mkdir(parents=True)
    (anchor / 'config' / 'llm.json').write_text('{}', encoding='utf-8')
    (resource / 'config').mkdir(parents=True)  # 空目录

    report = migrate_legacy_data(str(anchor), str(resource), timestamp='T1')

    assert report['errors'] == []
    assert [i['name'] for i in report['migrated']] == ['config']
    assert (resource / 'config' / 'llm.json').read_text(encoding='utf-8') == '{}'


def test_verify_failure_rolls_back_and_keeps_old_target(tmp_path, monkeypatch):
    anchor = tmp_path / 'anchor'
    resource = tmp_path / 'resource'
    (anchor / 'instance').mkdir(parents=True)
    (anchor / 'instance' / 'live.txt').write_text('new', encoding='utf-8')
    (resource / 'instance').mkdir(parents=True)
    (resource / 'instance' / 'old.txt').write_text('old', encoding='utf-8')

    real_collect = data_root._collect
    calls = {'n': 0}

    def fake_collect(root):
        calls['n'] += 1
        if calls['n'] == 2:
            # 模拟落位前校验发现不一致
            return {}, set()
        return real_collect(root)

    monkeypatch.setattr(data_root, '_collect', fake_collect)

    report = migrate_legacy_data(
        str(anchor), str(resource), prefer_legacy=True, timestamp='T3')

    assert len(report['errors']) == 1
    assert report['errors'][0].startswith('instance:')
    assert report['migrated'] == []
    # 旧目标被恢复，源数据与服务目录均未被破坏，临时目录已清理
    assert (resource / 'instance' / 'old.txt').read_text(encoding='utf-8') == 'old'
    assert not (resource / 'instance' / 'live.txt').exists()
    assert (anchor / 'instance' / 'live.txt').read_text(encoding='utf-8') == 'new'
    assert not (resource / 'instance.pre-migration-T3').exists()
    leftovers = [p.name for p in resource.iterdir() if '.migrating-' in p.name]
    assert leftovers == []


def _remove_dir_link(path):
    """删除测试创建的 junction/symlink，避免 pytest 清理时误入目标目录。"""
    if os.path.islink(path):
        os.unlink(path)
    elif data_root._is_dir_link(path):
        os.rmdir(path)


def test_migrate_skills_to_shared_merges_backs_up_and_links(tmp_path):
    resource = tmp_path / 'resource'
    (resource / 'skills' / 'demo' / 'scripts').mkdir(parents=True)
    (resource / 'skills' / 'demo' / 'SKILL.md').write_text(
        '---\nname: demo\ndescription: d\n---\n# demo', encoding='utf-8')
    (resource / 'skills' / 'demo' / 'scripts' / 'run.py').write_text(
        'print(1)', encoding='utf-8')

    report = data_root.migrate_skills_to_shared(
        str(resource), timestamp='T1')

    assert report['errors'] == []
    assert report['status'] == 'migrated'
    assert report['link_created'] is True
    shared_dir = resource / 'shared' / 'skills' / 'demo'
    assert (shared_dir / 'SKILL.md').read_text(encoding='utf-8').startswith('---')
    assert (shared_dir / 'scripts' / 'run.py').read_text(encoding='utf-8') == 'print(1)'
    # 旧目录整体保留为备份，数据不丢
    backup = resource / 'skills.pre-shared-T1'
    assert report['backup'] == str(backup)
    assert (backup / 'demo' / 'SKILL.md').exists()
    # 旧路径变为指向共享目录的链接
    assert os.path.exists(resource / 'skills' / 'demo' / 'SKILL.md')

    try:
        again = data_root.migrate_skills_to_shared(
            str(resource), timestamp='T2')
        assert again['status'] == 'already_linked'
        assert again['errors'] == []
    finally:
        _remove_dir_link(resource / 'skills')


def test_migrate_mcp_to_shared_merges_backs_up_and_links(tmp_path):
    resource = tmp_path / 'resource'
    (resource / 'mcp' / 'demo' / 'models').mkdir(parents=True)
    (resource / 'mcp' / 'demo' / 'service.json').write_text(
        '{"name":"demo","description":"old"}', encoding='utf-8')
    (resource / 'mcp' / 'demo' / 'models' / 'a.bin').write_bytes(b'123')
    (resource / 'shared' / 'mcp' / 'demo').mkdir(parents=True)
    (resource / 'shared' / 'mcp' / 'demo' / 'service.json').write_text(
        '{"name":"demo","description":"shared"}', encoding='utf-8')

    report = data_root.migrate_mcp_to_shared(str(resource), timestamp='T1')

    assert report['errors'] == []
    assert report['status'] == 'migrated'
    assert report['link_created'] is True
    assert 'demo/service.json' in report['conflicts']
    # 共享目录已有声明不被覆盖，缺失的运行文件补入
    assert (resource / 'shared' / 'mcp' / 'demo' / 'service.json').read_text(
        encoding='utf-8').endswith('"shared"}')
    assert (resource / 'shared' / 'mcp' / 'demo' / 'models' / 'a.bin').read_bytes() == b'123'
    # 旧目录完整备份，旧路径变成链接
    backup = resource / 'mcp.pre-shared-T1'
    assert report['backup'] == str(backup)
    assert (backup / 'demo' / 'service.json').read_text(
        encoding='utf-8').endswith('"old"}')
    assert os.path.exists(resource / 'mcp' / 'demo' / 'models' / 'a.bin')

    try:
        again = data_root.migrate_mcp_to_shared(str(resource), timestamp='T2')
        assert again['status'] == 'already_linked'
        assert again['errors'] == []
    finally:
        _remove_dir_link(resource / 'mcp')


def test_migrate_skills_to_shared_keeps_existing_target_and_backup(tmp_path):
    resource = tmp_path / 'resource'
    (resource / 'skills' / 'demo').mkdir(parents=True)
    (resource / 'skills' / 'demo' / 'SKILL.md').write_text('old-source', encoding='utf-8')
    (resource / 'skills' / 'only-local').mkdir()
    (resource / 'skills' / 'only-local' / 'SKILL.md').write_text('local', encoding='utf-8')
    (resource / 'shared' / 'skills' / 'demo').mkdir(parents=True)
    (resource / 'shared' / 'skills' / 'demo' / 'SKILL.md').write_text(
        'shared-new', encoding='utf-8')

    report = data_root.migrate_skills_to_shared(
        str(resource), timestamp='T1', create_link=False)

    assert report['errors'] == []
    assert report['status'] == 'migrated'
    assert report['link_created'] is False
    assert 'demo/SKILL.md' in report['conflicts']
    # 目标已有版本不被覆盖
    assert (resource / 'shared' / 'skills' / 'demo' / 'SKILL.md').read_text(
        encoding='utf-8') == 'shared-new'
    # 缺失技能被补入共享目录
    assert (resource / 'shared' / 'skills' / 'only-local' / 'SKILL.md').read_text(
        encoding='utf-8') == 'local'
    # 冲突的旧文件仍在备份中
    backup = resource / 'skills.pre-shared-T1'
    assert (backup / 'demo' / 'SKILL.md').read_text(encoding='utf-8') == 'old-source'
    assert (backup / 'only-local' / 'SKILL.md').exists()


def test_sync_stable_skills_link_creates_and_retargets(tmp_path):
    link = tmp_path / 'anchor' / 'links' / 'skills'
    target_a = tmp_path / 'res-a' / 'shared' / 'skills'
    target_b = tmp_path / 'res-b' / 'shared' / 'skills'
    (target_a / 'demo').mkdir(parents=True)
    (target_a / 'demo' / 'SKILL.md').write_text('a', encoding='utf-8')
    (target_b / 'fresh').mkdir(parents=True)
    (target_b / 'fresh' / 'SKILL.md').write_text('b', encoding='utf-8')

    try:
        first = data_root.sync_stable_skills_link(
            target_path=str(target_a), link_path=str(link))
        assert first['status'] == 'created'
        assert (link / 'demo' / 'SKILL.md').read_text(encoding='utf-8') == 'a'

        again = data_root.sync_stable_skills_link(
            target_path=str(target_a), link_path=str(link))
        assert again['status'] == 'already_linked'

        switched = data_root.sync_stable_skills_link(
            target_path=str(target_b), link_path=str(link))
        assert switched['status'] == 'updated'
        assert (link / 'fresh' / 'SKILL.md').read_text(encoding='utf-8') == 'b'
        assert not (link / 'demo').exists()
        # 旧目标数据不受链接切换影响
        assert (target_a / 'demo' / 'SKILL.md').read_text(encoding='utf-8') == 'a'
    finally:
        if data_root._is_dir_link(link):
            data_root._remove_dir_link(link)


def test_sync_stable_skills_link_refuses_regular_directory(tmp_path):
    link = tmp_path / 'anchor' / 'links' / 'skills'
    target = tmp_path / 'res' / 'shared' / 'skills'
    (link / 'keep').mkdir(parents=True)
    (link / 'keep' / 'SKILL.md').write_text('keep', encoding='utf-8')
    (target / 'new').mkdir(parents=True)

    report = data_root.sync_stable_skills_link(
        target_path=str(target), link_path=str(link))

    assert report['status'] == 'skipped_not_link'
    assert report['error']
    assert (link / 'keep' / 'SKILL.md').read_text(encoding='utf-8') == 'keep'
    assert not (link / 'new').exists()


def test_stable_skills_link_path_uses_anchor(monkeypatch, tmp_path):
    from config import Config
    monkeypatch.setattr(Config, 'USER_DATA_DIR', str(tmp_path / 'anchor'))
    assert data_root.stable_skills_link_path() == os.path.join(
        str(tmp_path / 'anchor'), 'links', 'skills')
