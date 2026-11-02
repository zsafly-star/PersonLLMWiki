"""计划漂移测试（v1.5.1 P1 · §11.6）。

TestRouteV5：R1.1 路线 v5 归一化与校验（D10）。
TestPropose* / TestDeviationLimit / TestZeroWrite（A1-A4 + 21 次上限 + 零写入哈希）
随 propose 交付追加。
"""
import hashlib
import os

from domain import store


def _file_sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def _mk_demand(client, title='计划漂移需求'):
    resp = client.post('/api/traveler/demands', json={'title': title})
    assert resp.get_json()['code'] == 200, resp.get_data(as_text=True)
    return resp.get_json()['data']


def _mk_ticket(client, demand_id, route='bugfix_v5', route_mode=None, ws='/tmp/ws'):
    body = {'demand_id': demand_id, 'route': route, 'workspace': ws}
    if route_mode is not None:
        body['route_mode'] = route_mode
    resp = client.post('/api/traveler/tickets', json=body)
    assert resp.get_json()['code'] == 200, resp.get_data(as_text=True)
    return resp.get_json()['data']


# ─── R1.1（D10）：路线 v5 归一化与校验 ───────────────────────

class TestRouteV5:
    def test_v3_normalized(self, seeded):
        """§11.1 断言：老路线 bugfix 归一化——plan=steps[].id、allowed=[]。"""
        rt = store.load_route('bugfix')
        assert rt['plan'] == ['提出', '制作', '自检', '专检', '收口']
        assert rt['allowed'] == []

    def test_v5_plan_allowed(self, seeded_v5):
        """§11.1 断言：bugfix_v5 的 plan 5 步、allowed 三项齐全、步骤仍带 on。"""
        rt = store.load_route('bugfix_v5')
        assert rt['version'] == 5
        assert rt['plan'] == ['提出', '制作', '自检', '专检', '收口']
        assert rt['allowed'] == ['补测', '写文档', '复查']
        for s in rt['steps']:
            assert isinstance(s.get('on'), dict), s.get('id')

    def test_validate_ok(self, seeded_v5):
        """v5 样例路线：validate_route（含 on 判据）+ validate_route_plan 全过。"""
        rt = store.load_route('bugfix_v5')
        ok, code, detail = store.validate_route(rt['route'], rt['steps'],
                                                store.role_ids())
        assert ok, (code, detail)
        ok, code, detail = store.validate_route_plan(rt['route'], rt['plan'],
                                                     rt['allowed'], rt['steps'])
        assert ok, (code, detail)

    def test_validate_rejects(self):
        steps = [{'id': 'A', 'type': '制作', 'role': 'developer',
                  'on': {'pass': 'done', 'fail': 'A'}},
                 {'id': 'B', 'type': '制作', 'role': 'developer', 'optional': True,
                  'on': {'pass': 'done', 'fail': 'A'}}]
        # plan 空 / plan 引用不存在的工序
        assert store.validate_route_plan('r', [], [], steps)[1] == 'PLAN_BAD_TARGET'
        assert store.validate_route_plan('r', ['A', 'X'], [], steps)[1] == 'PLAN_BAD_TARGET'
        # plan 里含 optional 工序
        assert store.validate_route_plan('r', ['A', 'B'], [], steps)[1] == 'PLAN_HAS_OPTIONAL'
        # allowed 引用不存在的工序 / allowed 工序未声明 optional
        assert store.validate_route_plan('r', ['A'], ['X'], steps)[1] == 'ALLOWED_NOT_OPTIONAL'
        assert store.validate_route_plan('r', ['A'], ['A'], steps)[1] == 'ALLOWED_NOT_OPTIONAL'
        # 合法：plan 非可选 + allowed 可选
        assert store.validate_route_plan('r', ['A'], ['B'], steps)[0] is True

    def test_create_ticket_v5(self, client_seeded, seeded_v5):
        """v5 路线建单通过（v5 校验挂进 _resolve_ticket_input）；缺省 fixed。"""
        d = _mk_demand(client_seeded)
        t = _mk_ticket(client_seeded, d['id'])
        assert t['route'] == 'bugfix_v5'
        assert t['route_version'] == 5
        assert t['route_mode'] == 'fixed'
        assert t['deviations'] == []
        assert t['current_step'] == '提出'

    def test_create_ticket_rejects_bad_v5(self, client_seeded, seeded_v5):
        """plan 引用不在 steps 的工序 → 建单拒绝（PLAN_BAD_TARGET，零写入）。

        体码口径（v1.5.0）：错误走 JSON envelope code，HTTP 恒 200。
        坏路线补一道检验工序，先过 validate_route 再命中 v5 校验。
        """
        import yaml as _yaml
        from settings import Config
        bad = {
            'route': 'bad_v5', 'version': 5, 'title': 'bad',
            'workspace_required': False,
            'plan': ['A', '幽灵'], 'allowed': [],
            'steps': [{'id': 'A', 'type': '制作', 'role': 'developer',
                       'on': {'pass': 'C', 'fail': 'A'}},
                      {'id': 'C', 'type': '检验', 'role': 'inspector',
                       'on': {'pass': 'done', 'fail': 'A'}}],
        }
        with open('%s/routes/bad_v5.yaml' % Config.TRAVELER_PATH, 'w',
                  encoding='utf-8') as f:
            _yaml.safe_dump(bad, f, allow_unicode=True)
        d = _mk_demand(client_seeded, title='坏路线')
        resp = client_seeded.post('/api/traveler/tickets', json={
            'demand_id': d['id'], 'route': 'bad_v5'})
        body = resp.get_json()
        assert body['code'] == 400
        assert 'PLAN_BAD_TARGET' in body['message']
        # 零写入：需求仍是 pool（没被置 scheduled）、无工单文件
        assert store.load_demand(d['id'])['status'] == 'pool'
        assert not os.path.exists(store.ticket_path('T001'))
