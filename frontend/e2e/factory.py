"""R0.6 数据工厂（v1.7.0）。

幂等造数：2 项目 / 3 工单 / 1 手工会话 / 1 文章。不写真实 ~/.personllmwiki / ~/.traveler，
数据目录与地址一律由环境变量注入（由 Playwright global-setup 或手工启动时指定）。

依赖：仅 Python 标准库（不新增依赖，A10）。手工会话不走 POST /api/traveler/chats
（该路径会真跑 DSH），改为直插 sqlite（与 traveler-svc/tests/ui_smoke.py 造数同法）。

环境变量：
  PLW_URL              PLW 服务基址（默认 http://127.0.0.1:18080）
  TRAVELER_SVC_URL     traveler-svc 基址（默认 http://127.0.0.1:18095）
  TRAVELER_SVC_HOME    traveler-svc 数据根（traveler.db 所在，默认临时目录）
  FACTORY_WORKSPACE    工单 workspace 字段用的真实目录（默认 TRAVELER_SVC_HOME/workspace）
"""
import json
import os
import sqlite3
import sys
import urllib.request

PROJECTS = [('alpha', 'ws-alpha'), ('beta', 'ws-beta')]
DEMANDS = ['工单-A（R0 造数）', '工单-B（R0 造数）', '工单-C（R0 造数）']
MANUAL_CHAT_ID = 'csR0MAN'
ARTICLE_TITLE = 'R0 造数文章'


def http_json(url, payload=None, method=None):
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    req = urllib.request.Request(
        url, data=data, method=method or ('POST' if data is not None else 'GET'))
    req.add_header('Content-Type', 'application/json')
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _data(resp):
    return resp.get('data')


def main():
    plw = os.environ.get('PLW_URL', 'http://127.0.0.1:18080').rstrip('/')
    svc = os.environ.get('TRAVELER_SVC_URL', 'http://127.0.0.1:18095').rstrip('/')
    svc_home = os.environ.get('TRAVELER_SVC_HOME')
    workspace = os.environ.get('FACTORY_WORKSPACE')

    if not svc_home:
        print('[factory] 缺少 TRAVELER_SVC_HOME', file=sys.stderr)
        return 2
    if not workspace:
        workspace = os.path.join(svc_home, 'workspace')
    os.makedirs(workspace, exist_ok=True)

    created = {'projects': 0, 'tickets': 0, 'manual_chats': 0, 'articles': 0}
    skipped = {'projects': 0, 'tickets': 0, 'manual_chats': 0, 'articles': 0}

    # ── 1) 项目：按 name upsert（save_project 自身幂等，但先查避免反复写）──
    existing_projects = {p.get('name') for p in (_data(http_json(svc + '/api/traveler/projects')) or [])}
    for name, subdir in PROJECTS:
        if name in existing_projects:
            skipped['projects'] += 1
            continue
        path = os.path.join(workspace, subdir)
        os.makedirs(path, exist_ok=True)
        http_json(svc + '/api/traveler/projects', {'name': name, 'path': path})
        created['projects'] += 1

    # ── 2) 工单：需求 + 工单（按需求标题幂等）──
    existing_demands = {d.get('title') for d in (_data(http_json(svc + '/api/traveler/demands')) or [])}
    for title in DEMANDS:
        if title in existing_demands:
            skipped['tickets'] += 1
            continue
        demand = _data(http_json(svc + '/api/traveler/demands', {'title': title, 'body': 'R0 造数'}) )
        http_json(svc + '/api/traveler/tickets', {
            'demand_id': demand['id'],
            'route': 'bugfix_v5',
            'workspace': workspace,
            'route_mode': 'fixed',
        })
        created['tickets'] += 1

    # ── 3) 手工会话：直插 sqlite（ticket_id=NULL 即手工，project 关联项目）──
    db_path = os.path.join(svc_home, 'traveler.db')
    if not os.path.isfile(db_path):
        print('[factory] 未找到 traveler.db：%s' % db_path, file=sys.stderr)
        return 2
    con = sqlite3.connect(db_path, timeout=10)
    row = con.execute(
        'SELECT id FROM traveler_chat WHERE id=?', (MANUAL_CHAT_ID,)).fetchone()
    if row is None:
        now = '2026-11-10T10:00:00'
        con.execute(
            'INSERT INTO traveler_chat'
            ' (id, ticket_id, project, step, role_id, dsh_session_id, status,'
            '  started_at, finished_at)'
            " VALUES (?, NULL, 'alpha', '', 'dispatch', 'dsh-r0-man', 'done', ?, ?)",
            (MANUAL_CHAT_ID, now, now))
        con.execute(
            'INSERT OR REPLACE INTO traveler_event (chat_id, seq, type, payload, ts)'
            ' VALUES (?, 1, ?, ?, ?)',
            (MANUAL_CHAT_ID, 'text',
             json.dumps({'role': 'user', 'text': 'R0 工厂手工会话'}, ensure_ascii=False), now))
        created['manual_chats'] += 1
    else:
        skipped['manual_chats'] += 1
    con.commit()
    con.close()

    # ── 4) 文章：POST /api/articles（按标题幂等）──
    existing_articles = {a.get('title') for a in (_data(http_json(plw + '/api/articles')) or [])}
    if ARTICLE_TITLE in existing_articles:
        skipped['articles'] += 1
    else:
        http_json(plw + '/api/articles', {'title': ARTICLE_TITLE})
        created['articles'] += 1

    print('[factory] 完成：created=%s skipped=%s' % (json.dumps(created, ensure_ascii=False),
                                                     json.dumps(skipped, ensure_ascii=False)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
