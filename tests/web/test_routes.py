"""页面层路由骨架测试（v1.3.0 R1.5 基线，P2/P3 扩充三段分治；v2.1 裁撤 todo/automation/plan）。

覆盖：根/旧路由 302（A4/A7）、页面可达、侧栏分治（A3）、shell 兼容跳转（A1/A2/A5）。

v1.7.0 R5b：/article /picture /wiki /memory /settings 已 302 到 /app/*，
页面可达/侧栏断言改判为 302 + Location（保强度，见 task/v1.7.0.md §19.3）。
"""
import re

import pytest

WIKI_NAV = ['/wiki', '/memory', '/article', '/picture']
# v2.1：todo/automation 域整体裁撤，作业组仅剩 共享中心 1 项
OPS_NAV = ['/shared']

# v1.7.0 R5b+R5c-1：已覆盖页下线，302 → SPA 对应路由（v2.1 后余 5 项）
DOWNLINE = {
    '/article': '/app/article',
    '/picture': '/app/picture',
    '/wiki': '/app/wiki',
    '/memory': '/app/memory',
    '/settings': '/app/settings',
}


def test_graph_redirects_to_app_wiki(client_full):
    """v2.1：旧星链页 /graph 直跳 SPA Wiki 页（不再两跳 /wiki）。"""
    resp = client_full.get('/graph')
    assert resp.status_code in (301, 302)
    assert resp.headers['Location'].endswith('/app/wiki')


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

    def test_home_redirects_to_wiki(self, client_full):
        """A2：/home 302 到 /app/wiki（R5b 改目标）。"""
        resp = client_full.get('/home')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/app/wiki')


class TestPageRoutesReachable:
    def test_shared_page_renders_200(self, client_full):
        """v2.0：Flask 壳已退役，仅 /shared 仍 200。"""
        resp = client_full.get('/shared')
        assert resp.status_code == 200
        assert b'<!DOCTYPE html>' in resp.data or b'<!doctype html>' in resp.data

    @pytest.mark.parametrize('path,location', [('/shell', '/app'),
                                               ('/shell?mode=wiki', '/app'),
                                               ('/shell?mode=dsh', '/app')])
    def test_shell_retired_to_spa(self, client_full, path, location):
        """v2.0：桌面壳也退役——一律 302 到 SPA（一个 UI）。"""
        resp = client_full.get(path)
        assert resp.status_code == 302
        assert resp.headers['Location'] == location

    @pytest.mark.parametrize('path', list(DOWNLINE))
    def test_downline_page_redirects_to_app(self, client_full, path):
        """v1.7.0 R5b：已覆盖页 302 到 SPA 对应路由，Location 正确。"""
        resp = client_full.get(path)
        assert resp.status_code == 302, f'{path} 应 302，实际 {resp.status_code}'
        assert resp.headers['Location'].endswith(DOWNLINE[path]), \
            f'{path} 应跳 {DOWNLINE[path]}，实际 {resp.headers["Location"]}'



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

    @pytest.mark.parametrize('path', ['/shared'])
    def test_ops_pages_show_ops_group_only(self, client_full, path):
        resp = client_full.get(path)
        if path in DOWNLINE:
            assert resp.status_code == 302, f'{path} 应 302'
            assert resp.headers['Location'].endswith(DOWNLINE[path])
            return
        html = resp.get_data(as_text=True)
        assert _sidebar_links(html) == OPS_NAV, f'{path} 侧栏应只有作业组 1 项'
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


class TestSpaMerge:
    """v2.0：UI 与 PLW 合并——SPA 承接，Flask 页退役（30 号 §9）；v2.0 裁撤 traveler。"""

    def test_spa_serves_article(self, client_full):
        resp = client_full.get('/app/article')
        assert resp.status_code == 200
        assert b'id="root"' in resp.data
        assert b'/static/dist/assets/' in resp.data

    def test_spa_history_fallback_unknown_path(self, client_full):
        """SPA history fallback：未知 /app/* 路径也回 index.html（前端自行 404）。"""
        resp = client_full.get('/app/not-a-page')
        assert resp.status_code == 200
        assert b'id="root"' in resp.data

    def test_build_has_lazy_chunks(self):
        """页面必须按 import() 切块（首屏不背次级页面的代码）。"""
        import os
        dist = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))), 'apps', 'plw', 'static', 'dist', 'assets')
        names = os.listdir(dist)
        assert any(n.startswith('article-') for n in names), names
        assert any(n.startswith('settings-') for n in names), names
