"""离线回放测试（v1.5.1 P1 · R1.6/A6）。

两条造数：① 纯 plan（零偏离走完）；② 3 次偏离（insert 补测 / insert 写文档 /
jump 制作）。断言 tools/replay_ticket.py 的输出与 API actual_path 逐项一致
（脚本比对 100%，不是"看起来一样"）——两边同源取自 domain/plan.py（D12）。
"""
import json
import os
import subprocess
import sys

from domain import plan, store, verdicts

_SVC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _mk_adaptive_ticket(client):
    resp = client.post('/api/traveler/demands',
                       json={'title': '回放需求'})
    assert resp.get_json()['code'] == 200
    did = resp.get_json()['data']['id']
    resp = client.post('/api/traveler/tickets', json={
        'demand_id': did, 'route': 'bugfix_v5', 'workspace': '/tmp/ws',
        'route_mode': 'adaptive'})
    assert resp.get_json()['code'] == 200, resp.get_data(as_text=True)
    return resp.get_json()['data']['id']


def _apply(tid, step, role, verdict='pass'):
    """域层直接落结论（apply_verdict 是唯一写签/跳转路径，D11）。"""
    tk = store.load_ticket(tid)
    route = store.load_route(tk['route'])
    verdicts.apply_verdict(tk, step, verdict, [], 'ok', '', route, role)
    store.save_ticket(tk)


def _propose_ok(client, tid, action, target, reason):
    resp = client.post('/api/traveler/tickets/%s/propose' % tid,
                       json={'action': action, 'target': target,
                             'reason': reason})
    body = resp.get_json()
    assert body['code'] == 200, body
    return body['data']


def _replay_script(tid, root):
    """跑 tools/replay_ticket.py（独立进程，模拟"换个环境"离线回放）。

    R1.7（复核退回项）：子进程环境钉 PYTHONIOENCODING=utf-8 + errors=replace
    兜底——把"区域编码问题"变成"可读的失败"而不是 UnicodeDecodeError。
    """
    out = subprocess.run(
        [sys.executable, os.path.join(_SVC_DIR, 'tools', 'replay_ticket.py'),
         tid, '--root', root],
        capture_output=True, text=True, encoding='utf-8', errors='replace',
        timeout=60, cwd=_SVC_DIR,
        env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    assert out.stdout is not None, out.stderr
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def _api_paths(client, tid):
    body = client.get('/api/traveler/tickets/%s' % tid).get_json()
    assert body['code'] == 200, body
    return body['data']


class TestReplayA6:
    def test_replay_pure_plan(self, client_seeded, seeded_v5):
        """A6①：零偏离工单——回放路径 = plan = API actual_path。"""
        tid = _mk_adaptive_ticket(client_seeded)
        for step, role in [('提出', 'proposer'), ('制作', 'developer'),
                           ('自检', 'developer'), ('专检', 'inspector'),
                           ('收口', 'system')]:
            _apply(tid, step, role)
        tk = store.load_ticket(tid)
        assert tk['status'] == 'verified'                    # 不变量全过才收得了口
        assert tk['deviations'] == []

        from settings import Config
        replayed = _replay_script(tid, Config.TRAVELER_PATH)
        api = _api_paths(client_seeded, tid)
        assert replayed['actual_path'] == api['actual_path'] == \
            ['提出', '制作', '自检', '专检', '收口']
        assert replayed['plan_path'] == api['plan_path']
        assert replayed['deviation_count'] == 0

    def test_replay_three_deviations(self, client_seeded, seeded_v5):
        """A6②：3 次偏离（A5 同一造数）——回放与 API 逐项一致，含重做往返。"""
        tid = _mk_adaptive_ticket(client_seeded)
        _apply(tid, '提出', 'proposer')
        # 偏离1：insert 补测（allowed 内）
        _propose_ok(client_seeded, tid, 'insert', '补测', '单测覆盖不足')
        _apply(tid, '补测', 'developer')
        # 偏离2：insert 写文档
        _propose_ok(client_seeded, tid, 'insert', '写文档', '对外行为有变')
        _apply(tid, '写文档', 'developer')
        # 偏离3：jump 回制作（plan 内，理由：复查发现缺陷）
        _propose_ok(client_seeded, tid, 'jump', '制作', '复查发现回归缺陷')
        _apply(tid, '制作', 'developer')
        _apply(tid, '自检', 'developer')
        _apply(tid, '专检', 'inspector')
        _apply(tid, '收口', 'system')
        tk = store.load_ticket(tid)
        assert tk['status'] == 'verified'
        assert len(tk['deviations']) == 3

        from settings import Config
        replayed = _replay_script(tid, Config.TRAVELER_PATH)
        api = _api_paths(client_seeded, tid)
        expected = ['提出', '制作', '补测', '自检', '写文档', '专检',
                    '制作', '自检', '专检', '收口']
        assert replayed['actual_path'] == api['actual_path'] == expected
        assert replayed['plan_path'] == api['plan_path'] == \
            ['提出', '制作', '自检', '专检', '收口']
        assert replayed['deviation_count'] == 3
        assert [d['to'] for d in replayed['deviations']] == \
            ['补测', '写文档', '制作']
        assert plan.actual_path(store.load_ticket(tid),
                                store.load_route('bugfix_v5')) == expected
