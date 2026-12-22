"""资源路径设置接口测试：保存到锚点 .env、重启生效语义、不热切换运行期路径。"""


def _isolate_anchor(monkeypatch, tmp_path):
    from config import Config
    anchor = tmp_path / 'anchor'
    anchor.mkdir()
    active = tmp_path / 'active-resource'
    active.mkdir()
    monkeypatch.setattr(Config, 'USER_DATA_DIR', str(anchor))
    monkeypatch.setattr(Config, 'RESOURCE_BASE_PATH', str(active))
    for attr, sub in (
        ('INSTANCE_PATH', 'instance'),
        ('CONFIG_DIR', 'config'),
        ('MCP_DIR', 'shared/mcp'),
        ('SKILLS_DIR', 'shared/skills'),
        ('SHARED_DIR', 'shared'),
    ):
        monkeypatch.setattr(Config, attr, str(active / sub))
    return anchor, active


def test_get_path_reports_active_dirs(client_full, tmp_path, monkeypatch):
    anchor, active = _isolate_anchor(monkeypatch, tmp_path)

    resp = client_full.get('/api/settings/path')
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['resource_path'] == str(active)
    assert data['saved_resource_path'] == str(active)
    assert data['restart_required'] is False
    assert data['data_dir'] == str(anchor)
    assert data['instance_path'] == str(active / 'instance')
    assert data['shared_dir'] == str(active / 'shared')


def test_save_path_persists_env_and_requires_restart(client_full, tmp_path, monkeypatch):
    from config import Config
    anchor, active = _isolate_anchor(monkeypatch, tmp_path)
    (anchor / '.env').write_text('PORT=5001\nRESOURCE_BASE_PATH=' + str(active) + '\n',
                                 encoding='utf-8')
    (active / 'article').mkdir()
    (active / 'article' / 'keep.md').write_text('keep', encoding='utf-8')
    target = tmp_path / 'new-resource'

    resp = client_full.post('/api/settings/path', json={'resource_path': str(target)})
    assert resp.status_code == 200
    body = resp.get_json()
    data = body['data']
    assert data['resource_path'] == str(target)
    assert data['active_resource_path'] == str(active)
    assert data['restart_required'] is True
    assert '重启' in body['message']

    # .env 写入锚点，保留其它配置行
    env_text = (anchor / '.env').read_text(encoding='utf-8')
    assert 'PORT=5001' in env_text
    assert 'RESOURCE_BASE_PATH=' + str(target) in env_text
    # 仅创建用户内容目录；不热切换运行期路径，旧目录数据保持不动
    for sub in ('article', 'img', 'attachments', 'wiki'):
        assert (target / sub).is_dir()
    assert Config.RESOURCE_BASE_PATH == str(active)
    assert (active / 'article' / 'keep.md').read_text(encoding='utf-8') == 'keep'

    # 重启前 GET 同时返回当前生效路径与待生效路径
    get_data = client_full.get('/api/settings/path').get_json()['data']
    assert get_data['resource_path'] == str(active)
    assert get_data['saved_resource_path'] == str(target)
    assert get_data['restart_required'] is True


def test_save_same_path_no_restart_needed(client_full, tmp_path, monkeypatch):
    anchor, active = _isolate_anchor(monkeypatch, tmp_path)

    resp = client_full.post('/api/settings/path', json={'resource_path': str(active)})
    body = resp.get_json()
    assert body['data']['restart_required'] is False
    assert body['data']['created_dirs']
    assert (active / 'article').is_dir()
