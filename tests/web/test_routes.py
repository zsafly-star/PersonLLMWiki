"""页面层路由骨架测试（v1.3.0 R1.5 基线，P2/P3 扩充三段分治与随工单页）。

覆盖：根/旧路由 302（A4/A7）、页面可达、侧栏 4/4 分治（A3）、shell 三段与 iframe（A1/A2/A5）、scheduler API 归属（A6）。
"""
import re

import pytest

WIKI_NAV = ['/wiki', '/memory', '/article', '/picture']
# v1.4.2 R3.1 移除侧栏「工单」项，作业组仅 待办/自动化/共享中心 3 项
OPS_NAV = ['/todo', '/automation', '/shared']


def _sidebar_links(html):
    """提取侧栏分组容器内的 item-menu 链接（顺序即渲染顺序）。"""
    return re.findall(r'<a href="([^"]+)" data-nav class="item-menu', html)


def _has_setting(html):
    return 'aside-item item-setting' in html


class TestRootAndLegacy:
    def test_root_redirects_to_shell(self, client_full):
        """A4：/ 仍 302 到 /shell（302 已自 home_bp 迁入 app 层）。"""
        resp = client_full.get('/')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/shell')

    def test_plan_redirects_to_todo(self, client_full):
        """A7：/plan 仍 302 到 /todo（plan 兼容壳）。"""
        resp = client_full.get('/plan')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/todo')

    def test_home_redirects_to_wiki(self, client_full):
        """A4：/home 302 到 /wiki（原工作台退役，外部书签兼容）。"""
        resp = client_full.get('/home')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/wiki')


class TestPageRoutesReachable:
    @pytest.mark.parametrize('path', [
        '/shell', '/todo', '/automation', '/shared',
        '/settings', '/wiki', '/memory', '/article', '/picture',
    ])
    def test_page_renders_200(self, client_full, path):
        resp = client_full.get(path)
        assert resp.status_code == 200, f'{path} 应 200，实际 {resp.status_code}'
        assert b'<!DOCTYPE html>' in resp.data or b'<!doctype html>' in resp.data

    @pytest.mark.parametrize('mode', ['wiki', 'dsh', 'ops'])
    def test_shell_mode_deep_link_200(self, client_full, mode):
        """A2：/shell?mode= 深链均 200（mask 由 JS 渲染，服务端只出壳）。"""
        resp = client_full.get(f'/shell?mode={mode}')
        assert resp.status_code == 200


class TestTravelerForward:
    """v1.5.0 P1 R1.4：随工单已独立为 traveler-svc，PLW 侧只做转发。"""

    def test_traveler_302_when_svc_alive(self, client_full, monkeypatch):
        """服务可达 → 302 保路径+query 转发到 TRAVELER_SVC_URL。"""
        import modules.traveler as tv
        monkeypatch.setattr(tv, 'ensure_svc', lambda: (True, False, 'already running'))
        resp = client_full.get('/traveler?tab=run&ticket=T001')
        assert resp.status_code == 302
        assert resp.headers['Location'] == 'http://127.0.0.1:8091/traveler?tab=run&ticket=T001'

    def test_traveler_302_keeps_sub_path(self, client_full, monkeypatch):
        import modules.traveler as tv
        monkeypatch.setattr(tv, 'ensure_svc', lambda: (True, False, 'already running'))
        resp = client_full.get('/traveler/ticket/T001/print')
        assert resp.status_code == 302
        assert resp.headers['Location'] == 'http://127.0.0.1:8091/traveler/ticket/T001/print'

    def test_traveler_fallback_page_when_svc_down(self, client_full, monkeypatch):
        """服务不可达 → 200 提示页（含 reason 与起服务命令），不再渲染旧工作台。"""
        import modules.traveler as tv
        monkeypatch.setattr(tv, 'ensure_svc',
                            lambda: (False, False, 'autostart disabled'))
        resp = client_full.get('/traveler')
        assert resp.status_code == 200
        assert b'<!DOCTYPE html>' in resp.data
        assert 'traveler-svc' in resp.get_data(as_text=True)
        assert 'autostart disabled' in resp.get_data(as_text=True)

    def test_ops_status_302(self, client_full):
        """ops API 直接 302（fetch 自动跟随；不可达时进 catch 隐藏徽章）。"""
        resp = client_full.get('/api/ops/status')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/api/ops/status')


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
        from modules.automation import automation_bp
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
    """A3：侧栏随段分治（D13）正反两向——"必不含"那一半才是真判据。"""

    @pytest.mark.parametrize('path', ['/wiki', '/memory', '/article', '/picture'])
    def test_wiki_pages_show_wiki_group_only(self, client_full, path):
        html = client_full.get(path).get_data(as_text=True)
        assert _sidebar_links(html) == WIKI_NAV, f'{path} 侧栏应只有知识组 4 项'
        assert _has_setting(html), f'{path} 设置项应常显'

    @pytest.mark.parametrize('path', ['/todo', '/automation', '/shared'])
    def test_ops_pages_show_ops_group_only(self, client_full, path):
        html = client_full.get(path).get_data(as_text=True)
        assert _sidebar_links(html) == OPS_NAV, f'{path} 侧栏应只有作业组 3 项'
        assert _has_setting(html), f'{path} 设置项应常显'

    def test_settings_from_ops_keeps_ops_group(self, client_full):
        """A3 明细：作业段点设置（?from=ops）→ 仍渲染作业组 3 项。"""
        html = client_full.get('/settings?from=ops').get_data(as_text=True)
        assert _sidebar_links(html) == OPS_NAV
        assert not set(WIKI_NAV) & set(_sidebar_links(html))

    def test_settings_without_from_falls_back_wiki(self, client_full):
        """直接访问 /settings（无 from）→ 回落 wiki 组。"""
        html = client_full.get('/settings').get_data(as_text=True)
        assert _sidebar_links(html) == WIKI_NAV

    def test_sidebar_has_no_group_title(self, client_full):
        """D13：不出现分组标题文字。"""
        html = client_full.get('/wiki').get_data(as_text=True)
        for word in ['知识组', '效率组', '作业组', '工作组']:
            assert word not in html


class TestShellThreeSegments:
    """A1/A2/A5 的可测部分：shell 三段结构 + iframe 入口。"""

    def test_shell_has_three_segments(self, client_full):
        html = client_full.get('/shell').get_data(as_text=True)
        assert 'id="seg-wiki"' in html and 'Wiki</button>' in html
        assert 'id="seg-dsh"' in html and 'DSH</button>' in html
        assert 'id="seg-ops"' in html and '作业</button>' in html

    def test_shell_iframes(self, client_full):
        """A5：iframe-wiki 指向字面 /wiki（不含 /shell）；ops 懒加载 src=/traveler。"""
        html = client_full.get('/shell').get_data(as_text=True)
        assert 'id="iframe-wiki" src="/wiki"' in html
        assert 'id="iframe-ops"' in html and 'data-src="/traveler"' in html
        assert 'src="/shell"' not in html

    def test_shell_loads_external_js(self, client_full):
        """R2.3：内联 IIFE 外置，壳层只引 shell.js。"""
        html = client_full.get('/shell').get_data(as_text=True)
        assert 'js/shell.js' in html
        assert 'window.__shellToggleMode' not in html  # 已移入外置文件
