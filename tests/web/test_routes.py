"""页面层路由骨架测试（v1.3.0 R1.5 基线，P2/P3 扩充三段分治与随工单页）。

覆盖：根/旧路由 302（A4/A7）、页面可达、侧栏 4/4 分治（A3）、shell 三段与 iframe（A1/A2/A5）、scheduler API 归属（A6）。

v1.7.0 R5b：/article /picture /wiki /todo /automation /settings 已 302 到 /app/*，
页面可达/侧栏断言改判为 302 + Location（保强度，见 task/v1.7.0.md §19.3）。
"""
import re

import pytest

WIKI_NAV = ['/wiki', '/memory', '/article', '/picture']
# v1.4.2 R3.1 移除侧栏「工单」项，作业组仅 待办/自动化/共享中心 3 项
OPS_NAV = ['/todo', '/automation', '/shared']

# v1.7.0 R5b+R5c-1：7 个已覆盖页下线，302 → SPA 对应路由（/automation 映射 /app/scheduler）
DOWNLINE = {
    '/article': '/app/article',
    '/picture': '/app/picture',
    '/wiki': '/app/wiki',
    '/memory': '/app/wiki',
    '/todo': '/app/todo',
    '/automation': '/app/scheduler',
    '/settings': '/app/settings',
}


def _sidebar_links(html):
    """提取侧栏分组容器内的 item-menu 链接（顺序即渲染顺序）。"""
    return re.findall(r'<a href="([^"]+)" data-nav class="item-menu', html)


def _has_setting(html):
    return 'aside-item item-setting' in html


class TestRootAndLegacy:
    def test_root_redirects_to_app(self, client_full):
        """A2：/ 302 到 /app（R5b 入口统一进 SPA）。"""
        resp = client_full.get('/')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/app')

    def test_plan_redirects_to_todo(self, client_full):
        """A2：/plan 302 到 /app/todo（R5b 改目标）。"""
        resp = client_full.get('/plan')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/app/todo')

    def test_home_redirects_to_wiki(self, client_full):
        """A2：/home 302 到 /app/wiki（R5b 改目标）。"""
        resp = client_full.get('/home')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/app/wiki')


class TestPageRoutesReachable:
    @pytest.mark.parametrize('path', ['/shell', '/shared'])
    def test_page_renders_200(self, client_full, path):
        """v1.7.0 R5c-1：仅保留页（/shell /shared）仍 200。"""
        resp = client_full.get(path)
        assert resp.status_code == 200, f'{path} 应 200，实际 {resp.status_code}'
        assert b'<!DOCTYPE html>' in resp.data or b'<!doctype html>' in resp.data

    @pytest.mark.parametrize('path', list(DOWNLINE))
    def test_downline_page_redirects_to_app(self, client_full, path):
        """v1.7.0 R5b：已覆盖页 302 到 SPA 对应路由，Location 正确。"""
        resp = client_full.get(path)
        assert resp.status_code == 302, f'{path} 应 302，实际 {resp.status_code}'
        assert resp.headers['Location'].endswith(DOWNLINE[path]), \
            f'{path} 应跳 {DOWNLINE[path]}，实际 {resp.headers["Location"]}'

    @pytest.mark.parametrize('mode', ['wiki', 'dsh', 'ops'])
    def test_shell_mode_deep_link_200(self, client_full, mode):
        """A2：/shell?mode= 深链均 200（mask 由 JS 渲染，服务端只出壳）。"""
        resp = client_full.get(f'/shell?mode={mode}')
        assert resp.status_code == 200


class _FakeUpstream:
    """假上游响应（配合 monkeypatch domains.shell.traveler.requests.request）。"""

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


