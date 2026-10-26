"""随工单测试（v1.3.0 P3）。

覆盖可测判据：
- A11 并发触发 → 一条 run + CLAIM_CONFLICT
- A13 打印独立模板（无侧栏/无按钮）
- A14 制作与检验同角色 → ROUTE_NO_INDEPENDENT_CHECK（建卡时拒绝）
- A15 写操作工序挂 cron → 挂任务时拒绝，不落库
- A16 /api/ops/attention
- A17 reap_interrupted 僵死收口
- validate_route patrol 豁免 / ops_status 基础
"""
import os
import threading

import yaml
import pytest

from config import Config

BUGFIX_STEPS = [
    {'id': '提出', 'type': '开卡', 'actor': '提出方', 'exit': '齐全'},
    {'id': '制作', 'type': '制作', 'actor': '开发方', 'exit': 'delivered'},
    {'id': '自检', 'type': '自检', 'actor': '开发方', 'exit': '自跑绿'},
    {'id': '专检', 'type': '检验', 'actor': '专检方', 'gate': ['独立通道'], 'on_fail': '制作'},
    {'id': '收口', 'type': '收口', 'actor': 'system', 'exit': '写 INDEX'},
]


def _write_route(name, steps, version=2):
    d = os.path.join(Config.TRAVELER_PATH, 'routes')
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name + '.yaml'), 'w', encoding='utf-8') as f:
        yaml.safe_dump(
            {'route': name, 'version': version, 'title': name, 'steps': steps},
            f, allow_unicode=True, sort_keys=False)


def _create_card(client, route='bugfix', title='测试卡', **kw):
    resp = client.post('/api/traveler/cards', json={'route': route, 'title': title, **kw})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()['data']


class TestValidateRoute:
    def test_patrol_exempt(self):
        from common import traveler_store as store
        steps = [{'id': '巡检', 'type': '巡检', 'actor': 'system'}]
        ok, code, _detail = store.validate_route('patrol', steps)
        assert ok is True
        assert code is None

    def test_same_actor_rejected(self):
        from common import traveler_store as store
        steps = [
            {'id': '制作', 'type': '制作', 'actor': '开发方'},
            {'id': '检验', 'type': '检验', 'actor': '开发方'},
        ]
        ok, code, _detail = store.validate_route('bad', steps)
        assert ok is False
        assert code == 'ROUTE_NO_INDEPENDENT_CHECK'

    def test_missing_check_rejected(self):
        from common import traveler_store as store
        steps = [{'id': '制作', 'type': '制作', 'actor': '开发方'}]
        ok, code, _detail = store.validate_route('bad', steps)
        assert ok is False
        assert code == 'ROUTE_NO_INDEPENDENT_CHECK'


class TestCreateCard:
    def test_create_ok(self, client_full):
        _write_route('bugfix', BUGFIX_STEPS)
        card = _create_card(client_full, title='修复登录超时')
        assert card['id'].startswith('T')
        assert card['route'] == 'bugfix@2'
        assert card['current_step'] == '提出'

    def test_reject_no_independent_check(self, client_full):
        """A14：制作与检验同角色，建卡时被拒。"""
        bad = [
            {'id': '制作', 'type': '制作', 'actor': '开发方'},
            {'id': '检验', 'type': '检验', 'actor': '开发方'},
        ]
        _write_route('bad', bad)
        resp = client_full.post('/api/traveler/cards', json={'route': 'bad', 'title': 'x'})
        assert resp.status_code == 200  # 项目约定：HTTP 恒 200，code 在 body
        assert resp.get_json()['code'] == 400
        assert 'ROUTE_NO_INDEPENDENT_CHECK' in resp.get_json()['message']


class TestRunConflict:
    def test_conflict_single_run(self, app_full, client_full, monkeypatch):
        """A11：对同一卡同一工序并发两次触发，只产生一条 run，另一次 CLAIM_CONFLICT。"""
        _write_route('bugfix', BUGFIX_STEPS)
        card = _create_card(client_full)
        card_id = card['id']

        release = threading.Event()

        def fake_run_headless(prompt, timeout=600, cwd=None):
            release.wait(timeout=5)
            return {'success': True, 'output': 'ok', 'error': '', 'exit_code': 0}

        monkeypatch.setattr('common.dsh_bridge.run_headless', fake_run_headless)

        r1 = client_full.post(f'/api/traveler/card/{card_id}/run', json={'step': '提出'})
        r2 = client_full.post(f'/api/traveler/card/{card_id}/run', json={'step': '提出'})

        assert r1.status_code == 200
        assert r1.get_json()['data']['run_id'] is not None
        assert r2.status_code == 200  # 项目约定：HTTP 恒 200，code 在 body
        assert r2.get_json()['code'] == 409

        with app_full.app_context():
            from modules.traveler.models import TravelerRun
            assert TravelerRun.query.count() == 1

        release.set()


