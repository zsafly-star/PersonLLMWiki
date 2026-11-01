"""需求池与确认执行测试（v1.4.0 P1）。

覆盖判据：
- A2 需求两级：建需求不产生工单；确认执行才产生 confirmed 工单
- A14 迁移幂等：旧卡拆成需求+工单，连跑两次第二次无新增
- A15 on 缺 fail → 建工单时被拒（ROUTE_INCOMPLETE）
- 角色列表/保存、需求 CRUD
"""
import os

import yaml

from config import Config

ROLE_IDS = ['proposer', 'developer', 'inspector', 'system']
ROLE_NAMES = {
    'proposer': '提出方', 'developer': '开发方',
    'inspector': '专检方', 'system': '系统',
}

BUGFIX_V3_STEPS = [
    {'id': '提出', 'type': '开卡', 'role': 'proposer',
     'exit': '齐全', 'on': {'pass': '制作', 'fail': '提出', 'need_human': 'pause'}},
    {'id': '制作', 'type': '制作', 'role': 'developer', 'gate': ['pytest'],
     'on': {'pass': '自检', 'fail': '提出'}},
    {'id': '自检', 'type': '自检', 'role': 'developer',
     'on': {'pass': '专检', 'fail': '制作'}},
    {'id': '专检', 'type': '检验', 'role': 'inspector',
     'on': {'pass': '收口', 'fail': '制作', 'rework': '制作', 'need_human': 'pause'}},
    {'id': '收口', 'type': '收口', 'role': 'system',
     'on': {'pass': 'done', 'fail': '专检'}},
]


def _write_role(role_id):
    d = os.path.join(Config.TRAVELER_PATH, 'roles')
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, role_id + '.yaml'), 'w', encoding='utf-8') as f:
        yaml.safe_dump({
            'id': role_id, 'name': ROLE_NAMES[role_id],
            'prompt': '角色规范-%s' % role_id,
            'can_read': [], 'can_write': [], 'forbidden': [], 'skills_allowed': [],
        }, f, allow_unicode=True, sort_keys=False)


def _write_route(name, steps, workspace_required=True, version=3):
    d = os.path.join(Config.TRAVELER_PATH, 'routes')
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name + '.yaml'), 'w', encoding='utf-8') as f:
        yaml.safe_dump({
            'route': name, 'version': version, 'title': name,
            'workspace_required': workspace_required, 'steps': steps,
        }, f, allow_unicode=True, sort_keys=False)


def _seed_roles_and_route():
    for rid in ROLE_IDS:
        _write_role(rid)
    _write_route('bugfix', BUGFIX_V3_STEPS)


def _create_demand(client, title='修复登录超时', **kw):
    resp = client.post('/api/traveler/demands', json={'title': title, **kw})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()['data']


class TestRoles:
    def test_list_roles(self, client_full):
        _seed_roles_and_route()
        resp = client_full.get('/api/traveler/roles')
        assert resp.status_code == 200
        ids = {r['id'] for r in resp.get_json()['data']}
        assert ids == set(ROLE_IDS)

    def test_save_role(self, client_full):
        _seed_roles_and_route()
        resp = client_full.put('/api/traveler/roles/proposer',
                               json={'name': '提出方X', 'prompt': '新规范'})
        assert resp.status_code == 200
        data = resp.get_json()['data']
        assert data['name'] == '提出方X'
        assert data['prompt'] == '新规范'
        # 未传字段按默认空列表补齐
        assert data['can_read'] == []


class TestDemands:
    def test_create_demand_no_ticket(self, client_full):
        """A2 前半：建需求只产生 RQNNN，无工单、无会话。"""
        _seed_roles_and_route()
        d = _create_demand(client_full, title='README 缺安装说明')
        assert d['id'].startswith('RQ')
        assert d['status'] == 'pool'
        from common import traveler_store as store
        assert store.list_tickets() == []
        assert d['tickets'] == []

    def test_title_required(self, client_full):
        _seed_roles_and_route()
        resp = client_full.post('/api/traveler/demands', json={'title': '   '})
        assert resp.status_code == 200
        assert resp.get_json()['code'] == 400
        assert 'DEMAND_TITLE_REQUIRED' in resp.get_json()['message']

    def test_patch_demand(self, client_full):
        _seed_roles_and_route()
        d = _create_demand(client_full)
        resp = client_full.patch('/api/traveler/demands/%s' % d['id'],
                                 json={'title': '改过的标题'})
        assert resp.status_code == 200
        assert resp.get_json()['data']['title'] == '改过的标题'


