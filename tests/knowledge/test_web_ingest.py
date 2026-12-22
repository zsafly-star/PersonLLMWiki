"""网页快照 adapter（v1.12.0）：去噪、正文抽取、来源存活状态。"""
import os

import requests

from domains.knowledge.artifact import store
from domains.knowledge.artifact.ingest import IngestError, _shared, web
from domains.knowledge.artifact.models import Artifact

OG_HTML = '''<html><head>
<title>后备标题</title>
<meta property="og:title" content="网页标题 A">
<meta property="og:site_name" content="示例站">
<meta property="article:published_time" content="2026-11-20T09:00:00+08:00">
</head><body>
<nav>导航栏噪音 NAVTEXT</nav>
<header>页头噪音 HEADERTEXT</header>
<article>
  <h1>正文标题</h1>
  <p>这是正文第一段，长度需要超过八十个字符的门槛，所以这里多写一点内容，
     确保抽取成功的判定成立，而不是因为字数不足被误判成抽取失败。</p>
  <p>第二段含 <strong>粗体</strong> 与 <a href="https://example.com">链接</a>。</p>
</article>
<footer>页脚噪音 FOOTERTEXT</footer>
<script>var noise = 1</script>
</body></html>'''

NO_ARTICLE_HTML = '''<html><body>
<nav>导航噪音</nav>
<div class="content">
  <h2>没有 article 标签的页面</h2>
  <p>这里同样需要足够多的正文文字来通过八十个字符的门槛，否则会被判为抽取失败，
     所以我们继续写满这一段，让它看起来像一篇真正有内容的文章。</p>
</div>
<footer>页脚噪音</footer>
</body></html>'''

THIN_HTML = '<html><body><p>太短</p></body></html>'


def test_parse_prefers_article_and_drops_noise():
    parsed = web.parse(OG_HTML)
    assert parsed['title'] == '网页标题 A'
    assert parsed['author'] == '示例站'
    assert parsed['published_at'].startswith('2026-11-20')
    assert parsed['content_ok'] is True
    for noise in ('NAVTEXT', 'HEADERTEXT', 'FOOTERTEXT', 'var noise'):
        assert noise not in parsed['content_html']


def test_parse_falls_back_to_body_without_article():
    parsed = web.parse(NO_ARTICLE_HTML)
    assert parsed['content_ok'] is True
    assert '没有 article 标签的页面' in parsed['content_html']
    assert '导航噪音' not in parsed['content_html']


def test_ingest_offline_writes_three_columns(app, resource_root):
    result = web.ingest(url='https://example.com/post/1', html=OG_HTML)
    assert result['status'] == 'ready'
    assert result['errors'] == []

    directory = store.artifact_dir(result['id'])
    meta = store.read_meta(directory)
    assert meta['kind'] == 'web'
    assert meta['source']['adapter'] == 'web'
    assert meta['source']['status'] == 'alive'
    assert meta['source']['last_check']
    assert os.path.isfile(os.path.join(directory, 'original.html'))

    text = open(os.path.join(directory, 'text.md'), encoding='utf-8').read()
    assert '正文第一段' in text
    assert 'NAVTEXT' not in text

    md_files = [p for p in (resource_root / 'article' / '网页').glob('*.md') if p.name != 'index.md']
    assert len(md_files) == 1
    assert md_files[0].read_text(encoding='utf-8').startswith('# 网页标题 A')

    row = Artifact.query.one()
    assert row.kind == 'web'
    assert row.source_status == 'alive'


def test_thin_page_marks_failed_but_keeps_artifact(app):
    result = web.ingest(url='https://example.com/thin', html=THIN_HTML)
    assert result['status'] == 'failed'
    assert result['errors']
    meta = store.read_meta(store.artifact_dir(result['id']))
    text = next(d for d in meta['derived'] if d['role'] == 'text')
    assert text['status'] == 'failed'
    assert Artifact.query.count() == 1


def test_fetch_failure_leaves_no_artifact(app, resource_root):
    before = os.listdir(str(resource_root / 'artifacts'))
    try:
        web.ingest(url='ftp://example.com/x')
    except IngestError:
        pass
    else:
        raise AssertionError('非 http(s) 链接必须报错')
    assert os.listdir(str(resource_root / 'artifacts')) == before


