"""公众号 adapter（v1.10.0 P5）：A20 / A25 / A26 / A27 的机器判定。

图片走两条真实路径：data URI（本地解码）+ 一个本地 HTTP stub（真的 HTTP 下载）。
不访问外网——外网只在人工冒烟里跑一次。
"""
import base64
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from domains.knowledge.artifact import store
from domains.knowledge.artifact.ingest import IngestError, wechat
from domains.knowledge.artifact.models import Artifact

PNG_B64 = ('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')
PNG_BYTES = base64.b64decode(PNG_B64)


@pytest.fixture()
def image_server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header('Content-Type', 'image/png')
            self.send_header('Content-Length', str(len(PNG_BYTES)))
            self.end_headers()
            self.wfile.write(PNG_BYTES)

        def log_message(self, *args):
            pass

    srv = HTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{srv.server_port}/a.png'
    finally:
        srv.shutdown()


def _wechat_html(image_url='', with_content=True):
    content = ''
    if with_content:
        content = f'''
        <p>第一段 <strong>加粗</strong></p>
        <h2>小节标题</h2>
        <p><img data-src="{image_url}" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" alt="远程图"></p>
        <p><img src="data:image/png;base64,{PNG_B64}" alt="内嵌图"></p>
        <blockquote>一句引用</blockquote>
        <ul><li>甲</li><li>乙</li></ul>
        <script>alert(1)</script>
        '''
    return f'''<html><body>
      <h1 class="rich_media_title" id="activity-name">  测试标题  </h1>
      <a class="rich_media_meta" id="js_name">某公众号</a>
      <em id="publish_time">2026-11-19</em>
      <div class="rich_media_content" id="js_content" style="visibility: hidden;">{content}</div>
    </body></html>'''


def test_parse_picks_title_author_publish_and_body():
    parsed = wechat.parse(_wechat_html('https://example.com/a.png'))
    assert parsed['title'] == '测试标题'
    assert parsed['author'] == '某公众号'
    assert parsed['published_at'] == '2026-11-19'
    assert parsed['content_ok'] is True
    assert '<script>' not in parsed['content_html']


def test_parse_handles_nested_title_and_js_publish_time():
    """真实页面：标题套在 <span class="js_title_inner"> 里，#publish_time 是空标签，时间只在 `var ct`。"""
    html = '''<html><head><meta property="og:title" content="兜底标题"></head><body>
      <h1 class="rich_media_title" id="activity-name">
        <span class="js_title_inner">真实标题 &amp; 副题</span>
      </h1>
      <a id="js_name">新华网财经</a>
      <em id="publish_time" class="rich_media_meta"></em>
      <script>var ct = "1793524725";</script>
      <div id="js_content"><p>正文</p></div>
    </body></html>'''
    parsed = wechat.parse(html)
    assert parsed['title'] == '真实标题 & 副题'
    assert parsed['author'] == '新华网财经'
    assert parsed['published_at'].startswith('20') and ':' in parsed['published_at']


def test_ingest_offline_writes_three_columns(app, resource_root, image_server):
    result = wechat.ingest(url='https://mp.weixin.qq.com/s/demo',
                           html=_wechat_html(image_server))

    directory = store.artifact_dir(result['id'])
    meta = store.read_meta(directory)

    # 第一列：原始件（不可变、有 sha256）
    original = os.path.join(directory, 'original.html')
    assert os.path.isfile(original)
    assert meta['original']['sha256'] == store.sha256_file(original)
    assert meta['original']['bytes'] == os.path.getsize(original)

    # 第二列：派生件（带 status / extractor_ver）
    roles = {d['role']: d for d in meta['derived']}
    assert roles['text']['status'] == 'ready'
    assert roles['text']['extractor_ver']
    assert roles['markdown']['path'].startswith('article/公众号/')

    # 第三列：来源
    assert meta['source']['uri'] == 'https://mp.weixin.qq.com/s/demo'
    assert meta['source']['adapter'] == 'wechat'
    assert meta['captured_at']

    # DB 只是投影
    row = Artifact.query.one()
    assert row.id == result['id']
    assert row.derived and row.derived[0].status in ('ready', 'failed')


def test_images_are_localized(app, resource_root, image_server):
    result = wechat.ingest(url='https://mp.weixin.qq.com/s/demo',
                           html=_wechat_html(image_server))
    directory = store.artifact_dir(result['id'])
    img_dir = os.path.join(directory, 'img')
    files = sorted(os.listdir(img_dir))
    assert len(files) == 2, files

    # 一张是 stub 上的 PNG（字节必须一致），一张是 data URI 解出来的
    assert any(open(os.path.join(img_dir, f), 'rb').read() == PNG_BYTES for f in files)

    text = open(os.path.join(directory, 'text.md'), encoding='utf-8').read()
    assert '](img/' in text
    assert '<script' not in text
    assert 'alert(1)' not in text


def test_article_md_is_materialized_with_provenance(app, resource_root, image_server):
    result = wechat.ingest(url='https://mp.weixin.qq.com/s/demo',
                           html=_wechat_html(image_server))
    article = resource_root / 'article' / '公众号'
    md_files = [p for p in article.glob('*.md') if p.name != 'index.md']
    assert len(md_files) == 1
    body = md_files[0].read_text(encoding='utf-8')
    assert body.startswith('# 测试标题')
    assert '> 来源：[https://mp.weixin.qq.com/s/demo]' in body
    assert f'/api/artifact/{result["id"]}/img/' in body
    assert '小节标题' in body


def test_missing_body_marks_failed_but_keeps_artifact(app, resource_root):
    result = wechat.ingest(url='https://mp.weixin.qq.com/s/broken',
                           html=_wechat_html(with_content=False))
    assert result['status'] == 'failed'
    assert result['errors']

    directory = store.artifact_dir(result['id'])
    meta = store.read_meta(directory)
    text = next(d for d in meta['derived'] if d['role'] == 'text')
    assert text['status'] == 'failed'
    assert text['error']

    assert os.path.isfile(os.path.join(directory, 'original.html'))   # 原始件照留
    assert Artifact.query.count() == 1


def test_fetch_failure_leaves_no_artifact(app, resource_root):
    before = os.listdir(str(resource_root / 'artifacts'))
    with pytest.raises(IngestError):
        wechat.ingest(url='ftp://example.com/x')
    assert os.listdir(str(resource_root / 'artifacts')) == before


def test_same_source_twice_keeps_both_snapshots(app, resource_root, image_server):
    first = wechat.ingest(url='https://mp.weixin.qq.com/s/demo',
                          html=_wechat_html(image_server))
    second = wechat.ingest(url='https://mp.weixin.qq.com/s/demo',
                           html=_wechat_html(with_content=False))

    assert first['id'] != second['id']
    first_meta = store.read_meta(store.artifact_dir(first['id']))
    assert first_meta['title'] == '测试标题'
    assert os.path.isfile(store.from_resource_rel(first_meta['original']['path']))