class TestSchedule:
    def test_write_step_rejected(self, app_full, client_full):
        """A15：写操作工序挂 cron，挂任务时拒绝且不落库。"""
        _write_route('bugfix', BUGFIX_STEPS)
        card = _create_card(client_full)
        resp = client_full.post(
            f'/api/traveler/card/{card["id"]}/schedule',
            json={'step': '制作', 'cron_expression': '0 9 * * *'})
        assert resp.status_code == 200  # 项目约定：HTTP 恒 200，code 在 body
        assert resp.get_json()['code'] == 400
        assert '写操作工序' in resp.get_json()['message']
        with app_full.app_context():
            from modules.automation.models import AutomationTask
            assert AutomationTask.query.count() == 0

    def test_readonly_step_allowed(self, app_full, client_full):
        """只读工序（巡检）允许挂 cron。"""
        patrol = [{'id': '巡检', 'type': '巡检', 'actor': 'system'}]
        _write_route('patrol', patrol, version=1)
        card = _create_card(client_full, route='patrol')
        resp = client_full.post(
            f'/api/traveler/card/{card["id"]}/schedule',
            json={'step': '巡检', 'cron_expression': '0 9 * * *'})
        assert resp.status_code == 200
        with app_full.app_context():
            from modules.automation.models import AutomationTask
            assert AutomationTask.query.count() == 1


class TestPrint:
    def test_print_standalone(self, client_full):
        """A13：打印视图独立模板，无侧栏、无按钮。"""
        _write_route('bugfix', BUGFIX_STEPS)
        card = _create_card(client_full)
        resp = client_full.get(f'/traveler/card/{card["id"]}/print')
        assert resp.status_code == 200
        html = resp.data.decode('utf-8')
        assert 'index-aside' not in html       # 无侧栏（不 extends base.html）
        assert 'item-menu' not in html
        assert '<button' not in html            # 打印视图无按钮
        assert 'sheet' in html                  # A4 包裹


class TestOpsEndpoints:
    def test_ops_status(self, client_full):
        resp = client_full.get('/api/ops/status')
        assert resp.status_code == 200
        d = resp.get_json()['data']
        assert d['running'] == 0
        assert d['stuck'] == 0

    def test_ops_attention(self, client_full):
        """A16：作业段待处理端点可用。"""
        resp = client_full.get('/api/ops/attention')
        assert resp.status_code == 200
        assert 'items' in resp.get_json()['data']

    def test_ops_attention_includes_stuck_run(self, app_full, client_full):
        """A16：待处理队列含「卡死工单」——running 且无租约锁。"""
        _write_route('bugfix', BUGFIX_STEPS)
        card = _create_card(client_full)
        with app_full.app_context():
            from modules.traveler.models import TravelerRun
            from extensions import db
            run = TravelerRun(card_id=card['id'], step='提出', status='running')
            db.session.add(run)
            db.session.commit()

        resp = client_full.get('/api/ops/attention')
        assert resp.status_code == 200
        items = resp.get_json()['data']['items']
        stuck = [it for it in items if it['type'] == 'stuck_run']
        assert stuck, items
        assert stuck[0]['link'] == '/traveler?card=%s' % card['id']


class TestReapInterrupted:
    def test_reap(self, app_full, client_full):
        """A17：重启收口，running → interrupted + 释放租约。"""
        from common import dispatch
        _write_route('bugfix', BUGFIX_STEPS)
        card = _create_card(client_full)
        card_id = card['id']

        # 模拟遗留：领卡 + 一条 running 记录
        lock_path = dispatch._claim(card_id, '提出')
        assert lock_path is not None
        with app_full.app_context():
            from modules.traveler.models import TravelerRun
            from extensions import db
            run = TravelerRun(card_id=card_id, step='提出', status='running')
            db.session.add(run)
            db.session.commit()
            run_id = run.id

        with app_full.app_context():
            n = dispatch.reap_interrupted()
            assert n == 1
            from modules.traveler.models import TravelerRun
            assert TravelerRun.query.get(run_id).status == 'interrupted'

        # 租约已释放：锁文件不存在，可重新领卡
        assert not os.path.isfile(lock_path)