CSDN_521_HTML = r'''<html><body><script language="javascript"> window.onload=setTimeout("iy(195)", 200); function iy(WM) {var qo, mo="", no="", oo = [0xa7,0xa8,0x54,0x46,0x42,0xd5,0xd9,0xc5,0xca,0xc5,0x98,0x5d,0x4f,0x55,0x5b,0xd7,0xc1,0xc9,0xd5,0x89,0x6e,0x3c,0x23,0x3e,0x39,0x8d,0x8c,0x8e,0xa4,0xbc,0xde,0xc9,0xdb,0xde,0xca,0xe8,0xf8,0xf9,0xe9,0xee,0x21,0x33,0x3f,0xf2,0xaf,0xc1,0x83,0x5e,0x50,0x12,0x94,0x86,0x5d,0x1e,0xdd,0x15,0xcb,0x82,0x41,0x18,0x11,0xcf,0x8d,0x44,0x03,0x73,0x65,0x75,0x34,0x40,0xe9,0xa7,0x67,0x74,0x38,0x05,0xc6,0x9e,0x5c,0x4c,0xcb,0x8f,0x4a,0x0b,0x16,0x8f,0x51,0x15,0xcc,0xd8,0x74,0x32,0xef,0xb3,0x74,0x99,0x55,0x0d,0xcb,0x87,0x07,0x19,0xda,0x97,0x52,0x53,0x5f,0x1c,0xdb,0x9f,0x67,0x27,0xe4,0xbc,0x7a,0xca,0x81,0x5d,0x1d,0xde,0x76,0x35,0xf1,0xab,0x7a,0x21,0x2d,0x24,0x23,0x2b,0xa5,0xa6,0xb2,0xb4,0x68,0xc2,0xe6,0xec,0xf1,0xb4,0xc8,0x97,0x58,0x18,0xdb,0x47,0x72,0x7e,0x70,0x34,0x8c,0x4d,0x0a,0xd8,0x98,0x8a,0x4a,0x03,0xc1,0x98,0xed,0xa6,0x67,0x24,0xf2,0x5d,0x6b,0x8f,0xaa,0x64,0xae,0x7d,0x68,0x6e,0x72,0xa2,0xb2,0xba,0xbf,0x73,0xa4,0x69,0x7b,0x7d,0x68,0x2b,0x30,0xf4,0xf9,0xe5,0x5f,0x5a,0x14,0xc2,0xc1,0xc7,0xd7,0xd2,0xd9,0x8d,0xc0,0x66,0x40,0xee,0x11,0x5d,0x49,0x5b,0x57,0x58,0xea,0xf6,0xa4,0x7e,0x7c,0x42,0x4a,0x4f,0x5a,0x60,0x04,0x02,0xc6,0xd1,0xd7,0xc4,0xd6,0xd2,0xd6,0xc2,0xf6,0xfb,0xf6,0xbb,0xbe,0xc3,0xc9,0xdb,0xcb,0xc6,0xf2,0xfa,0x00,0xe5,0xb9,0xce,0x9c,0x83,0x9e,0x99,0x03,0x02,0x04,0xdc,0x82,0x33,0xf8,0xe9,0xec,0xf2,0x2f,0x3d,0xe1,0xf3,0xf5,0xa5,0xb0,0xb5,0x7a,0x7f,0x88,0x94,0x8f,0x55,0x58,0xb2,0xb8,0xb5,0xa1,0xa4,0x08,0x20,0x36,0x2e,0x34,0x85,0x87,0x8e,0x96,0x9b,0xf0,0xf6,0xbc,0xac,0xad,0x50,0x4b,0x53,0x45,0x48,0x0d,0x19,0xde,0xc9,0xd5,0xe9,0xe4,0xf4,0xfc,0xff,0xe6,0xe8,0xae,0x6e,0x2a,0x95,0x52,0x0d,0xc4,0x85,0x40,0xff,0xa1,0x7d,0x2b,0x49,0x3b];qo = "qo=325; do{oo[qo]=(-oo[qo])&0xff; oo[qo]=(((oo[qo]>>5)|((oo[qo]<<3)&0xff))-149)&0xff;} while(--qo>=2);"; eval(qo);qo = 324; do { oo[qo] = (oo[qo] - oo[qo - 1]) & 0xff; } while (-- qo >= 3 );qo = 1; for (;;) { if (qo > 324) break; oo[qo] = ((((((oo[qo] + 150) & 0xff) + 255) & 0xff) << 5) & 0xff) | (((((oo[qo] + 150) & 0xff) + 255) & 0xff) >> 3); qo++;}po = ""; for (qo = 1; qo < oo.length - 1; qo++) if (qo % 5) po += String.fromCharCode(oo[qo] ^ WM);eval("qo=eval;qo(po);");} </script> </body></html>'''


class _FakeResponse:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text
        self.encoding = 'utf-8'
        self.cookies = requests.cookies.RequestsCookieJar()


def test_fetch_html_solves_521_cookie_challenge(monkeypatch):
    solved = _shared._solve_js_cookie_challenge(CSDN_521_HTML)
    assert solved
    assert solved.startswith('https_ydclearance=')
    assert 'domain=.csdn.net' in solved

    class FakeSession:
        def __init__(self):
            self.cookies = requests.cookies.RequestsCookieJar()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, url, headers=None, timeout=None):
            assert self.cookies.get('https_ydclearance', domain='.csdn.net')
            return _FakeResponse(200, '<html>released</html>')

    def fake_get(url, headers=None, timeout=None):
        return _FakeResponse(521, CSDN_521_HTML)

    monkeypatch.setattr(_shared.requests, 'get', fake_get)
    monkeypatch.setattr(_shared.requests, 'Session', FakeSession)
    assert _shared.fetch_html('https://blog.csdn.net/u/article/details/1') == '<html>released</html>'