class TestTravelerForward:
    """v1.6.0 P1 R1.1：302 → 同源服务端代理（fetch/壳不再跨源）。"""

    def test_traveler_run_redirects_to_app_run(self, client_full):
        """R5e：/traveler?tab=run&ticket=T001 → 302 /app/run?ticket=T001（ticket 透传）。"""
        resp = client_full.get('/traveler?tab=run&ticket=T001')
        assert resp.status_code == 302
        assert resp.headers['Location'] == '/app/run?ticket=T001'

    def test_traveler_proxy_keeps_sub_path(self, client_full, monkeypatch):
        import domains.shell.traveler as tv
        seen = {}

        def fake_request(method, url, **kw):
            seen['url'] = url
            return _FakeUpstream()

        monkeypatch.setattr(tv, 'ensure_svc', lambda: (True, False, 'already running'))
        monkeypatch.setattr(tv.requests, 'request', fake_request)
        resp = client_full.get('/traveler/ticket/T001/print')
        assert resp.status_code == 200
        assert seen['url'] == 'http://127.0.0.1:8091/traveler/ticket/T001/print'

    def test_traveler_static_strips_traveler_prefix(self, client_full, monkeypatch):
        """/traveler/static/X → 上游 /static/X（svc 真实路径）。"""
        import domains.shell.traveler as tv
        seen = {}

        def fake_request(method, url, **kw):
            seen['url'] = url
            return _FakeUpstream(content=b'body{}')

        monkeypatch.setattr(tv.requests, 'request', fake_request)
        resp = client_full.get('/traveler/static/css/app.css')
        assert resp.status_code == 200
        assert seen['url'] == 'http://127.0.0.1:8091/static/css/app.css'
        assert b'body{}' in resp.data

    def test_traveler_pool_fallback_page_when_svc_down(self, client_full, monkeypatch):
        """R5e：pool（legacy island #2）仍走代理，svc 不可达 → 200 提示页。"""
        import domains.shell.traveler as tv
        monkeypatch.setattr(tv, 'ensure_svc',
                            lambda: (False, False, 'autostart disabled'))
        resp = client_full.get('/traveler?tab=pool')
        assert resp.status_code == 200
        assert b'<!DOCTYPE html>' in resp.data
        assert 'traveler-svc' in resp.get_data(as_text=True)
        assert 'autostart disabled' in resp.get_data(as_text=True)

    def test_ops_status_proxied_not_redirected(self, client_full, monkeypatch):
        """ops API 走代理（不触发拉起）；上游断连 → 502 JSON。"""
        import domains.shell.traveler as tv
        monkeypatch.setattr(tv.requests, 'request',
                            lambda *a, **kw: _FakeUpstream(
                                headers={'Content-Type': 'application/json'},
                                content=b'{"code":200}'))
        resp = client_full.get('/api/ops/status')
        assert resp.status_code == 200
        assert resp.headers['Content-Type'].startswith('application/json')
        assert b'"code":200' in resp.data

        import requests as _rq
        def boom(*a, **kw):
            raise _rq.RequestException('connection refused')
        monkeypatch.setattr(tv.requests, 'request', boom)
        resp2 = client_full.get('/api/ops/status')
        assert resp2.status_code == 502
        assert resp2.get_json()['code'] == 502


class TestTravelerRedirect:
    """R5e 302 切流（§22.2 / 裁决 §22.0.1）：旧地址 302 → SPA，pool/打印/静态/API 保留。"""

    @pytest.mark.parametrize('path,location', [
        ('/traveler', '/app/run'),                       # Q1(a)：无 tab 默认落地 run
        ('/traveler?tab=run', '/app/run'),
        ('/traveler?tab=run&ticket=T001', '/app/run?ticket=T001'),
        ('/traveler?tab=roles', '/app/roles'),
        ('/traveler?tab=chats', '/app/chats'),
        ('/traveler?tab=routes', '/app/routes'),
        ('/traveler/routes', '/app/routes'),             # Q3 快捷路径（消双重 302）
        ('/traveler/roles', '/app/roles'),               # Q3 快捷路径
        ('/traveler/ticket/T001', '/app/run?ticket=T001'),
        ('/traveler/chat/csX', '/app/chat/csX'),
    ])
    def test_redirects_to_app(self, client_full, path, location):
        resp = client_full.get(path)
        assert resp.status_code == 302
        assert resp.headers['Location'] == location

    @pytest.mark.parametrize('path', [
        '/traveler?tab=pool',                            # legacy island #2 保留
        '/traveler?tab=unknown',                         # 未知 tab 透传（不误伤）
        '/traveler/ticket/T001/print',                   # 工单打印保留
        '/traveler/card/C001/print',                     # 卡死打印保留
        '/traveler/unknown/path',                        # 未知路径透传
    ])
    def test_keeps_passthrough(self, client_full, monkeypatch, path):
        import domains.shell.traveler as tv
        seen = {}

        def fake_request(method, url, **kw):
            seen['url'] = url
            return _FakeUpstream(content=b'ok')

        monkeypatch.setattr(tv, 'ensure_svc', lambda: (True, False, 'already running'))
        monkeypatch.setattr(tv.requests, 'request', fake_request)
        resp = client_full.get(path)
        assert resp.status_code == 200
        assert seen['url'].endswith(path)

    def test_env_switch_disables_redirect(self, client_full, monkeypatch):
        """A10：TRAVELER_LEGACY_REDIRECT=0 时整体关闭，回到透传。"""
        import domains.shell.traveler as tv
        monkeypatch.setenv('TRAVELER_LEGACY_REDIRECT', '0')
        seen = {}

        def fake_request(method, url, **kw):
            seen['url'] = url
            return _FakeUpstream(content=b'ok')

        monkeypatch.setattr(tv, 'ensure_svc', lambda: (True, False, 'already running'))
        monkeypatch.setattr(tv.requests, 'request', fake_request)
        resp = client_full.get('/traveler?tab=run')
        assert resp.status_code == 200
        assert seen['url'].endswith('/traveler?tab=run')


class TestSchedulerApiOwnership:
    """A6：/api/scheduler/* 路径不变，但归属 automation_bp。"""

    def test_status_200(self, client_full):
        resp = client_full.get('/api/scheduler/status')
        assert resp.status_code == 200
        assert resp.get_json()['code'] == 200

    def test_trigger_unknown_job_returns_400_in_body(self, client_full):
        # trigger 端点 HTTP 恒 200（code 在 body）；无效任务 ID → body code=400
        resp = client_full.post('/api/scheduler/trigger/auto_abc')
        assert resp.status_code == 200
        assert resp.get_json()['code'] == 400

    def test_endpoints_owned_by_automation_bp(self, app_full):
        from domains.ops.automation import automation_bp
        endpoints = {
            rule.rule: rule.endpoint
            for rule in app_full.url_map.iter_rules()
            if rule.rule.startswith('/api/scheduler/')
        }
        assert set(endpoints) == {
            '/api/scheduler/status',
            '/api/scheduler/trigger/<job_id>',
        }
        for endpoint in endpoints.values():
            assert endpoint.startswith(f'{automation_bp.name}.')


