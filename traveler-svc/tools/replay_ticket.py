#!/usr/bin/env python
"""离线回放一张工单的执行路径（v1.5.1 P1 · R1.6/A6）。

只凭数据根里的工单文件（tickets/TNNN.md：plan + deviations + transitions +
signatures）与路线文件重建 plan_path / actual_path——与
GET /api/traveler/tickets/<id> 同源（都调 domain/plan.py 的取数函数，D12），
A6 用脚本逐项比对，不靠"看起来一样"。

用法：
    python tools/replay_ticket.py T001 [--root ~/.traveler]

输出单行 JSON：{ticket, route, plan_path, actual_path, deviations,
current_step, deviation_count}
"""
import argparse
import json
import os
import sys

# R1.7（复核退回项）：可跨环境跑的 CLI 必须自己钉编码——GBK 区域的机器上
# stdout 走 locale（cp936），中文 JSON 写管道会 UnicodeDecodeError（与
# tools/import_from_plw.py 的 R1.9 修正同法）
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

_SVC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SVC_DIR not in sys.path:
    sys.path.insert(0, _SVC_DIR)


def main():
    ap = argparse.ArgumentParser(description='离线回放工单路径（A6）')
    ap.add_argument('ticket_id', help='工单 id，如 T001')
    ap.add_argument('--root', default=None,
                    help='数据根（缺省取 TRAVELER_SVC_HOME / ~/.traveler）')
    args = ap.parse_args()

    from settings import Config
    root = args.root or Config.TRAVELER_SVC_HOME
    Config.TRAVELER_PATH = root  # 只读覆盖：本脚本不写任何文件

    from domain import plan, store
    ticket = store.load_ticket(args.ticket_id)
    if ticket is None:
        print(json.dumps({'error': 'TICKET_NOT_FOUND',
                          'ticket': args.ticket_id}, ensure_ascii=False))
        sys.exit(1)
    route = store.load_route(ticket.get('route'))
    if route is None:
        print(json.dumps({'error': 'ROUTE_NOT_FOUND',
                          'route': ticket.get('route')}, ensure_ascii=False))
        sys.exit(1)
    out = plan.replay(ticket, route)
    out['deviation_count'] = len(out['deviations'])
    print(json.dumps(out, ensure_ascii=False))


if __name__ == '__main__':
    main()