class TestTicketCreate:
    def test_create_ticket_confirmed(self, client_full):
        """A2 后半：选路线确认执行 → TNNN 且 status=confirmed。"""
        _seed_roles_and_route()
        d = _create_demand(client_full)
        resp = client_full.post('/api/traveler/tickets', json={
            'demand_id': d['id'], 'route': 'bugfix', 'workspace': 'D:/repo/x'})
        assert resp.status_code == 200
        t = resp.get_json()['data']
        assert t['id'].startswith('T')
        assert t['status'] == 'confirmed'
        assert t['demand'] == d['id']
        assert t['route'] == 'bugfix'
        assert t['route_version'] == 3

        from common import traveler_store as store
        # 需求置 scheduled，且回写关联工单
        updated = store.load_demand(d['id'])
        assert updated['status'] == 'scheduled'
        assert t['id'] in updated['tickets']

    def test_workspace_required(self, client_full):
        _seed_roles_and_route()
        d = _create_demand(client_full)
        resp = client_full.post('/api/traveler/tickets', json={
            'demand_id': d['id'], 'route': 'bugfix'})  # 缺 workspace
        assert resp.status_code == 200
        assert resp.get_json()['code'] == 400
        assert 'WORKSPACE_REQUIRED' in resp.get_json()['message']

    def test_demand_not_pool(self, client_full):
        _seed_roles_and_route()
        d = _create_demand(client_full)
        client_full.post('/api/traveler/tickets', json={
            'demand_id': d['id'], 'route': 'bugfix', 'workspace': 'D:/repo/x'})
        # 同一需求再排程 → DEMAND_NOT_POOL
        resp = client_full.post('/api/traveler/tickets', json={
            'demand_id': d['id'], 'route': 'bugfix', 'workspace': 'D:/repo/x'})
        assert resp.get_json()['code'] == 400
        assert 'DEMAND_NOT_POOL' in resp.get_json()['message']

    def test_demand_reopens_after_ticket_cancelled(self, client_full):
        """存量：需求 scheduled + 工单已取消（无活跃工单）→ 重新排程应自动回退并成功。"""
        from common import traveler_store as store
        _seed_roles_and_route()
        d = _create_demand(client_full)
        t = client_full.post('/api/traveler/tickets', json={
            'demand_id': d['id'], 'route': 'bugfix', 'workspace': 'D:/repo/x'}).get_json()['data']

        # 模拟历史取消（绕过 cancel 接口，直接改工单文件）
        tk = store.load_ticket(t['id'])
        tk['status'] = 'cancelled'
        store.save_ticket(tk)
        assert store.load_demand(d['id'])['status'] == 'scheduled'

        # 无活跃工单 → 重新排程成功，不再 DEMAND_NOT_POOL
        resp = client_full.post('/api/traveler/tickets', json={
            'demand_id': d['id'], 'route': 'bugfix', 'workspace': 'D:/repo/x'})
        assert resp.get_json()['code'] == 200
        assert resp.get_json()['data']['id'] != t['id']

    def test_preview(self, client_full):
        _seed_roles_and_route()
        d = _create_demand(client_full)
        resp = client_full.post('/api/traveler/tickets/preview', json={
            'demand_id': d['id'], 'route': 'bugfix', 'workspace': 'D:/repo/x'})
        assert resp.status_code == 200
        data = resp.get_json()['data']
        assert data['route']['route'] == 'bugfix'
        assert data['sub_session_count'] == 5
        # 预览不落盘
        from common import traveler_store as store
        assert store.list_tickets() == []


class TestRouteValidation:
    def test_on_missing_fail_rejected(self, client_full):
        """A15：on 缺 fail → 建工单时被拒，不落库。"""
        for rid in ROLE_IDS:
            _write_role(rid)
        bad_steps = [
            {'id': '提出', 'type': '开卡', 'role': 'proposer',
             'on': {'pass': '制作'}},  # 缺 fail
        ]
        _write_route('bad', bad_steps)
        d = _create_demand(client_full)
        resp = client_full.post('/api/traveler/tickets', json={
            'demand_id': d['id'], 'route': 'bad', 'workspace': 'D:/x'})
        assert resp.status_code == 200
        assert resp.get_json()['code'] == 400
        assert 'ROUTE_INCOMPLETE' in resp.get_json()['message']
        from common import traveler_store as store
        assert store.list_tickets() == []


class TestMigration:
    def test_migrate_idempotent(self, client_full):
        """A14：旧卡迁移幂等，连跑两次第二次无新增。"""
        _seed_roles_and_route()
        from common import traveler_store as store
        cards_dir = os.path.join(Config.TRAVELER_PATH, 'cards')
        os.makedirs(cards_dir, exist_ok=True)
        meta = {
            'id': 'T001', 'title': '修复登录超时', 'route': 'bugfix@3',
            'status': 'active', 'current_step': '制作', 'workspace': 'D:/repo/x',
            'steps': {'提出': {'done': True, 'by': '提出方',
                               'at': '2026-10-27T09:13:02', 'evidence': 'x#L1'}},
        }
        content = ('---\n' + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False)
                   + '---\n\n正文\n')
        with open(os.path.join(cards_dir, 'T001.md'), 'w', encoding='utf-8') as f:
            f.write(content)

        r1 = store.migrate_legacy_cards()
        assert r1['created'] == 1
        assert r1['failed'] == 0

        demands = store.list_demands()
        tickets = store.list_tickets()
        assert len(demands) == 1
        assert len(tickets) == 1
        assert tickets[0]['demand'] == demands[0]['id']
        assert tickets[0]['route'] == 'bugfix'
        assert tickets[0]['signatures'][0]['step'] == '提出'

        r2 = store.migrate_legacy_cards()
        assert r2['created'] == 0
        assert r2['skipped'] == 1
