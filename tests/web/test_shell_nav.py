"""v1.6.0 P1 壳导航回归（§3.5 可机检部分）。

- A1：/shell 左栏 6 入口 + 项目/分组/平铺 文本顺序
- A3：frag/非 frag 分侧标记（PLW 侧；svc 侧见 traveler-svc/tests/test_pages.py）
- R1.1：同源代理（URL/method/body/Content-Type/SSE 流式/502/兜底）
- R1.4/R1.5：shell-nav.js 源级检查（frag=1、/shell?page= pushState、popstate、滚动、报错捕获）
"""
import re

import pytest

RAIL_ORDER = ['文章', '图片', '知识库', '角色', '待办（需求）', '定时任务', '项目', '分组', '平铺']


class TestRailOrder:
    """A1：左栏文本顺序（正则取 /shell HTML 文本序，取巧必翻车）。"""

    def test_rail_text_order(self, client_full):
        """A1 说「DOM 文本序列」：取左栏 DOM 段，剥标签后按词序断言。"""
        html = client_full.get('/shell').get_data(as_text=True)
        m = re.search(r'<aside class="rail">.*?</aside>', html, re.S)
        assert m, '未找到左栏 <aside class="rail">'
        text = re.sub(r'<[^>]+>', ' ', m.group(0))
        pos = -1
        for word in RAIL_ORDER:
            i = text.find(word)
            assert i >= 0, f'左栏缺少「{word}」'
            assert i > pos, f'左栏顺序错误：「{word}」出现在前一项之前'
            pos = i

    def test_roles_entry_points_to_traveler_roles(self, client_full):
        """入口第 4 项「角色」→ /traveler?tab=roles（§12 Q1）。"""
        html = client_full.get('/shell').get_data(as_text=True)
        assert 'data-page="/traveler?tab=roles"' in html
        assert '<span>角色</span>' in html


class TestFragMarkers:
    """A3 修订版（§13.1）：PLW 侧 frag=1 与非 frag 的互斥断言。"""

    def test_frag_output_is_fragment(self, client_full):
        resp = client_full.get('/article?frag=1')
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        # 五禁：frame 标记 / DOCTYPE / html / body / class="aside
        for bad in ('<!--frame-->', '<!DOCTYPE', '<!doctype', '<html', '<body',
                    'class="aside'):
            assert bad not in html, f'frag 泄漏外壳标记：{bad}'
        # 必含页面独有文本（article 页根容器类）
        assert 'article-main-view' in html

    def test_full_output_has_frame_marker(self, client_full):
        resp = client_full.get('/article')
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert '<!--frame-->' in html
        # 五必含：frame 注释 / DOCTYPE / html / body / class="aside
        for need in ('<!DOCTYPE', '<html', '<body', 'class="aside'):
            assert need in html, f'整页缺少 {need}'

    def test_other_pages_frag_clean(self, client_full):
        """/wiki、/todo、/settings 的 frag 同样干净且各有独有文本。"""
        cases = {'/wiki': 'wiki', '/todo': 'todo', '/settings': 'settings'}
        for path, marker in cases.items():
            html = client_full.get(path + '?frag=1').get_data(as_text=True)
            for bad in ('<!--frame-->', '<!DOCTYPE', '<!doctype', '<html', '<body',
                        'class="aside'):
                assert bad not in html, f'{path} frag 泄漏：{bad}'
            assert marker in html, f'{path} frag 缺少页面内容'


