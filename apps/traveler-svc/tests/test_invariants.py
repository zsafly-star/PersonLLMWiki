"""收口前不变量测试（v1.5.0 P3 · R3.5/D22/A14）。

纯函数直测 invariants.all_invariants + verdicts.apply_verdict 的收口拦截，
另有一条经 MCP traveler_verdict 的端到端（同码 INVARIANT_VIOLATED）。
A14 三用例照 §13.5：删专检签 / 同角色检验 / 真独立角色。
"""
import pytest

from settings import Config
from domain import store
from domain import verdicts
from domain import invariants
from domain.stage import stage
from runtime import session_driver

ROUTE = {
    'route': 'ic', 'version': 3, 'title': '独立检验',
    'workspace_required': False,
    'steps': [
        {'id': '制作', 'type': '制作', 'role': 'developer',
         'on': {'pass': '专检', 'fail': 'pause'}},
        {'id': '专检', 'type': '检验', 'role': 'inspector',
         'on': {'pass': '收口', 'fail': '制作'}},
        {'id': '收口', 'type': '收口', 'role': 'system',
         'on': {'pass': 'done', 'fail': '专检'}},
    ],
}


def _sig(step, role, verdict='pass', at='2026-01-02T10:00:00', kind='sign', **extra):
    s = {'step': step, 'role': role, 'kind': kind, 'at': at, 'by': role,
         'dur': None, 'chat': 'cs_%s' % step, 'verdict': verdict,
         'evidence': ['e#L1'], 'note': '', 'reason': ''}
    s.update(extra)
    return s


def _ticket(signs, current_step='收口', transitions=None, attention=None):
    return {
        'id': 'T001', 'status': 'confirmed', 'current_step': current_step,
        'created_at': '2026-01-01T00:00:00',
        'signatures': signs,
        'transitions': transitions if transitions is not None else [
            {'tid': 't1', 'from_step': '制作', 'to_step': '专检', 'verdict': 'pass',
             'by': 'developer', 'chat': 'cs_制作', 'at': '2026-01-02T10:00:00'},
            {'tid': 't2', 'from_step': '专检', 'to_step': '收口', 'verdict': 'pass',
             'by': 'inspector', 'chat': 'cs_专检', 'at': '2026-01-02T11:00:00'},
        ],
        'attention': attention or [],
        'assignment': {}, 'last_report': None, 'delivery_failed': {},
    }


def _ok_signs(check_role='inspector'):
    return [_sig('制作', 'developer'),
            _sig('专检', check_role, at='2026-01-02T11:00:00')]


# ─── A14 三用例（§13.5 原样造） ───────────────────────────────


class TestIndependentCheck:
    def test_close_without_check_sign_rejected(self):
        """A14①：删专检签 → 收口被拒（independent_check），不写 verified。"""
        t = _ticket([_sig('制作', 'developer')])
        with pytest.raises(verdicts.InvariantViolated) as ei:
            verdicts.apply_verdict(t, '收口', 'pass', [], 'ok', 'cs_收口',
                                   ROUTE, 'system')
        assert ei.value.code == 'independent_check'
        assert t['status'] == 'confirmed'          # 不写 verified
        assert not t.get('finished_at')
        assert stage(t)[0] == 'person_blocked'     # attention → 停在阻塞
        att = [a for a in t['attention'] if a.get('kind') == 'invariant']
        assert att and att[0]['code'] == 'independent_check'
        assert t['last_report']['report'] == 'failed'

    def test_close_with_same_role_check_rejected(self):
        """A14②：同角色检验（专检也用 developer 签）→ 收口被拒。"""
        t = _ticket(_ok_signs(check_role='developer'))
        with pytest.raises(verdicts.InvariantViolated) as ei:
            verdicts.apply_verdict(t, '收口', 'pass', [], 'ok', 'cs_收口',
                                   ROUTE, 'system')
        assert ei.value.code == 'independent_check'

    def test_close_with_independent_check_passes(self):
        """A14③：真独立角色（inspector 检 developer 做）→ 收口通过。"""
        t = _ticket(_ok_signs())
        applied = verdicts.apply_verdict(t, '收口', 'pass', [], 'ok', 'cs_收口',
                                         ROUTE, 'system')
        assert applied['action'] == 'done'
        assert t['status'] == 'verified'
        assert t['last_report']['report'] == 'ready'

    def test_route_without_make_step_exempt(self):
        """无制作工序的路线（如 patrol）豁免独立检验检查。"""
        patrol = {'route': 'p', 'steps': [
            {'id': '巡检', 'type': '自检', 'role': 'ops',
             'on': {'pass': 'done', 'fail': 'pause'}}]}
        t = _ticket([_sig('巡检', 'ops')], current_step='巡检', transitions=[])
        applied = verdicts.apply_verdict(t, '巡检', 'pass', [], 'ok', 'cs_x',
                                         patrol, 'ops')
        assert applied['action'] == 'done'


# ─── 另外三条不变量各一例 ─────────────────────────────────────


