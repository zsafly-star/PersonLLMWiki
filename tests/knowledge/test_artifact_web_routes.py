"""网页导入 + 来源复查（v1.12.0）的 HTTP 面。"""
import os

WEB_HTML = '''<html><head>
<meta property="og:title" content="接口网页标题">
<meta property="og:site_name" content="接口站">
</head><body><article>
<h1>接口正文标题</h1>
<p>正文第一段，长度超过八十个字符的门槛，用来确认抽取成功，所以这里多写一些文字，
   让内容看起来像一篇真实的文章而不是占位符，并且再补一句以免刚好卡在阈值上。</p>
<p>第二段同样写满一点，保证整页的可用文本稳稳越过抽取门槛，不会因为差几个字被误判。</p>
</article></body></html>'''


def _import_web(client, url='https://example.com/api-demo', html=WEB_HTML):
    return client.post('/api/artifact/import/web', json={'url': url, 'html': html}).get_json()


def test_import_web_returns_artifact_and_article(client):
    body = _import_web(client)
    assert body['code'] == 200
    data = body['data']
    assert data['status'] == 'ready'
    assert data['article_rel'].startswith('article/网页/')

    detail = client.get(f"/api/artifact/{data['id']}").get_json()['data']
    assert detail['kind'] == 'web'
    assert detail['provenance']['adapter'] == 'web'
    assert detail['provenance']['status'] == 'alive'
    assert os.path.isabs(detail['article_path'])


def test_list_filters_by_web_kind(client):
    _import_web(client)
    listed = client.get('/api/artifact/list?kind=web').get_json()['data']
    assert listed['total'] == 1
    assert listed['items'][0]['kind'] == 'web'

    wechat_only = client.get('/api/artifact/list?kind=wechat').get_json()['data']
    assert wechat_only['total'] == 0


def test_recheck_updates_source_status(client, monkeypatch):
    artifact_id = _import_web(client)['data']['id']

    from domains.knowledge.artifact import routes as artifact_routes

    monkeypatch.setattr(artifact_routes, 'probe_url', lambda url: 'dead')
    body = client.post(f'/api/artifact/{artifact_id}/recheck').get_json()
    assert body['code'] == 200
    assert body['data']['status'] == 'dead'

    detail = client.get(f'/api/artifact/{artifact_id}').get_json()['data']
    assert detail['provenance']['status'] == 'dead'
    assert detail['provenance']['last_check']


def test_recheck_without_uri_is_business_error(client):
    body = client.post('/api/artifact/import/web', json={'html': WEB_HTML}).get_json()
    assert body['code'] == 200
    artifact_id = body['data']['id']

    resp = client.post(f'/api/artifact/{artifact_id}/recheck').get_json()
    assert resp['code'] != 200


def test_recheck_unknown_artifact(client):
    resp = client.post('/api/artifact/20990101-000000-ffffffff/recheck').get_json()
    assert resp['code'] == 404
