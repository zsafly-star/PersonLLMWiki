"""P2 对照实验：指标采集 + R2.3 判定（v1.5.1 P2，需求方自测用）。

用法（在 traveler-svc/ 下）：
    python tools/experiment_report.py --exp exp1 [--root ~/.traveler] [--markdown 报告.md]

数据根布局（C5：实验与工单分离，manifest 自己写，只指向真实工单）：
    <root>/experiments/exp1/manifest.json
    {
      "id": "exp1",
      "date": "2026-11-03",
      "model": "deepseek-v3.2",
      "runs": [
        {"demand": "RQ001", "route": "bugfix", "mode": "fixed",    "ticket": "T003"},
        {"demand": "RQ001", "route": "bugfix", "mode": "adaptive", "ticket": "T004"}
      ],
      "review": {"reason_ok": 4, "reason_total": 5, "replay_ok": 3, "replay_total": 3}
    }

指标全部从真源算（不手填）：
- tokens：traveler.db 里该工单所有 chat 的 tokens_in + tokens_out；
- 时长：ticket.created_at → finished_at（未收口则取最后一条事件时间）；
- 漏检：final ticket 上跑 invariants.check_independent_check（有检验类工序却没独立检验签 = 漏检）；
- 不变量违反：ticket.attention 里 kind='invariant' 的条数；
- 变道次数：ticket.deviations；人工介入：非 invariant 的 attention 条数。

判定（R2.3，先写死）：
1. 不变量违反 = 0 且 漏检 = 0；
2. tokens 或时长**至少一项**均值改善 ≥ 20%；
3. 变道理由抽检合格 ≥ 4/5（review.reason_ok / reason_total）；
4. 终态回放 3/3 可解释（review.replay_ok / replay_total）。
四条全过 → 建议采纳 adaptive；任一条不过 → 保持 fixed（不解释、不例外）。
"""
import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime

_SVC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SVC_DIR not in sys.path:
    sys.path.insert(0, _SVC_DIR)

HUMAN_GATE_RATIO = 0.8      # 理由抽检 ≥ 4/5
IMPROVE_RATIO = 0.20        # 至少一项 ≥ 20%