class TestOtherInvariants:
    def test_verdict_per_step_empty_verdict_rejected(self):
        t = _ticket(_ok_signs() + [_sig('自检', 'developer', verdict='')])
        v = invariants.check_verdict_per_step(t)
        assert v and v['code'] == 'verdict_per_step'
        assert '自检' in v['detail']

    def test_human_gate_unresolved_need_human_rejected(self):
        # 历史 need_human 签无对应已解决 attention → 违例
        t = _ticket(_ok_signs() + [_sig('制作', 'developer', kind='need_human',
                                        verdict='need_human')])
        v = invariants.check_human_gate(t)
        assert v and v['code'] == 'human_gate'
        # 有已解决 attention → 通过
        t['attention'] = [{'id': 'a1', 'step': '制作', 'kind': '',
                           'question': 'q', 'options': [], 'asked_by': 'cs_x',
                           'asked_at': '2026-01-02T09:00:00',
                           'resolved_by': 'manual',
                           'resolved_at': '2026-01-02T09:30:00'}]
        assert invariants.check_human_gate(t) is None

    def test_traceable_current_step_mismatch_rejected(self):
        t = _ticket(_ok_signs(), current_step='制作')  # 与 transitions 推导不符
        v = invariants.check_traceable(t, ROUTE)
        assert v and v['code'] == 'traceable'


# ─── 拦截行为细节（幂等/恢复） ────────────────────────────────


class TestInterceptBehavior:
    def test_invariant_attention_idempotent(self):
        t = _ticket([_sig('制作', 'developer')])
        a1 = verdicts.append_invariant_attention(t, 'independent_check', 'd1')
        a2 = verdicts.append_invariant_attention(t, 'independent_check', 'd2')
        assert a1 is a2
        assert len([a for a in t['attention']
                    if a.get('kind') == 'invariant']) == 1

    def test_close_after_manual_fix_resolves_attention(self):
        """违例 → 人工补签后再次收口通过 → invariant attention 被解决。"""
        t = _ticket([_sig('制作', 'developer')])
        with pytest.raises(verdicts.InvariantViolated):
            verdicts.apply_verdict(t, '收口', 'pass', [], 'ok', 'cs1', ROUTE, 'system')
        # 人工补一道独立检验签（修复）
        t['signatures'].append(_sig('专检', 'inspector', at='2026-01-03T10:00:00'))
        verdicts.apply_verdict(t, '收口', 'pass', [], 'ok', 'cs2', ROUTE, 'system')
        assert t['status'] == 'verified'
        assert all(a.get('resolved_at') for a in t['attention'])


# ─── MCP traveler_verdict 端到端（同码拦截） ──────────────────


class TestMcpVerdictIntercept:
    def _setup(self, app_full, client_full):
        import os
        import yaml
        roles = os.path.join(Config.TRAVELER_PATH, 'roles')
        os.makedirs(roles, exist_ok=True)
        for rid in ('developer', 'inspector', 'system'):
            with open(os.path.join(roles, rid + '.yaml'), 'w',
                      encoding='utf-8') as f:
                yaml.safe_dump({'id': rid, 'name': rid, 'prompt': '规范-%s' % rid,
                                'can_read': [], 'can_write': [], 'forbidden': [],
                                'skills_allowed': []},
                               f, allow_unicode=True, sort_keys=False)
        d = os.path.join(Config.TRAVELER_PATH, 'routes')
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, 'ic.yaml'), 'w', encoding='utf-8') as f:
            yaml.safe_dump(ROUTE, f, allow_unicode=True, sort_keys=False)
        resp = client_full.post('/api/traveler/demands', json={'title': 'ic 需求'})
        assert resp.get_json()['code'] == 200, resp.get_json()
        dem = resp.get_json()['data']
        resp = client_full.post('/api/traveler/tickets', json={
            'demand_id': dem['id'], 'route': 'ic'})
        assert resp.get_json()['code'] == 200, resp.get_json()
        tid = resp.get_json()['data']['id']
        with app_full.app_context():
            t = store.load_ticket(tid)
            t['signatures'] = _ok_signs(check_role='developer')  # 同角色检验
            t['current_step'] = '收口'
            t['assignment'] = {   # 模拟派发链中（loop 起步已写 assignment）
                'id': 'as_iv', 'chat_id': '', 'state': 'running',
                'started_at': '2026-01-04T00:00:00',
                'ended_at': '', 'end_reason': '',
            }
            store.save_ticket(t)
            chat = session_driver.create_chat(tid, step='收口', role_id='system')
            cid = chat['id']
        return tid, cid

    def test_tool_verdict_returns_invariant_violated(self, app_full, client_full):
        from mcp_server import tools as mcp_tools

        tid, cid = self._setup(app_full, client_full)
        with app_full.app_context():
            with pytest.raises(mcp_tools.ToolError) as ei:
                mcp_tools.tool_verdict({'ticket_id': tid, 'step': '收口',
                                        'verdict': 'pass', 'summary': 'ok',
                                        'chat_id': cid})
            assert ei.value.code == 'INVARIANT_VIOLATED'
            assert 'independent_check' in ei.value.message
            # 落盘：attention + assignment 收口 + chat 标记
            t = store.load_ticket(tid)
            assert t['status'] == 'confirmed'
            assert t['assignment']['state'] == 'ended'
            att = [a for a in t['attention'] if a.get('kind') == 'invariant']
            assert att and att[0]['code'] == 'independent_check'
            assert stage(t)[0] == 'person_blocked'
            c = session_driver.get_chat(cid)
            assert c['status'] == 'done'
            assert c['verdict'] == 'fail'
            assert c['code'] == 'INVARIANT_VIOLATED:independent_check'