class TestSidebarGroups:
    """A3：侧栏随段分治（D13）正反两向——"必不含"那一半才是真判据。

    v1.7.0 R5c-1：/memory 也已 302 到 /app/wiki，知识组侧栏不再有任何渲染页；
    仍渲染侧栏的保留页只剩 /shared（作业组）。
    因此已下线页只断言 302 + Location，保留页才断言侧栏内容。
    """

    @pytest.mark.parametrize('path', ['/wiki', '/memory', '/article', '/picture'])
    def test_wiki_pages_show_wiki_group_only(self, client_full, path):
        resp = client_full.get(path)
        if path in DOWNLINE:
            assert resp.status_code == 302, f'{path} 应 302'
            assert resp.headers['Location'].endswith(DOWNLINE[path])
            return
        html = resp.get_data(as_text=True)
        assert _sidebar_links(html) == WIKI_NAV, f'{path} 侧栏应只有知识组 4 项'
        assert _has_setting(html), f'{path} 设置项应常显'

    @pytest.mark.parametrize('path', ['/todo', '/automation', '/shared'])
    def test_ops_pages_show_ops_group_only(self, client_full, path):
        resp = client_full.get(path)
        if path in DOWNLINE:
            assert resp.status_code == 302, f'{path} 应 302'
            assert resp.headers['Location'].endswith(DOWNLINE[path])
            return
        html = resp.get_data(as_text=True)
        assert _sidebar_links(html) == OPS_NAV, f'{path} 侧栏应只有作业组 3 项'
        assert _has_setting(html), f'{path} 设置项应常显'

    def test_settings_from_ops_keeps_ops_group(self, client_full):
        """v1.7.0 R5b：/settings 已下线（页面已下线），?from=ops 仍 302 到 /app/settings。"""
        resp = client_full.get('/settings?from=ops')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/app/settings')

    def test_settings_without_from_falls_back_wiki(self, client_full):
        """v1.7.0 R5b：/settings 已下线（页面已下线），无 from 仍 302 到 /app/settings。"""
        resp = client_full.get('/settings')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/app/settings')

    def test_sidebar_has_no_group_title(self, client_full):
        """D13：不出现分组标题文字。"""
        html = client_full.get('/shared').get_data(as_text=True)
        for word in ['知识组', '效率组', '作业组', '工作组']:
            assert word not in html


class TestShellLayout:
    """v1.6.0 P1：壳 = 左栏 + #pane 片段注入（三段 iframe 退役）。"""

    def test_shell_has_two_segments(self, client_full):
        html = client_full.get('/shell').get_data(as_text=True)
        assert 'id="seg-wiki"' in html and 'Wiki</button>' in html
        assert 'id="seg-dsh"' in html and 'DSH</button>' in html
        # Q6：作业段移除，不留空分支
        assert 'id="seg-ops"' not in html
        assert 'data-mode="ops"' not in html

    def test_shell_pane_and_no_wiki_ops_iframes(self, client_full):
        """#pane/#pane-inner 注入点在；iframe-wiki/iframe-ops 已删；iframe-dsh 保留。"""
        html = client_full.get('/shell').get_data(as_text=True)
        assert 'id="pane"' in html and 'id="pane-inner"' in html
        assert 'id="iframe-wiki"' not in html
        assert 'id="iframe-ops"' not in html
        assert 'id="iframe-dsh"' in html
        assert 'src="/shell"' not in html

    def test_shell_rail_structure(self, client_full):
        """左栏：6 入口 + 项目区（分组/平铺）+ 底部 设置 / 在 DSH 中打开。"""
        html = client_full.get('/shell').get_data(as_text=True)
        assert 'class="rail"' in html
        for entry in ('data-page="/article"', 'data-page="/picture"',
                      'data-page="/wiki"', 'data-page="/traveler?tab=roles"',
                      'data-page="/todo"', 'data-page="/automation"',
                      'data-page="/settings"'):
            assert entry in html, f'缺少入口 {entry}'
        assert 'id="proj-list"' in html and 'id="proj-add"' in html
        assert 'data-view="group"' in html and 'data-view="flat"' in html
        assert '在 DSH 中打开' in html

    def test_shell_loads_external_js(self, client_full):
        """R2.3：内联 IIFE 外置；v1.6.0 再加 shell-nav.js；绝不引 index.js（document.write）。"""
        html = client_full.get('/shell').get_data(as_text=True)
        assert 'js/shell.js' in html
        assert 'js/shell-nav.js' in html
        assert "js/index.js" not in html
        assert 'window.__shellToggleMode' not in html  # 已移入外置文件