class _FakeUpstream:
    def __init__(self, status_code=200, content=b'ok', headers=None, chunks=None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {'Content-Type': 'text/html; charset=utf-8'}
        self._chunks = chunks
        self.closed = False

    def iter_content(self, chunk_size=None):
        return iter(self._chunks or [])

    def close(self):
        self.closed = True


class TestProxySemantics:
    """R1.1：代理转 method/Content-Type/body，SSE 流式，断连 502。"""

    def test_forwards_method_body_and_content_type(self, client_full, monkeypatch):
        import modules.traveler as tv
        seen = {}

        def fake_request(method, url, headers=None, data=None, **kw):
            seen.update(method=method, url=url, headers=headers or {}, data=data)
            return _FakeUpstream(headers={'Content-Type': 'application/json'},
                                 content=b'{"code":200}')

        monkeypatch.setattr(tv, 'ensure_svc', lambda: (True, False, 'running'))
        monkeypatch.setattr(tv.requests, 'request', fake_request)
        resp = client_full.post('/api/traveler/tickets',
                                data='{"title":"x"}',
                                content_type='application/json')
        assert resp.status_code == 200
        assert seen['method'] == 'POST'
        assert seen['url'] == 'http://127.0.0.1:8091/api/traveler/tickets'
        assert seen['data'] == b'{"title":"x"}'
        assert seen['headers'].get('Content-Type') == 'application/json'
        assert resp.headers['Content-Type'].startswith('application/json')

    def test_sse_streamed_not_buffered(self, client_full, monkeypatch):
        """D2：text/event-stream 必须流式透传（is_streamed，不整读）。"""
        import modules.traveler as tv
        chunks = [b'data: {"a":1}\n\n', b'data: {"a":2}\n\n']

        def fake_request(*a, **kw):
            return _FakeUpstream(headers={'Content-Type': 'text/event-stream'},
                                 chunks=chunks)

        monkeypatch.setattr(tv, 'ensure_svc', lambda: (True, False, 'running'))
        monkeypatch.setattr(tv.requests, 'request', fake_request)
        resp = client_full.get('/traveler/stream/T007')
        assert resp.status_code == 200
        assert 'text/event-stream' in resp.headers['Content-Type']
        assert resp.is_streamed
        body = b''.join(resp.response)
        assert body == b''.join(chunks)

    def test_api_unreachable_returns_502_json(self, client_full, monkeypatch):
        """API 路由不触发拉起；连接失败 → 502 JSON（fetch 侧兜底）。"""
        import modules.traveler as tv
        import requests as _rq

        def boom(*a, **kw):
            raise _rq.RequestException('refused')

        monkeypatch.setattr(tv.requests, 'request', boom)
        resp = client_full.get('/api/traveler/chats')
        assert resp.status_code == 502
        assert resp.get_json()['code'] == 502

    def test_page_svc_down_returns_fallback_html(self, client_full, monkeypatch):
        """页面路由 svc 不可达 → 200 兜底 HTML（壳端判 <html 出兜底卡）。"""
        import modules.traveler as tv
        monkeypatch.setattr(tv, 'ensure_svc', lambda: (False, False, 'autostart disabled'))
        resp = client_full.get('/traveler?tab=run')
        assert resp.status_code == 200
        assert b'<html' in resp.data

    def test_svc_hint_stays_local(self, client_full, monkeypatch):
        """/api/traveler/svc_hint 保留本地实现（不透传、不拉起）。"""
        import modules.traveler as tv

        def fail(*a, **kw):
            raise AssertionError('svc_hint 不应转发上游')

        monkeypatch.setattr(tv.requests, 'request', fail)
        resp = client_full.get('/api/traveler/svc_hint')
        assert resp.status_code == 200
        assert resp.get_json()['code'] == 200


class TestShellNavSource:
    """R1.4/R1.5/R1.6/R1.8：shell-nav.js 源级检查（静态文件可取）。"""

    def get_nav_js(self, client_full):
        resp = client_full.get('/static/js/shell-nav.js')
        assert resp.status_code == 200
        return resp.get_data(as_text=True)

    def test_uses_frag_param(self, client_full):
        js = self.get_nav_js(client_full)
        assert 'frag=1' in js

    def test_pushes_shell_page_urls(self, client_full):
        """/shell?page= 是唯一真相：不许 pushState 裸路径（Q3）。"""
        js = self.get_nav_js(client_full)
        assert "'/shell?page=' + encodeURIComponent" in js
        # 所有导航性 pushState 都经 shellUrlFor 封装（无裸路径字面量）
        assert "pushState(null, '', shellUrlFor(url))" in js

    def test_handles_popstate_and_restore(self, client_full):
        js = self.get_nav_js(client_full)
        assert "addEventListener('popstate'" in js
        assert 'sessionStorage' in js and 'scrollTop' in js
        assert "'/traveler?tab=run'" in js  # Q7：mode=ops 映射

    def test_captures_page_errors(self, client_full):
        """R1.8：window error / unhandledrejection 都被捕获。"""
        js = self.get_nav_js(client_full)
        assert "addEventListener('error'" in js
        assert "addEventListener('unhandledrejection'" in js
