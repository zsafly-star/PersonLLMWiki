"""产物的 HTTP 面（v1.10.0 P4/P5）：A19 / A31 的机器判定。"""
import json

from domains.knowledge.artifact import store

HTML = '''<html><body>
<h1 id="activity-name">接口标题</h1>
<a id="js_name">接口号</a>
<em id="publish_time">2026-11-19</em>
<div class="rich_media_content" id="js_content"><p>正文一段</p></div>
</body></html>'''


def _import(client, url='https://mp.weixin.qq.com/s/api-demo', html=HTML):
    resp = client.post('/api/artifact/import/wechat', json={'url': url, 'html': html})
    return resp.get_json()


def test_import_returns_artifact_and_article(client):
    body = _import(client)
    assert body['code'] == 200
    data = body['data']
    assert data['id']
    assert data['status'] == 'ready'
    assert data['article_rel'].startswith('article/公众号/')


def test_detail_has_three_columns(client):
    artifact_id = _import(client)['data']['id']
    body = client.get(f'/api/artifact/{artifact_id}').get_json()
    assert body['code'] == 200
    data = body['data']

    assert set(data['original']) == {'path', 'sha256', 'bytes', 'mime'}
    assert data['original']['sha256']
    assert set(data['provenance']) == {
        'source_uri', 'method', 'adapter', 'adapter_ver', 'captured_at',
        # v1.12.0：来源存活状态
        'status', 'last_check'}
    assert data['provenance']['adapter'] == 'wechat'
    assert {d['role'] for d in data['derived']} == {'text', 'markdown'}


def test_detail_exposes_absolute_article_path(client):
    """v1.11.0 R1/A1：派生 md 的绝对路径（文章页路由吃绝对路径）。"""
    import os

    artifact_id = _import(client)['data']['id']
    data = client.get(f'/api/artifact/{artifact_id}').get_json()['data']
    assert data['article_path']
    assert os.path.isabs(data['article_path'])
    assert os.path.isfile(data['article_path'])

    listed = client.get('/api/artifact/list').get_json()['data']['items']
    assert listed[0]['article_path'] == data['article_path']


def test_missing_derived_markdown_yields_empty_article_path(client):
    """A2：没有可用派生 md 时给空串，前端据此隐藏「打开文章」。"""
    body = _import(
        client,
        url='https://mp.weixin.qq.com/s/no-body',
        html='<html><body><h1 id="activity-name">无正文</h1></body></html>',
    )
    artifact_id = body['data']['id']
    data = client.get(f'/api/artifact/{artifact_id}').get_json()['data']
    assert data['article_path'] == ''


def test_snapshot_is_never_inline_html(client):
    artifact_id = _import(client)['data']['id']
    resp = client.get(f'/api/artifact/{artifact_id}/snapshot')
    assert resp.status_code == 200
    assert resp.mimetype == 'text/plain'
    assert 'attachment' in (resp.headers.get('Content-Disposition') or '')
    assert b'<html>' in resp.data


def test_text_endpoint_serves_derived_markdown(client):
    artifact_id = _import(client)['data']['id']
    resp = client.get(f'/api/artifact/{artifact_id}/text')
    assert resp.status_code == 200
    assert '正文一段' in resp.get_data(as_text=True)


def test_list_and_reindex(client):
    _import(client)
    listed = client.get('/api/artifact/list?kind=wechat').get_json()
    assert listed['code'] == 200
    assert listed['data']['total'] == 1
    assert listed['data']['items'][0]['kind'] == 'wechat'

    resp = client.post('/api/artifact/reindex', json={'prune': True}).get_json()
    assert resp['code'] == 200
    assert set(resp['data']) >= {'created', 'updated', 'pruned', 'total'}


def test_unknown_artifact_is_404_business_error(client):
    body = client.get('/api/artifact/20990101-000000-ffffffff').get_json()
    assert body['code'] == 404


def test_import_rejects_missing_url_and_non_http(client):
    assert client.post('/api/artifact/import/wechat', json={}).get_json()['code'] != 200
    bad = client.post('/api/artifact/import/wechat',
                      json={'url': 'file:///c:/secret.txt'}).get_json()
    assert bad['code'] != 200


def test_image_route_blocks_traversal(client):
    artifact_id = _import(client)['data']['id']
    body = client.get(f'/api/artifact/{artifact_id}/img/..%2F..%2Fmeta.json').get_json()
    assert body['code'] in (400, 404)


def test_meta_on_disk_matches_api(client):
    artifact_id = _import(client)['data']['id']
    meta = store.read_meta(store.artifact_dir(artifact_id))
    api = client.get(f'/api/artifact/{artifact_id}').get_json()['data']
    assert meta['title'] == api['title']
    assert meta['original']['sha256'] == api['original']['sha256']
    assert json.dumps(meta['source']['uri']) == json.dumps(api['provenance']['source_uri'])
