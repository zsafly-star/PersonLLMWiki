"""接入插件宿主（v1.14.0）：清单、配置/密钥、命令插件执行、入库与去重。"""
import json
import os

from domains.knowledge.artifact import store
from domains.knowledge.artifact.plugins import host
from domains.knowledge.artifact.plugins import seed as plugin_seed
from domains.knowledge.artifact.models import Artifact

FAKE_ADAPTER = '''import base64, json, sys
req = json.load(sys.stdin)
action = req.get("action")
cfg = req.get("config") or {}
inp = req.get("input") or {}

if action == "test":
    print(json.dumps({"ok": True, "data": {"ok": True, "detail": "fake ready"}}))
elif action == "import":
    md = "# Fake 文档\\n\\n正文：" + str(inp.get("q") or "无")
    print(json.dumps({"ok": True, "data": {"items": [{
        "markdown": md, "filename": "fake.md", "title": "Fake 文档",
        "source": {"channel": "fake", "uri": "fake://one"}}]}}))
elif action == "sync":
    md = "# 同步文档\\n\\n同一份内容，用来看去重"
    print(json.dumps({"ok": True, "data": {"items": [
        {"markdown": md, "filename": "same.md", "title": "同步文档"},
        {"markdown": md, "filename": "same.md", "title": "同步文档"}]}}))
else:
    print(json.dumps({"ok": False, "error": "unknown action"}))
'''


def _write_plugin(root, plugin_id, manifest, adapter=FAKE_ADAPTER):
    d = root / 'plugins' / plugin_id
    d.mkdir(parents=True, exist_ok=True)
    (d / 'plugin.json').write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
    if adapter:
        (d / 'adapter.py').write_text(adapter, encoding='utf-8')
    return d


FAKE_MANIFEST = {
    'id': 'fake',
    'name': '假插件',
    'version': '1.0.0',
    'description': '测试用命令插件',
    'capabilities': ['test', 'import', 'sync'],
    'entry': {'type': 'command', 'command': ['python', '{plugin_dir}/adapter.py', '--action', '{action}']},
    'config_schema': {
        'type': 'object',
        'properties': {
            'label': {'type': 'string', 'title': '标签', 'default': 'x'},
            'token': {'type': 'string', 'title': '令牌', 'x-secret': True},
        },
        'required': ['label'],
    },
}


def test_builtin_plugins_are_listed(client):
    items = client.get('/api/plugin/list').get_json()['data']['items']
    ids = {i['id'] for i in items}
    assert {'wechat', 'web', 'doc'} <= ids
    wechat = next(i for i in items if i['id'] == 'wechat')
    assert wechat['builtin'] is True
    assert wechat['entry_type'] == 'builtin'
    assert wechat['configured'] is True
    assert 'import' in wechat['capabilities']


def test_get_unknown_plugin_returns_business_error(client):
    body = client.get('/api/plugin/nope').get_json()
    assert body['code'] == 404


def test_seed_plugin_is_copied_and_listed(resource_root, client, monkeypatch):
    from config import Config

    seed_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), 'seed')
    monkeypatch.setattr(Config, 'SEED_DIR', seed_dir)
    copied = plugin_seed.ensure_seed_plugins()
    assert 'wecom' in copied
    assert (resource_root / 'plugins' / 'wecom' / 'plugin.json').is_file()

    items = client.get('/api/plugin/list').get_json()['data']['items']
    wecom = next(i for i in items if i['id'] == 'wecom')
    assert wecom['entry_type'] == 'command'
    assert wecom['configured'] is False  # cli_path 是必填
    assert 'cli_path' in wecom['config_schema']['properties']


def test_config_roundtrip_and_secret_masking(resource_root, client):
    _write_plugin(resource_root, 'fake', FAKE_MANIFEST)

    body = client.put('/api/plugin/fake/config',
                      json={'label': '周报', 'token': 's3cret'}).get_json()
    assert body['code'] == 200
    assert body['data']['configured'] is True
    assert body['data']['config']['token'] == '***'
    assert body['data']['config_schema']['properties']['token']['x-has-value'] is True

    detail = client.get('/api/plugin/fake').get_json()['data']
    assert detail['config']['label'] == '周报'
    assert detail['config']['token'] == '***'

    # 再存一次但 token 传 *** → 旧密钥保留
    client.put('/api/plugin/fake/config', json={'label': '周报2', 'token': '***'})
    detail = client.get('/api/plugin/fake').get_json()['data']
    assert detail['config']['token'] == '***'
    assert detail['config']['label'] == '周报2'


def test_command_plugin_test_action(resource_root, client):
    _write_plugin(resource_root, 'fake', FAKE_MANIFEST)
    client.put('/api/plugin/fake/config', json={'label': 'x'})
    body = client.post('/api/plugin/fake/test').get_json()
    assert body['code'] == 200
    assert body['data']['detail']['detail'] == 'fake ready'


def test_command_plugin_import_ingests_markdown(resource_root, client):
    _write_plugin(resource_root, 'fake', FAKE_MANIFEST)
    client.put('/api/plugin/fake/config', json={'label': 'x'})

    body = client.post('/api/plugin/fake/import', json={'q': '关键词'}).get_json()
    assert body['code'] == 200
    assert body['data']['imported'] == 1

    row = Artifact.query.one()
    assert row.kind == 'doc'
    meta = store.read_meta(store.artifact_dir(row.id))
    assert meta['doc_type'] == 'md'
    assert meta['source']['channel'] == 'fake'
    assert (resource_root / 'article' / '文档' / 'Fake 文档.md').is_file()


def test_sync_dedupes_by_sha(resource_root, client):
    _write_plugin(resource_root, 'fake', FAKE_MANIFEST)
    client.put('/api/plugin/fake/config', json={'label': 'x'})

    body = client.post('/api/plugin/fake/sync', json={}).get_json()
    data = body['data']
    assert data['total'] == 2
    assert data['imported'] == 1
    assert data['skipped'] == 1
    assert Artifact.query.count() == 1


def test_disabled_plugin_refuses_import(resource_root, client):
    _write_plugin(resource_root, 'fake', FAKE_MANIFEST)
    client.put('/api/plugin/fake/config', json={'label': 'x', 'enabled': False})

    body = client.post('/api/plugin/fake/import', json={'q': 'x'}).get_json()
    assert body['code'] != 200
    assert '未启用' in body['message']


def test_plugin_without_required_config_is_not_configured(resource_root, client):
    _write_plugin(resource_root, 'fake', FAKE_MANIFEST)
    body = client.post('/api/plugin/fake/import', json={}).get_json()
    assert body['code'] != 200
    assert '尚未配置' in body['message']


def test_broken_manifest_is_skipped_not_fatal(resource_root, client):
    d = resource_root / 'plugins' / 'broken'
    d.mkdir(parents=True, exist_ok=True)
    (d / 'plugin.json').write_text('{ not json', encoding='utf-8')
    items = client.get('/api/plugin/list').get_json()['data']['items']
    assert all(i['id'] != 'broken' for i in items)


def test_host_invoke_builtin_wechat(app, resource_root):
    html = ('<html><body><h1 id="activity-name">标题</h1>'
            '<div id="js_content"><p>正文足够长，用来验证内置插件通路。</p></div>'
            '</body></html>')
    result = host.invoke('wechat', 'import', {'url': 'https://mp.weixin.qq.com/s/x', 'html': html})
    assert result['status'] == 'ready'
    assert Artifact.query.count() == 1
