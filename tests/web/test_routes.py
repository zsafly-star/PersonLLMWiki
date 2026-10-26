"""页面层路由骨架测试（v1.3.0 R1.5 / P1a 基线）。

P1a 只锁现状基线；三段分治（A1–A3）的正反判据随 P2 落地后在此扩充。
"""
import pytest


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
