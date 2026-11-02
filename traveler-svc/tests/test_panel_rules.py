"""面板 7 原则机检（v1.5.0 P4 · R4.2/D27，A17）。

对应 doc/02-设计/09-面板评审清单.md「机检实现口径」：
- 原则4 用领域词不用内部码：列表页与详情页响应（剥 <script>/<style>）
  不含 person_answer / person_blocked / traveler_job / as_；
- 原则5 计数等于列表长度（两形态）：
  ① API ?stage=<码> 条数 == 列表页 chip 徽标数；
  ② 列表页 ?stage=<中文标签> 行数 == chip 徽标数；
- 原则6 安静优先：健康态工单页面（剥 <script>/<style>）无 tr-awaiting /
  st-attention 等告警元素。

剥离口径：JS 常量（白名单）与 <style> 配色定义都不算页面元素——
服务端渲染出来给用户看的文本/URL/类名才是检查对象。
"""
import re

from domain import store
from domain.stage import STAGE_LABELS

# 原则4 的四个内部码（data-* 属性本服务页面未用，无需白名单处理）
INTERNAL_CODES = ('person_answer', 'person_blocked', 'traveler_job', 'as_')

_STRIP_RE = re.compile(r'<(script|style)\b[^>]*>.*?</\1\s*>', re.S | re.I)
# chip 形如：<a class="tk-chip …" href="/traveler?tab=run&stage=执行中">执行中 <b>2</b></a>
# （href 里的 & 是模板字面量，Jinja autoescape 不转义模板文本，输出即原文）
_CHIP_RE = re.compile(
    r'href="/traveler\?tab=run&stage=([^"]+)">\s*([^<]+?)\s*<b>(\d+)</b>')


def _strip(html):
    """剥 <script>/<style> 后的响应文本（09 号清单口径）。"""
    return _STRIP_RE.sub('', html)


def _chips(html):
    """列表页 chip 徽标 {标签: 数}。"""
    return {m.group(2): int(m.group(3)) for m in _CHIP_RE.finditer(html)}


def _rows(html):
    """列表页工单行数（.tk-row）。"""
    return html.count('class="tk-row"')


def _new_ticket(client, title):
    d = client.post('/api/traveler/demands',
                    json={'title': title}).get_json()['data']
    resp = client.post('/api/traveler/tickets', json={
        'demand_id': d['id'], 'route': 'bugfix', 'workspace': 'D:/repo/x'})
    assert resp.get_json()['code'] == 200, resp.get_json()
    return resp.get_json()['data']['id']


def _patch(tid, **kw):
    tk = store.load_ticket(tid)
    tk.update(kw)
    store.save_ticket(tk)


def _running_assignment(tid):
    return {'id': 'as_%s' % tid, 'chat_id': '', 'state': 'running',
            'started_at': '2026-11-02T09:00:00', 'ended_at': '',
            'end_reason': ''}


def _create_mixed(client):
    """5 张票 4 个 stage：working×2 / person_answer / closed / queued。

    person_answer 票带未决 attention（kind 空、未解决）；
    closed 票直接写 verified 终态；queued 票保持建票原样（无 assignment）。
    """
    ids = [_new_ticket(client, 'A17-%d' % i) for i in range(5)]
    for tid in ids[:2]:
        _patch(tid, assignment=_running_assignment(tid))
    _patch(ids[2], attention=[{
        'id': 'at-a17', 'step': '制作', 'kind': '', 'question': '先修哪个？',
        'options': ['继续', '跳过'], 'asked_by': 'mcp',
        'asked_at': '2026-11-02T10:00:00'}])
    _patch(ids[3], status='verified', finished_at='2026-11-02T11:00:00')
    return ids


class TestPrinciple4DomainWords:
    """原则4：用户可见处（文本/URL/类名）只用领域词，内部码只在机器接口。"""

    def test_list_page_no_internal_codes(self, client_seeded):
        _create_mixed(client_seeded)
        html = _strip(client_seeded.get('/traveler?tab=run').data.decode('utf-8'))
        for code in INTERNAL_CODES:
            assert code not in html, code

    def test_attention_ticket_detail_no_internal_codes(self, client_seeded):
        """最强用例：person_answer 票的详情页（返回链接给中文标签）。"""
        ids = _create_mixed(client_seeded)
        html = _strip(client_seeded.get(
            '/traveler?tab=run&ticket=%s' % ids[2]).data.decode('utf-8'))
        for code in INTERNAL_CODES:
            assert code not in html, code


class TestPrinciple5Counts:
    """原则5：每个徽标数字 == 点进去的列表行数（两形态）。"""

    def test_api_stage_count_matches_chip_badge(self, client_seeded):
        """形态①：API ?stage=<码> 条数 == 列表页 chip 徽标数。"""
        _create_mixed(client_seeded)
        chips = _chips(client_seeded.get('/traveler?tab=run').data.decode('utf-8'))
        # chips 覆盖 8 个 stage 标签 + 全部（顺带锁死解析没漏）
        assert set(chips) == set(STAGE_LABELS.values()) | {'全部'}
        # 造数分布锁死（防空转：全 0 也算相等的假绿）
        assert (chips['执行中'], chips['待人工判断'],
                chips['已收口'], chips['排队中'], chips['全部']) == (2, 1, 1, 1, 5)

        for code, label in STAGE_LABELS.items():
            items = client_seeded.get(
                '/api/traveler/tickets?stage=%s&limit=200' % code
            ).get_json()['data']['items']
            assert len(items) == chips[label], (code, label)
        all_items = client_seeded.get(
            '/api/traveler/tickets?stage=all&limit=200'
        ).get_json()['data']['items']
        assert len(all_items) == chips['全部']

    def test_label_page_rows_match_chip_badge(self, client_seeded):
        """形态②：列表页 ?stage=<中文标签> 行数 == chip 徽标数。"""
        _create_mixed(client_seeded)
        chips = _chips(client_seeded.get('/traveler?tab=run').data.decode('utf-8'))
        # 解析守卫：9 个 chip 一个不漏（防空转的空循环假绿）
        assert set(chips) == set(STAGE_LABELS.values()) | {'全部'}
        for label, want in chips.items():
            html = client_seeded.get(
                '/traveler?tab=run&stage=%s' % label).data.decode('utf-8')
            assert _rows(html) == want, label


class TestPrinciple6QuietByDefault:
    """原则6：健康态页面不出现告警元素（横幅由 JS 动态注入，无常驻骨架）。"""

    def test_healthy_ticket_page_has_no_alert_dom(self, client_seeded):
        """健康态工单（working、无 attention、无失败）详情页。"""
        ids = _create_mixed(client_seeded)
        html = _strip(client_seeded.get(
            '/traveler?tab=run&ticket=%s' % ids[0]).data.decode('utf-8'))
        assert 'tr-awaiting' not in html
        assert 'st-attention' not in html

    def test_healthy_list_page_has_no_alert_dom(self, client_seeded):
        """全部健康（只有 working）的列表页：无告警类名，行徽标为 st-run。"""
        for i in range(2):
            tid = _new_ticket(client_seeded, 'A17-quiet-%d' % i)
            _patch(tid, assignment=_running_assignment(tid))
        html = _strip(client_seeded.get('/traveler?tab=run').data.decode('utf-8'))
        assert 'tr-awaiting' not in html
        assert 'st-attention' not in html
        assert html.count('class="tk-status st-run"') == 2