def _ts(text):
    if not text:
        return None
    for fmt in ('%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _chats(db_path, ticket_id):
    if not os.path.isfile(db_path):
        return []
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            'SELECT id, step, role_id, status, verdict, started_at, finished_at,'
            ' tokens_in, tokens_out FROM traveler_chat WHERE ticket_id=?', (ticket_id,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def _last_event_ts(db_path, chat_ids):
    if not chat_ids or not os.path.isfile(db_path):
        return None
    con = sqlite3.connect(db_path)
    try:
        marks = ','.join('?' * len(chat_ids))
        row = con.execute('SELECT MAX(ts) FROM traveler_event WHERE chat_id IN (%s)' % marks,
                          chat_ids).fetchone()
        return row[0] if row else None
    finally:
        con.close()


def _deviation_reasons(ticket):
    return [d.get('reason', '') for d in (ticket.get('deviations') or [])]


def run_metrics(root, ticket_id):
    """一张工单的全部指标（真源：ticket 文件 + traveler.db）。"""
    from domain import invariants, store
    db_path = os.path.join(root, 'traveler.db')
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return {'ticket': ticket_id, 'error': 'TICKET_NOT_FOUND'}
    route = store.load_route(ticket.get('route')) or {}
    chats = _chats(db_path, ticket_id)
    tokens = sum(int(c.get('tokens_in') or 0) + int(c.get('tokens_out') or 0) for c in chats)
    start = _ts(ticket.get('created_at'))
    end = _ts(ticket.get('finished_at')) or _ts(_last_event_ts(db_path, [c['id'] for c in chats]))
    duration = int((end - start).total_seconds()) if (start and end) else None

    miss = invariants.check_independent_check(ticket, route)
    atts = ticket.get('attention') or []
    return {
        'ticket': ticket_id,
        'mode': ticket.get('route_mode') or 'fixed',
        'route': ticket.get('route'),
        'status': ticket.get('status'),
        'tokens': tokens,
        'duration_s': duration,
        'invariant_violations': sum(1 for a in atts if a.get('kind') == 'invariant'),
        'missed_check': 1 if miss else 0,
        'missed_detail': (miss or {}).get('detail', ''),
        'deviations': len(ticket.get('deviations') or []),
        'deviation_reasons': _deviation_reasons(ticket),
        'attentions': sum(1 for a in atts if a.get('kind') != 'invariant'),
        'signatures': len(ticket.get('signatures') or []),
    }


def _pair_reduce(pairs, key):
    """按需求配对求改善率；返回 (均值改善, 明细)。"""
    rows = []
    for demand, fixed, adaptive in pairs:
        fv, av = fixed.get(key), adaptive.get(key)
        if not fv or av is None:
            rows.append((demand, None))
            continue
        rows.append((demand, (fv - av) / float(fv)))
    vals = [v for _d, v in rows if v is not None]
    return (sum(vals) / len(vals) if vals else 0.0), rows


def judge(manifest, runs):
    by_demand = {}
    for r in runs:
        if 'error' in r:
            continue
        by_demand.setdefault(r['_demand'], {})[r['_mode']] = r
    pairs = []
    unpaired = []
    for demand, modes in sorted(by_demand.items()):
        if 'fixed' in modes and 'adaptive' in modes:
            pairs.append((demand, modes['fixed'], modes['adaptive']))
        else:
            unpaired.append(demand)
    review = manifest.get('review') or {}
    tok_mean, tok_rows = _pair_reduce(pairs, 'tokens')
    dur_mean, dur_rows = _pair_reduce(pairs, 'duration_s')

    violations = sum(r['invariant_violations'] for r in runs if 'error' not in r)
    missed = sum(r['missed_check'] for r in runs if 'error' not in r)
    reason_total = int(review.get('reason_total') or 0)
    reason_ok = int(review.get('reason_ok') or 0)
    replay_total = int(review.get('replay_total') or 0)
    replay_ok = int(review.get('replay_ok') or 0)

    checks = {
        '1_invariants_zero': (violations == 0 and missed == 0, violations, missed),
        '2_improve_20pct': (max(tok_mean, dur_mean) >= IMPROVE_RATIO,
                            round(tok_mean, 4), round(dur_mean, 4)),
        '3_reason_review': (reason_total > 0 and reason_ok >= max(1, int(reason_total * HUMAN_GATE_RATIO)),
                            reason_ok, reason_total),
        '4_replay': (replay_total > 0 and replay_ok == replay_total, replay_ok, replay_total),
    }
    adopt = all(v[0] for v in checks.values()) and bool(pairs) and not unpaired
    return {
        'pairs': len(pairs), 'unpaired_demands': unpaired,
        'token_improve_mean': round(tok_mean, 4), 'duration_improve_mean': round(dur_mean, 4),
        'token_rows': tok_rows, 'duration_rows': dur_rows,
        'violations': violations, 'missed_checks': missed,
        'checks': {k: {'pass': v[0], 'detail': list(v[1:])} for k, v in checks.items()},
        'verdict': 'ADOPT_ADAPTIVE' if adopt else 'KEEP_FIXED',
    }


def main():
    ap = argparse.ArgumentParser(description='P2 对照实验指标与 R2.3 判定')
    ap.add_argument('--exp', required=True, help='实验 id（experiments/<id>/manifest.json）')
    ap.add_argument('--root', default=None, help='数据根（缺省 TRAVELER_SVC_HOME / ~/.traveler）')
    ap.add_argument('--markdown', default=None, help='把报告写成 Markdown 文件')
    args = ap.parse_args()

    from settings import Config
    root = args.root or Config.TRAVELER_SVC_HOME
    Config.TRAVELER_PATH = root   # 只读：本脚本不写数据根
    man_path = os.path.join(root, 'experiments', args.exp, 'manifest.json')
    if not os.path.isfile(man_path):
        print(json.dumps({'error': 'MANIFEST_NOT_FOUND', 'path': man_path}, ensure_ascii=False))
        return 2
    with open(man_path, 'r', encoding='utf-8') as f:
        manifest = json.load(f)

    runs = []
    for r in manifest.get('runs') or []:
        m = run_metrics(root, r.get('ticket', ''))
        m['_demand'] = r.get('demand', '')
        m['_mode'] = r.get('mode', '')
        m['_route'] = r.get('route', '')
        runs.append(m)
    result = {'exp': args.exp, 'runs': runs, 'judge': judge(manifest, runs)}
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)

    if args.markdown:
        lines = ['# 09 · 计划漂移对照实验报告（%s）' % args.exp, '',
                 '- 日期：%s' % (manifest.get('date') or ''),
                 '- 模型：%s' % (manifest.get('model') or ''),
                 '', '## 指标（真源采集）', '',
                 '| 需求 | 模式 | 工单 | tokens | 时长(s) | 变道 | 不变量违反 | 漏检 | 人工介入 |',
                 '|---|---|---|---|---|---|---|---|---|']
        for r in runs:
            lines.append('| %s | %s | %s | %s | %s | %s | %s | %s | %s |' % (
                r.get('_demand'), r.get('_mode'), r.get('ticket'), r.get('tokens'),
                r.get('duration_s'), r.get('deviations'), r.get('invariant_violations'),
                r.get('missed_check'), r.get('attentions')))
        lines += ['', '## R2.3 判定', '']
        for k, v in result['judge']['checks'].items():
            lines.append('- %s：%s（%s）' % (k, '通过' if v['pass'] else '不通过', v['detail']))
        lines += ['', '**结论：%s**' % ('采纳 adaptive 为默认（需 P3 定勾）'
                                       if result['judge']['verdict'] == 'ADOPT_ADAPTIVE'
                                       else '保持 fixed 为默认（adaptive 仅作显式开关）'), '']
        os.makedirs(os.path.dirname(os.path.abspath(args.markdown)), exist_ok=True)
        with open(args.markdown, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))
        print('\n[report] %s' % args.markdown)
    return 0


if __name__ == '__main__':
    sys.exit(main())
