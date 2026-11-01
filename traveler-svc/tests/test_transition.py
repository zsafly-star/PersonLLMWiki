"""verdict 判定与跳转引擎测试（v1.4.0 P2）。

覆盖：
- A7  fail 跳转 / 退回不擦除
- A15 on 缺 fail 拒绝（在 store 层，此处覆盖 resolve_jump 的 on 表语义）
- A17 门禁否决（GATE_OVERRIDDEN）/ 门禁不可用（GATE_UNAVAILABLE）
- verdict 解析：合法 / 非法 / 无 final（FINAL_MISSING）/ 不可解析（VERDICT_UNPARSABLE）
"""
import pytest

from domain import transition


def _final(text):
    return [{'type': 'final', 'payload': {'type': 'final', 'text': text},
             'ts': 't', 'raw': text}]


def _route():
    return {'route': 'bugfix', 'version': 3, 'steps': [
        {'id': '提出', 'type': '开卡', 'role': 'proposer',
         'on': {'pass': '制作', 'fail': '提出', 'need_human': 'pause'}},
        {'id': '制作', 'type': '制作', 'role': 'developer', 'gate': ['pytest'],
         'on': {'pass': '自检', 'fail': '提出'}},
        {'id': '自检', 'type': '自检', 'role': 'developer',
         'on': {'pass': '专检', 'fail': '制作'}},
        {'id': '专检', 'type': '检验', 'role': 'inspector',
         'on': {'pass': '收口', 'fail': '制作', 'rework': '制作', 'need_human': 'pause'}},
        {'id': '收口', 'type': '收口', 'role': 'system', 'on': {'pass': 'done'}},
    ]}


class TestParseModelVerdict:
    def test_json_block(self):
        text = '```json\n{"verdict": "pass", "summary": "ok", "evidence": ["a#L1"]}\n```'
        m = transition.parse_model_verdict(text)
        assert m['verdict'] == 'pass'
        assert m['summary'] == 'ok'
        assert m['evidence'] == ['a#L1']

    def test_last_block_wins(self):
        text = ('```json\n{"verdict": "fail"}\n```'
                '再来一段\n'
                '```json\n{"verdict": "pass", "summary": "s"}\n```')
        m = transition.parse_model_verdict(text)
        assert m['verdict'] == 'pass'

    def test_plain_json_fallback(self):
        m = transition.parse_model_verdict('{"verdict": "need_human", "summary": "s"}')
        assert m['verdict'] == 'need_human'

    def test_invalid_verdict(self):
        assert transition.parse_model_verdict('{"verdict": "maybe"}') is None

    def test_no_json(self):
        assert transition.parse_model_verdict('只是普通文本') is None


class TestResolveVerdict:
    def test_pass(self):
        v = transition.resolve_verdict(
            _final('```json\n{"verdict": "pass", "summary": "s", "evidence": []}\n```'), None)
        assert v['verdict'] == 'pass'
        assert v['code'] is None

    def test_fail(self):
        v = transition.resolve_verdict(
            _final('{"verdict": "fail", "summary": "x", "evidence": ["p#L1"]}'), None)
        assert v['verdict'] == 'fail'

    def test_final_missing(self):
        v = transition.resolve_verdict([], None)
        assert v['verdict'] == 'fail'
        assert v['code'] == 'FINAL_MISSING'

    def test_unparsable(self):
        v = transition.resolve_verdict(_final('没有 json 的结尾'), None)
        assert v['verdict'] == 'fail'
        assert v['code'] == 'VERDICT_UNPARSABLE'

    def test_gate_override(self, monkeypatch):
        """A17：门禁失败否决模型自评 pass。"""
        monkeypatch.setattr(transition, 'run_gate', lambda gates, cwd=None: ('fail', 'pytest 3 failed'))
        v = transition.resolve_verdict(
            _final('```json\n{"verdict": "pass", "summary": "模型说通过", "evidence": []}\n```'),
            ['pytest'], cwd=None)
        assert v['verdict'] == 'fail'
        assert v['code'] == 'GATE_OVERRIDDEN'
        # 模型原话保留在 verdict_raw
        assert '模型说通过' in v['verdict_raw']

    def test_gate_pass_overrides_model_fail(self, monkeypatch):
        monkeypatch.setattr(transition, 'run_gate', lambda gates, cwd=None: ('pass', 'pytest ok'))
        v = transition.resolve_verdict(
            _final('{"verdict": "fail", "summary": "模型说不通过"}'), ['pytest'], cwd=None)
        assert v['verdict'] == 'pass'
        assert v['code'] is None

    def test_gate_unavailable_takes_model(self, monkeypatch):
        monkeypatch.setattr(transition, 'run_gate', lambda gates, cwd=None: ('unavailable', ''))
        v = transition.resolve_verdict(
            _final('{"verdict": "pass", "summary": "s"}'), ['pytest'], cwd=None)
        assert v['verdict'] == 'pass'
        assert v['code'] == 'GATE_UNAVAILABLE'


class TestResolveJump:
    def test_pass_to_next(self):
        action, target = transition.resolve_jump('提出', 'pass', _route())
        assert (action, target) == ('step', '制作')

    def test_fail_to_on_fail(self):
        action, target = transition.resolve_jump('自检', 'fail', _route())
        assert (action, target) == ('step', '制作')

    def test_rework(self):
        action, target = transition.resolve_jump('专检', 'rework', _route())
        assert (action, target) == ('step', '制作')

    def test_need_human_pause(self):
        action, target = transition.resolve_jump('专检', 'need_human', _route())
        assert (action, target) == ('pause', None)

    def test_done(self):
        action, target = transition.resolve_jump('收口', 'pass', _route())
        assert (action, target) == ('done', None)

    def test_fail_fallback_to_previous_make(self):
        # 收口工序无 on.fail → 缺省回退上一道制作（此处是 专检 无 type 制作，退回 自检 也无）
        route = {'route': 'x', 'version': 3, 'steps': [
            {'id': '提出', 'type': '开卡', 'role': 'proposer',
             'on': {'pass': '制作', 'fail': '提出'}},
            {'id': '制作', 'type': '制作', 'role': 'developer',
             'on': {'pass': 'done', 'fail': '提出'}},
        ]}
        action, target = transition.resolve_jump('制作', 'fail', route)
        assert (action, target) == ('step', '提出')
