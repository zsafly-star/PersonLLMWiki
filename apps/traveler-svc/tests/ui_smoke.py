#!/usr/bin/env python
"""UI 行为冒烟（真实浏览器，A20）：验"点了有没有反应 / 弹窗关不关得掉"。

为什么需要它：模板字符串断言（有没有某个 class / 某段文案）证明不了事件绑定活着；
本脚本用 Edge headless + CDP 真导航、真 click、真读计算样式，覆盖：

- 4 个页面（需求池 / 工单列表 / 工单详情 / 角色）加载后**无未捕获 JS 异常**
  （异常会让整页 handler 全死，正是"点击无反应"的典型成因）；
- 命名空间（__pool / __roles / __tr）存在；
- 池页/角色页/工单页共 6 个弹窗：**开 → 可见 → 点 X 关 → 再开 → 点遮罩关**；
- 全局 customConfirm：开 / 取消（Promise=false）/ 点遮罩关；
- 工单页待人工横幅的选项按钮**真点一次** → 服务端 attention 被解决（不是只变个样式）。

v1.5.2 P1 扩到 44：会话树泳道 11 条（A1–A11）+ 总览 4 条（A29–A32）。
v1.5.2 P2 扩到 53：会话详情页两态 9 条（A15–A19/A21–A24）——
实时态（状态条/只追加/贴底跟随/断线重连）与结束态（结论优先/折叠/导出/打印/对比上一轮），
其中 A22 通过停-启 svc 子进程验证"连接中断 → 恢复自动继续"。

依赖与前置：
- Windows + Edge（Chromium）；Python 包 `websockets`；
- 自己起一个 traveler-svc（临时数据根 + 临时端口），不碰真实 ~/.traveler；
- **不是 pytest 用例**（文件名不以 test_ 开头，默认不被收集）。

用法：
    python tests/ui_smoke.py [--port 18095] [--cdp-port 9333] [--keep]
退出码：0 全过 / 1 有失败 / 2 环境缺失（找不到 Edge 或 websockets，跳过）

三个已知的"测试陷阱"（都已在本脚本里规避，改脚本时别退回）：
1. headless 下 CSS 动画不推进 → 弹窗 opacity 恒 0；必须先注入
   `*{animation:none!important;transition:none!important}` 再判可见。
2. `GET /json/new?url=` 不可靠：target 常停在 about:blank，而它自己就是
   readyState=complete；必须 Page.navigate 后等 location.href 变成目标 URL。
3. `offsetParent` 对 position:fixed 恒为 null；用 getBoundingClientRect + display/visibility/opacity。
"""
import argparse
import base64
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

# 本脚本 stdout 走 locale（默认 GBK），rec() 的 detail 含 ✓/✗/｜ 会在默认
# 控制台 UnicodeEncodeError 直接崩、跑不出 RESULT（v1.5.2 复核 R2.1，与
# v1.5.1 R1.7 / tools/replay_ticket.py 的修法同源：入口自加固，不依赖用户设变量）
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

SVC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]

results = []
svc = None
svc_log = None
edge = None
HOME = None
PROFILE = None
PORT = 18095
CDP_PORT = 9333
BASE = ''


def rec(name, ok, detail=''):
    results.append((name, bool(ok)))
    print(('PASS' if ok else 'FAIL'), name, '|', detail, flush=True)


def port_open(port, timeout=0.3):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=timeout):
            return True
    except OSError:
        return False


def http_json(url, payload=None, method=None, timeout=20):
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read().decode('utf-8')
    return json.loads(body) if body.strip().startswith(('{', '[')) else body


def find_edge():
    env = os.environ.get('UI_SMOKE_BROWSER')
    if env and os.path.isfile(env):
        return env
    for p in EDGE_CANDIDATES:
        if os.path.isfile(p):
            return p
    return shutil.which('msedge') or shutil.which('chrome')


def start_service():
    global svc, svc_log
    svc_log = open(os.path.join(HOME, '..', 'ui_smoke.svc.log'), 'ab')
    env = {**os.environ, 'TRAVELER_SVC_HOME': HOME, 'TRAVELER_SVC_PORT': str(PORT),
           'PYTHONIOENCODING': 'utf-8', 'PYTHONDONTWRITEBYTECODE': '1'}
    svc = subprocess.Popen([sys.executable, '-m', 'app'], cwd=SVC_DIR, env=env,
                           stdout=svc_log, stderr=svc_log)
    end = time.time() + 60
    while time.time() < end:
        if port_open(PORT):
            return True
        if svc.poll() is not None:
            return False
        time.sleep(0.3)
    return False


def stop_service():
    global svc, svc_log
    if svc is not None:
        try:
            svc.terminate()
            svc.wait(timeout=15)
        except Exception:  # noqa: BLE001
            try:
                svc.kill()
            except Exception:  # noqa: BLE001
                pass
        svc = None
    if svc_log is not None:
        try:
            svc_log.close()
        except Exception:  # noqa: BLE001
            pass
        svc_log = None


def start_browser(edge_path):
    global edge
    shutil.rmtree(PROFILE, ignore_errors=True)
    os.makedirs(PROFILE, exist_ok=True)
    edge = subprocess.Popen([edge_path, '--headless=new', '--disable-gpu', '--no-first-run',
                             '--no-default-browser-check', '--disable-extensions',
                             '--remote-debugging-port=%d' % CDP_PORT,
                             '--user-data-dir=' + PROFILE, 'about:blank'],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.time() + 40
    while time.time() < end:
        try:
            http_json('http://127.0.0.1:%d/json/version' % CDP_PORT, timeout=2)
            return True
        except Exception:  # noqa: BLE001
            time.sleep(0.4)
    return False


def stop_browser():
    global edge
    if edge is not None:
        try:
            edge.terminate()
            edge.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                edge.kill()
            except Exception:  # noqa: BLE001
                pass
        edge = None


def seed_data():
    """一张带 attention + running chat 的工单：让待人工横幅和决策按钮真的渲染出来。"""
    d = http_json(BASE + '/api/traveler/demands', {'title': 'UI 冒烟', 'body': ''})['data']
    t = http_json(BASE + '/api/traveler/tickets',
                  {'demand_id': d['id'], 'route': 'bugfix_v5',
                   'workspace': HOME, 'route_mode': 'adaptive'})['data']
    tid = t['id']
    tp = os.path.join(HOME, 'tickets', tid + '.md')
    with open(tp, 'r', encoding='utf-8') as f:
        raw = f.read()
    att = ("attention:\n- id: att_ui\n  step: 提出\n  kind: ask\n"
           "  question: 是否保留旧接口？\n  options: ['保留', '删除']\n"
           "  asked_by: mcp\n  asked_at: '2026-11-02T09:00:00'\n"
           "  resolved_by: null\n  resolved_at: null\n")
    raw = raw.replace('attention: []\n', att, 1)
    with open(tp, 'w', encoding='utf-8') as f:
        f.write(raw)
    con = sqlite3.connect(os.path.join(HOME, 'traveler.db'), timeout=10)
    con.execute('INSERT OR REPLACE INTO traveler_chat'
                ' (id, ticket_id, step, role_id, status, dsh_session_id)'
                " VALUES ('csUI', ?, '提出', 'proposer', 'running', 'dsh-ui')", (tid,))
    con.commit()
    con.close()
    return tid


def seed_summary_data():
    """v1.5.2 P1 造数（§11.6）：返回 (dev_tid, clean_tid)。

    - dev 工单（bugfix_v5 adaptive，working·写文档）：2 次偏离（propose API 真实
      落库 → deviations + 主对话 plan_deviate 事件）+ 自检 fail→制作 重开（退回）
      + 写文档 pending（未开始点/灰卡）；主对话含 dispatch 流水（菱形定位目标）。
    - clean 工单（fixed，verified）：五道全 pass，无偏离无退回（A11/A32）。
    会话/事件直插 sqlite（与 A12 造数同法，不碰写入路径语义）。
    """
    d = http_json(BASE + '/api/traveler/demands', {'title': '泳道造数', 'body': 'v1.5.2 P1'})['data']
    dev_tid = http_json(BASE + '/api/traveler/tickets',
                        {'demand_id': d['id'], 'route': 'bugfix_v5',
                         'workspace': HOME, 'route_mode': 'adaptive'})['data']['id']

    def patch(tid, **kv):
        tp = os.path.join(HOME, 'tickets', tid + '.md')
        with open(tp, 'r', encoding='utf-8') as f:
            raw = f.read()
        for k, v in kv.items():
            pat = re.compile(r'(?m)^%s: .*$' % k)
            if pat.search(raw):
                raw = pat.sub('%s: %s' % (k, v), raw, count=1)
            else:
                raw = raw.replace('\n---\n', '\n%s: %s\n---\n' % (k, v), 1)
        with open(tp, 'w', encoding='utf-8') as f:
            f.write(raw)

    con = sqlite3.connect(os.path.join(HOME, 'traveler.db'), timeout=10)

    def ins_chat(cid, tid, step, role, status='done', verdict=None,
                 started='', finished='', tin=100, tout=60):
        con.execute('INSERT OR REPLACE INTO traveler_chat'
                    ' (id, ticket_id, step, role_id, status, verdict, started_at,'
                    '  finished_at, tokens_in, tokens_out)'
                    ' VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (cid, tid, step, role, status, verdict, started, finished, tin, tout))

    def ins_evt(cid, seq, etype, payload, ts='2026-11-03T09:00:00'):
        con.execute('INSERT OR REPLACE INTO traveler_event'
                    ' (chat_id, seq, type, payload, ts) VALUES (?,?,?,?,?)',
                    (cid, seq, etype, json.dumps(payload, ensure_ascii=False), ts))

    # 主对话先行入库 + root_chat 指向它 → propose 的偏离事件有处可落。
    # running：stage() 对无 assignment 的造数工单靠 running chat 兜底为
    # working（A29 is-current 的前提）；commit 先行：本连接持未提交写锁时，
    # svc 进程 append_events 会 SQLITE_BUSY，plan_deviate 被静默吞掉（A6）。
    ins_chat('csDR', dev_tid, '', 'dispatch', status='running',
             started='2026-11-03T09:00:00')
    con.commit()
    patch(dev_tid, root_chat='csDR', status='working', current_step='提出')
    http_json(BASE + '/api/traveler/tickets/%s/propose' % dev_tid,
              {'action': 'insert', 'target': '补测', 'reason': '回归风险高'}, method='POST')
    http_json(BASE + '/api/traveler/tickets/%s/propose' % dev_tid,
              {'action': 'insert', 'target': '写文档', 'reason': '对外口径变更'}, method='POST')

    for cid, step, role, verdict, st, fi, fin in [
        ('csD1', '提出', 'proposer', 'pass', '2026-11-03T09:01:00', '2026-11-03T09:02:00',
         '开卡完成。验收判据已列。'),
        ('csD2', '制作', 'developer', 'pass', '2026-11-03T09:02:00', '2026-11-03T09:03:00',
         '修改完成，自测通过。'),
        ('csD3', '自检', 'developer', 'fail', '2026-11-03T09:03:00', '2026-11-03T09:04:00',
         '自检未过，退回制作。'),
        ('csD4', '制作', 'developer', 'pass', '2026-11-03T09:04:00', '2026-11-03T09:05:00',
         '重做完成，自测全绿。'),
        ('csD5', '补测', 'developer', 'pass', '2026-11-03T09:05:00', '2026-11-03T09:06:00',
         '补测通过，覆盖到位。'),
        ('csD6', '写文档', 'developer', None, '2026-11-03T09:06:00', '', None),
    ]:
        ins_chat(cid, dev_tid, step, role,
                 status=('pending' if verdict is None else 'done'),
                 verdict=verdict, started=st, finished=fi)
        ins_evt(cid, 1, 'text', {'role': 'user', 'text': '执行 ' + step}, ts=st)
        ins_evt(cid, 2, 'tool_call', {'name': 'mcp__traveler__traveler_context'}, ts=st)
        ins_evt(cid, 3, 'tool_result', {'ok': True}, ts=st)
        if fin:
            ins_evt(cid, 4, 'final', {'text': fin}, ts=fi)
    # 主对话退回流水（rework 菱形定位目标 → data-dispatch="自检:fail"）
    n = con.execute("SELECT count(*) FROM traveler_event WHERE chat_id='csDR'").fetchone()[0]
    ins_evt('csDR', n + 1, 'text', {'role': 'dispatch', 'text': '自检 fail → 制作'},
            ts='2026-11-03T09:04:00')

    d2 = http_json(BASE + '/api/traveler/demands', {'title': '干净工单', 'body': ''})['data']
    clean_tid = http_json(BASE + '/api/traveler/tickets',
                          {'demand_id': d2['id'], 'route': 'bugfix_v5',
                           'workspace': HOME})['data']['id']
    for i, (step, role) in enumerate([('提出', 'proposer'), ('制作', 'developer'),
                                      ('自检', 'developer'), ('专检', 'inspector'),
                                      ('收口', 'system')]):
        cid = 'csC%d' % (i + 1)
        ins_chat(cid, clean_tid, step, role, verdict='pass',
                 started='2026-11-03T10:0%d:00' % i, finished='2026-11-03T10:0%d:30' % i,
                 tin=80, tout=40)
        ins_evt(cid, 1, 'final', {'text': step + ' 完成，结论通过。'},
                ts='2026-11-03T10:0%d:30' % i)
    con.commit()
    con.close()
    patch(clean_tid, status='verified', current_step='收口')
    return dev_tid, clean_tid


def seed_detail_data():
    """v1.5.2 P2 造数（§12.6 A15–A24）：返回 (run_tid, done_tid)。

    - csRUN（run_tid · 制作 · running，ts 用当前时刻回推，保证"已跑/最后活动"
      每秒变）：约 30 条事件、9 个顶层节点，尾部留未闭合步骤组（is-doing 依据）。
    - csDONE（done_tid · 制作 · done pass）：4 个步骤组 + final（含 evidence）
      → A18/A19/A21/A24；csDONE2（同单 · 自检 · 2 个步骤组）→ A24"数字跟着数据变"。
    - 对比上一轮（A23）复用 seed_summary_data 的 csD4（制作第 2 轮）/csD1（第 1 轮）。
    """
    d = http_json(BASE + '/api/traveler/demands',
                  {'title': '详情页两态', 'body': 'v1.5.2 P2'})['data']
    d2 = http_json(BASE + '/api/traveler/demands',
                   {'title': '详情页两态-结束态', 'body': 'v1.5.2 P2'})['data']
    run_tid = http_json(BASE + '/api/traveler/tickets',
                        {'demand_id': d['id'], 'route': 'bugfix_v5',
                         'workspace': HOME, 'route_mode': 'adaptive'})['data']['id']
    done_tid = http_json(BASE + '/api/traveler/tickets',
                         {'demand_id': d2['id'], 'route': 'bugfix_v5',
                          'workspace': HOME})['data']['id']

    def patch(tid, **kv):
        tp = os.path.join(HOME, 'tickets', tid + '.md')
        with open(tp, 'r', encoding='utf-8') as f:
            raw = f.read()
        for k, v in kv.items():
            pat = re.compile(r'(?m)^%s: .*$' % k)
            if pat.search(raw):
                raw = pat.sub('%s: %s' % (k, v), raw, count=1)
            else:
                raw = raw.replace('\n---\n', '\n%s: %s\n---\n' % (k, v), 1)
        with open(tp, 'w', encoding='utf-8') as f:
            f.write(raw)

    now = datetime.now()

    def iso(sec_ago):
        return (now - timedelta(seconds=sec_ago)).strftime('%Y-%m-%dT%H:%M:%S')

    con = sqlite3.connect(os.path.join(HOME, 'traveler.db'), timeout=10)

    def ins_chat(cid, tid, step, role, status, verdict, started, finished, tin, tout):
        con.execute('INSERT OR REPLACE INTO traveler_chat'
                    ' (id, ticket_id, step, role_id, status, verdict, started_at,'
                    '  finished_at, tokens_in, tokens_out)'
                    ' VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (cid, tid, step, role, status, verdict, started, finished, tin, tout))

    def ins_evts(cid, items):
        """items: [(type, payload, sec_ago)]，seq 自增接续，ts=now-Δ（供轮次/活动秒差）。"""
        seq = con.execute('SELECT COALESCE(MAX(seq),0) FROM traveler_event'
                          ' WHERE chat_id=?', (cid,)).fetchone()[0]
        for typ, payload, sec_ago in items:
            seq += 1
            con.execute('INSERT OR REPLACE INTO traveler_event'
                        ' (chat_id, seq, type, payload, ts) VALUES (?,?,?,?,?)',
                        (cid, seq, typ, json.dumps(payload, ensure_ascii=False), iso(sec_ago)))

    # ── running：制作 · 尾部留未闭合组（is-doing / 计时）──
    ins_chat('csRUN', run_tid, '制作', 'developer', 'running', None,
             iso(100), '', 4200, 900)
    items = [('text', {'role': 'user', 'text': '按路线执行制作工序。'}, 96)]
    tools = ['read_file', 'edit_file', 'run_tests',
             'mcp__traveler__traveler_context', 'write_file']
    t = 92
    for i in range(8):
        items.append(('thinking', {'text': '第 %d 步：分析现状。' % (i + 1)}, t)); t -= 2
        items.append(('tool_call', {'name': tools[i % len(tools)]}, t)); t -= 2
        items.append(('tool_result', {'ok': True, 'summary': 'done %d' % i}, t)); t -= 2
        if i % 2 == 1:
            items.append(('text', {'role': 'assistant',
                                   'text': '第 %d 步完成，继续。' % (i + 1)}, t)); t -= 2
    items.append(('thinking', {'text': '最后一组尚未返回：应显示进行中。'}, t))
    items.append(('tool_call', {'name': 'run_tests'}, max(0, t - 2)))
    ins_evts('csRUN', items)
    con.commit()
    patch(run_tid, status='working', current_step='制作')

    # ── done：4 个步骤组（A19 ≥3 个步骤标题 / A24 数字）──
    ins_chat('csDONE', done_tid, '制作', 'developer', 'done', 'pass',
             iso(300), iso(60), 3100, 1900)
    items = [('text', {'role': 'user', 'text': '修复登录超时。'}, 295)]
    t = 290
    for i, tool in enumerate(['read_file', 'edit_file', 'run_tests',
                              'mcp__traveler__traveler_context']):
        items.append(('thinking', {'text': '步骤 %d。' % (i + 1)}, t)); t -= 10
        items.append(('tool_call', {'name': tool}, t)); t -= 10
        items.append(('tool_result', {'ok': True}, t)); t -= 10
        items.append(('text', {'role': 'assistant',
                               'text': '步骤 %d 完成。' % (i + 1)}, t)); t -= 5
    items.append(('final', {'text': '修复完成，回归通过。',
                            'evidence': ['tests/test_login.py:42',
                                         'pytest -q 12 passed']}, 60))
    ins_evts('csDONE', items)
    # ── done2：2 个步骤组（组间用 text 隔开防合并；数字与 csDONE 不同）──
    ins_chat('csDONE2', done_tid, '自检', 'developer', 'done', 'pass',
             iso(55), iso(5), 800, 300)
    ins_evts('csDONE2', [
        ('text', {'role': 'user', 'text': '执行自检。'}, 50),
        ('thinking', {'text': '跑用例。'}, 45), ('tool_call', {'name': 'run_tests'}, 40),
        ('tool_result', {'ok': True}, 35),
        ('text', {'role': 'assistant', 'text': '用例跑完，汇总。'}, 32),
        ('thinking', {'text': '汇总结果。'}, 30), ('tool_call', {'name': 'read_file'}, 25),
        ('tool_result', {'ok': True}, 20),
        ('final', {'text': '自检通过。', 'evidence': ['pytest -q 12 passed']}, 5)])
    con.commit()
    patch(done_tid, status='verified', current_step='')
    con.close()
    return run_tid, done_tid


def seed_chats_data():
    """v1.5.2 P3 造数（§13.6 A25–A28）：一个工单挂 8 个会话，覆盖各状态筛选。

    结束态 final 文本带明确「首句」（句号收尾），A26 抽查结论 == final 首句；
    无 final 的运行/排队/中断会话用于「状态描述」与 A27。含一条 pending（排队中）
    专门验证 R3.1 修复后的全覆盖（sum(四类)==全部）。会话/事件直插 sqlite
    （与 P1/P2 造数同法，不碰写入路径语义）。
    """
    d = http_json(BASE + '/api/traveler/demands',
                  {'title': '会话总览造数', 'body': 'v1.5.2 P3'})['data']
    ch_tid = http_json(BASE + '/api/traveler/tickets',
                       {'demand_id': d['id'], 'route': 'bugfix_v5',
                        'workspace': HOME})['data']['id']

    con = sqlite3.connect(os.path.join(HOME, 'traveler.db'), timeout=10)

    def ins_chat(cid, step, role, status, verdict, started, finished, tin=100, tout=60):
        con.execute('INSERT OR REPLACE INTO traveler_chat'
                    ' (id, ticket_id, step, role_id, status, verdict, started_at,'
                    '  finished_at, tokens_in, tokens_out)'
                    ' VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (cid, ch_tid, step, role, status, verdict, started, finished, tin, tout))

    def ins_evt(cid, seq, etype, payload, ts):
        con.execute('INSERT OR REPLACE INTO traveler_event'
                    ' (chat_id, seq, type, payload, ts) VALUES (?,?,?,?,?)',
                    (cid, seq, etype, json.dumps(payload, ensure_ascii=False), ts))

    for cid, step, role, verdict, fin in [
        ('csP1', '制作', 'developer', 'pass', '修复登录超时完成。回归全部通过。'),
        ('csP2', '自检', 'developer', 'pass', '自检用例全绿。准备送专检。'),
        ('csP3', '专检', 'inspector', 'pass', '专检验证通过。可收口。'),
        ('csNH', '制作', 'developer', 'need_human', '需要人工确认部署配置。请尽快处理。'),
        ('csFL', '制作', 'developer', 'fail', '单元测试未通过。需要修复。'),
    ]:
        ins_chat(cid, step, role, 'done', verdict,
                 '2026-11-03T11:00:00', '2026-11-03T11:01:00')
        ins_evt(cid, 1, 'text', {'role': 'user', 'text': '执行 ' + step}, '2026-11-03T11:00:00')
        ins_evt(cid, 2, 'final', {'text': fin}, '2026-11-03T11:01:00')
    # 中断（无 final → 结论兜底「—」）
    ins_chat('csIT', '制作', 'developer', 'interrupted', None,
             '2026-11-03T11:02:00', '2026-11-03T11:03:00')
    ins_evt('csIT', 1, 'text', {'role': 'user', 'text': '执行 制作'}, '2026-11-03T11:02:00')
    # 运行中（无 final → 「进行中：制作」）
    ins_chat('csRN', '制作', 'developer', 'running', None,
             '2026-11-03T11:04:00', '')
    ins_evt('csRN', 1, 'text', {'role': 'user', 'text': '执行 制作'}, '2026-11-03T11:04:00')
    # 排队中（无 final → 「排队中」；R3.1 修复后并入「进行中」筛选，验证全覆盖）
    ins_chat('csPD', '制作', 'developer', 'pending', None,
             '2026-11-03T11:05:00', '')
    ins_evt('csPD', 1, 'text', {'role': 'user', 'text': '执行 制作'}, '2026-11-03T11:05:00')
    con.commit()
    con.close()
    return ch_tid


def seed_chats_bulk():
    """P3「加载更多」截图造数：55 个 done/pass 会话，让「全部」总数 > 50 触发分页。"""
    d = http_json(BASE + '/api/traveler/demands',
                  {'title': '会话总览分页造数', 'body': 'v1.5.2 P3'})['data']
    tid = http_json(BASE + '/api/traveler/tickets',
                    {'demand_id': d['id'], 'route': 'bugfix_v5',
                     'workspace': HOME})['data']['id']
    con = sqlite3.connect(os.path.join(HOME, 'traveler.db'), timeout=10)
    for i in range(55):
        cid = 'csB%02d' % i
        con.execute('INSERT OR REPLACE INTO traveler_chat'
                    ' (id, ticket_id, step, role_id, status, verdict, started_at,'
                    '  finished_at, tokens_in, tokens_out) VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (cid, tid, '制作', 'developer', 'done', 'pass',
                     '2026-11-03T12:%02d:00' % (i % 60),
                     '2026-11-03T12:%02d:30' % (i % 60), 100, 60))
        con.execute('INSERT OR REPLACE INTO traveler_event'
                    ' (chat_id, seq, type, payload, ts) VALUES (?,?,?,?,?)',
                    (cid, 1, 'final',
                     json.dumps({'text': '批量会话 %d 完成。' % i}, ensure_ascii=False),
                     '2026-11-03T12:%02d:30' % (i % 60)))
    con.commit()
    con.close()


def seed_pool_data():
    """P4 造数（§14.8 A33–A43）：多项目需求 + 工单，覆盖 3/6 泳道、树分组、项目继承。"""
    dA1 = http_json(BASE + '/api/traveler/demands',
                    {'title': 'A-待排需求', 'project': '项目A', 'body': '待排正文'})['data']
    dA2 = http_json(BASE + '/api/traveler/demands',
                    {'title': 'A-已排需求', 'project': '项目A', 'body': '已排正文'})['data']
    tA2 = http_json(BASE + '/api/traveler/tickets',
                    {'demand_id': dA2['id'], 'route': 'bugfix_v5', 'workspace': HOME})['data']
    dB1 = http_json(BASE + '/api/traveler/demands',
                    {'title': 'B-待排需求', 'project': '项目B', 'body': '待排正文'})['data']
    tB1 = http_json(BASE + '/api/traveler/tickets',
                    {'demand_id': dB1['id'], 'route': 'bugfix_v5', 'workspace': HOME})['data']
    dB2 = http_json(BASE + '/api/traveler/demands',
                    {'title': 'B-已关需求', 'project': '项目B', 'body': '已关正文'})['data']
    http_json(BASE + '/api/traveler/demands/%s' % dB2['id'],
              {'status': 'closed'}, method='PATCH')
    dU1 = http_json(BASE + '/api/traveler/demands',
                    {'title': 'U-未分类需求', 'body': '未分类正文'})['data']
    return {'dA1': dA1, 'dA2': dA2, 'tA2': tA2, 'dB1': dB1, 'tB1': tB1,
            'dB2': dB2, 'dU1': dU1}


def ins_events_now(cid, items):
    """断言运行中向 cid 直插事件（items: [(type, payload, sec_ago)]）。

    独立连接、立即 commit 后关闭——svc 进程持库时未提交写锁会让对端
    append_events 撞 SQLITE_BUSY（v1.5.2 P1 A6 的教训，别退回）。
    """
    now = datetime.now()
    con = sqlite3.connect(os.path.join(HOME, 'traveler.db'), timeout=10)
    try:
        seq = con.execute('SELECT COALESCE(MAX(seq),0) FROM traveler_event'
                          ' WHERE chat_id=?', (cid,)).fetchone()[0]
        for typ, payload, sec_ago in items:
            seq += 1
            con.execute('INSERT INTO traveler_event (chat_id, seq, type, payload, ts)'
                        ' VALUES (?,?,?,?,?)',
                        (cid, seq, typ, json.dumps(payload, ensure_ascii=False),
                         (now - timedelta(seconds=sec_ago)).strftime('%Y-%m-%dT%H:%M:%S')))
        con.commit()
    finally:
        con.close()


class Page:
    """一个 CDP page target（Runtime.evaluate + Page.navigate，够用即可）。"""

    def __init__(self, url):
        info = http_json('http://127.0.0.1:%d/json/new' % CDP_PORT, method='PUT')
        import websockets.sync.client
        self.ws = websockets.sync.client.connect(info['webSocketDebuggerUrl'], max_size=None)
        self.target_id = info['id']
        self.rid = 0
        self.events = []
        self.send('Runtime.enable')
        self.send('Log.enable')
        self.send('Page.enable')
        self.send('Page.navigate', url=url)
        end = time.time() + 25
        while time.time() < end:
            try:
                cur = self.eval_js('location.href')
            except Exception:  # noqa: BLE001
                cur = ''
            if cur == url and self.eval_js('document.readyState') == 'complete':
                break
            time.sleep(0.2)
        # 关掉动画/过渡：headless 下 opacity 动画不推进，会把"已弹出"判成隐藏
        self.eval_js("(function(){var s=document.createElement('style');"
                     "s.textContent='*{animation:none !important;transition:none !important}';"
                     "document.head.appendChild(s); return 'ok';})()")
        time.sleep(0.9)

    def send(self, method, **params):
        self.rid += 1
        self.ws.send(json.dumps({'id': self.rid, 'method': method, 'params': params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get('id') == self.rid:
                if 'error' in msg:
                    raise RuntimeError('%s -> %s' % (method, msg['error']))
                return msg.get('result') or {}
            self.events.append(msg)

    def eval_js(self, expr):
        r = self.send('Runtime.evaluate', expression=expr, returnByValue=True)
        # 注意：CDP 响应是 {"result": {"result": <RemoteObject>, "exceptionDetails": ...}}，
        # send() 已经剥掉最外层，所以这里 r == {"result": <RemoteObject>, "exceptionDetails": ...}
        if r.get('exceptionDetails'):
            d = r['exceptionDetails']
            return 'EXC: ' + ((d.get('exception') or {}).get('description') or d.get('text') or '')
        return (r.get('result') or {}).get('value')

    def shot(self, path):
        """整页截图（v1.5.2 P1 交付物 5 张 PNG 用）。"""
        r = self.send('Page.captureScreenshot', format='png')
        with open(path, 'wb') as f:
            f.write(base64.b64decode(r['data']))
        return path

    def js_errors(self):
        errs = []
        for e in self.events:
            m = e.get('method')
            if m == 'Runtime.exceptionThrown':
                d = (e.get('params') or {}).get('exceptionDetails') or {}
                text = (d.get('exception') or {}).get('description') or d.get('text') or ''
                errs.append('uncaught: ' + str(text).splitlines()[0][:160])
            elif m == 'Log.entryAdded':
                p = (e.get('params') or {}).get('entry') or {}
                if p.get('level') == 'error' and 'favicon.ico' not in (p.get('url') or ''):
                    errs.append('log.error: %s' % p.get('text'))
            elif m == 'Runtime.consoleAPICalled':
                p = e.get('params') or {}
                if p.get('type') == 'error':
                    args = ' '.join(str((a.get('value') or a.get('description') or ''))
                                    for a in (p.get('args') or []))
                    errs.append('console.error: ' + args[:160])
        return errs

    def close(self):
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            urllib.request.urlopen('http://127.0.0.1:%d/json/close/%s' % (CDP_PORT, self.target_id),
                                   timeout=5).read()
        except Exception:  # noqa: BLE001
            pass


VISIBLE = ("(function(){var e=document.querySelector(%r); if(!e) return 'MISSING';"
           "var cs=getComputedStyle(e); var r=e.getBoundingClientRect();"
           "var shown=(cs.display!=='none'&&cs.visibility!=='hidden'&&Number(cs.opacity)>0.01"
           "&&r.width>0&&r.height>0);"
           "return shown?'VISIBLE':'HIDDEN['+cs.display+'|'+cs.visibility+'|'+cs.opacity+'|'"
           "+Math.round(r.width)+'x'+Math.round(r.height)+']';})()")


def vis(page, sel):
    return str(page.eval_js(VISIBLE % sel))


def click(page, sel):
    return page.eval_js("(function(){var e=document.querySelector(%r);"
                        "if(!e) return 'MISSING'; e.click(); return 'OK';})()" % sel)


def hover(page, sel):
    """真悬浮：把鼠标移到元素中心（触发 :hover；JS .click() 触发不了 hover）。"""
    r = page.eval_js("(function(){var e=document.querySelector(%r);"
                     "if(!e) return null; var r=e.getBoundingClientRect();"
                     "return {x:r.left+r.width/2, y:r.top+r.height/2};})()" % sel)
    if not isinstance(r, dict) or r.get('x') is None:
        return 'MISSING'
    page.send('Input.dispatchMouseEvent', type='mouseMoved', x=r['x'], y=r['y'])
    return 'OK'


def hover_away(page):
    """把鼠标移到视口左上角（离开任何树行）。"""
    page.send('Input.dispatchMouseEvent', type='mouseMoved', x=2, y=2)
    return 'OK'


def modal_cycle(page, name, open_expr, close_sel, overlay_sel):
    """开 → 可见；点 X → 隐藏；再开 → 点遮罩 → 隐藏。"""
    page.eval_js(open_expr)
    time.sleep(0.2)
    seen = vis(page, overlay_sel)
    rec(name + '-open', seen.startswith('VISIBLE'),
        'open=%s seen=%s' % (open_expr[:40], seen))
    click(page, close_sel)
    time.sleep(0.2)
    seen = vis(page, overlay_sel)
    rec(name + '-close-x', seen.startswith('HIDDEN'), 'close=%s seen=%s' % (close_sel, seen))
    page.eval_js(open_expr)
    time.sleep(0.2)
    click(page, overlay_sel)
    time.sleep(0.2)
    seen = vis(page, overlay_sel)
    rec(name + '-close-overlay', seen.startswith('HIDDEN'), 'overlay=%s seen=%s' % (overlay_sel, seen))


def main():
    global HOME, PROFILE, PORT, CDP_PORT, BASE
    ap = argparse.ArgumentParser(description='UI 行为冒烟（A20，真实浏览器）')
    ap.add_argument('--port', type=int, default=int(os.environ.get('UI_SMOKE_PORT', 18095)))
    ap.add_argument('--cdp-port', type=int, default=int(os.environ.get('UI_SMOKE_CDP_PORT', 9333)))
    ap.add_argument('--keep', action='store_true', help='保留临时数据根/浏览器 profile（排障用）')
    ap.add_argument('--shots', metavar='DIR', help='另存交付截图（P1 5 + P2 4 + P3 3 + P4 卡片墙 5 张）')
    args = ap.parse_args()
    PORT, CDP_PORT = args.port, args.cdp_port
    BASE = 'http://127.0.0.1:%d' % PORT

    try:
        import websockets  # noqa: F401
    except ImportError:
        print('SKIP: 需要 websockets（pip install websockets）')
        return 2
    edge_path = find_edge()
    if not edge_path:
        print('SKIP: 找不到 Edge/Chrome（可用 UI_SMOKE_BROWSER 指定可执行文件）')
        return 2

    root = tempfile.mkdtemp(prefix='traveler-ui-smoke-')
    HOME = os.path.join(root, 'home')
    PROFILE = os.path.join(root, 'edge-profile')
    os.makedirs(HOME)
    try:
        if not start_service():
            rec('service-boot', False, '服务没起来（看 %s/ui_smoke.svc.log）' % root)
            return 1
        tid = seed_data()
        if not start_browser(edge_path):
            rec('browser-boot', False, 'Edge headless 没起来')
            return 1

        pages = {
            'pool': BASE + '/traveler?tab=pool',
            'run-list': BASE + '/traveler?tab=run&stage=all',
            'ticket': BASE + '/traveler/ticket/' + tid,
            'roles': BASE + '/traveler?tab=roles',
        }
        ns = {'pool': 'window.__pool', 'run-list': 'document.querySelector(".tk-page")',
              'ticket': 'window.__tr', 'roles': 'window.__roles'}
        opened = {}
        for key, url in pages.items():
            p = Page(url)
            errs = p.js_errors()
            rec('no-js-error:%s' % key, not errs, '; '.join(errs[:2]) or 'clean')
            rec('namespace:%s' % key, bool(p.eval_js('!!(%s)' % ns[key])), ns[key])
            opened[key] = p
            if key == 'ticket':
                cnt = p.eval_js('document.querySelectorAll("#tr-awaiting-actions button").length')
                rec('banner-actions', (cnt or 0) >= 1, '决策按钮数=%s' % cnt)

        pool = opened['pool']
        modal_cycle(pool, 'pool-new', 'window.__pool.openNewDemand()',
                    '#pool-new-modal .am-modal-close', '#pool-new-modal')

        roles = opened['roles']
        modal_cycle(roles, 'roles-new', 'window.__roles.openNew()',
                    '#rl-new-modal .am-modal-close', '#rl-new-modal')

        tr = opened['ticket']
        modal_cycle(tr, 'tr-skip', "window.__tr.skip('制作')",
                    '#tr-skip-modal .am-modal-close', '#tr-skip-modal')
        modal_cycle(tr, 'tr-fail', 'window.__tr.openFail()',
                    '#tr-fail-modal .am-modal-close', '#tr-fail-modal')
        modal_cycle(tr, 'tr-resume', 'window.__tr.openResume()',
                    '#tr-resume-modal .am-modal-close', '#tr-resume-modal')

        # 全局 customConfirm：开 / 取消 / 点遮罩
        tr.eval_js("window.__uiConfirmResult=null;"
                   "customConfirm('测试确认').then(function(v){window.__uiConfirmResult=v;});")
        time.sleep(0.25)
        rec('confirm-open', vis(tr, '#custom-confirm-overlay').startswith('VISIBLE'), '')
        click(tr, '#cc-cancel')
        time.sleep(0.25)
        rec('confirm-cancel', vis(tr, '#custom-confirm-overlay').startswith('HIDDEN')
            and tr.eval_js('window.__uiConfirmResult') is False,
            'result=%s' % tr.eval_js('window.__uiConfirmResult'))
        tr.eval_js("customConfirm('再来一次')")
        time.sleep(0.25)
        click(tr, '#custom-confirm-overlay')
        time.sleep(0.25)
        rec('confirm-overlay-close', vis(tr, '#custom-confirm-overlay').startswith('HIDDEN'), '')

        # 真点一次决策按钮：服务端 attention 必须被解决（不是只变样式）
        tr.eval_js("document.querySelectorAll('#tr-awaiting-actions button')[0].click()")
        time.sleep(1.2)
        detail = http_json(BASE + '/api/traveler/tickets/%s' % tid).get('data') or {}
        rec('banner-decide-click', detail.get('awaiting_human') is None,
            'awaiting_human=%r' % (detail.get('awaiting_human'),))
        rec('no-js-error:after-click', not tr.js_errors(), '; '.join(tr.js_errors()[:2]) or 'clean')

        # ─── v1.5.2 P1：会话树泳道（A1–A11）+ 工单总览（A29–A32）────
        dev_tid, clean_tid = seed_summary_data()
        dev = Page(BASE + '/traveler/ticket/' + dev_tid)
        sum_dev = http_json(BASE + '/api/traveler/tickets/%s/summary' % dev_tid)['data']
        n_chats = len(sum_dev['chats'])
        n_all_chats = n_chats + 1  # + 主对话

        # A1 主线：菱形数 = 偏离(2) + 退回(1)；主线宽 2px
        marks = dev.eval_js("document.querySelectorAll('.tr-mark').length")
        line_w = dev.eval_js("(function(){var e=document.querySelector('.tr-root-line');"
                             "return e?getComputedStyle(e).width:'none';})()")
        rec('tree-a1-rootline', marks == 3 and line_w == '2px',
            'marks=%s(期待3) line=%s' % (marks, line_w))

        # A2 几何：虚线右端点落在目标点中心 ±1px；菱形中心同轴于主线 ±1px
        geo = str(dev.eval_js("""(function(){
          var rl=document.querySelector('.tr-root-line'); if(!rl) return 'NO';
          var rootX=rl.getBoundingClientRect().left+rl.getBoundingClientRect().width/2;
          var ok=0, bad=0, axis=true;
          document.querySelectorAll('.tr-links line').forEach(function(l){
            var dot=document.querySelector('.tr-dot[data-chat="'+l.getAttribute('data-to')+'"]');
            if(!dot){bad++;return;}
            var lr=l.getBoundingClientRect(), dr=dot.getBoundingClientRect();
            var dx=Math.abs(lr.right-(dr.left+dr.width/2));
            var dy=Math.abs((lr.top+lr.height/2)-(dr.top+dr.height/2));
            (dx<=1&&dy<=1)?ok++:bad++;
          });
          document.querySelectorAll('.tr-mark').forEach(function(m){
            var mr=m.getBoundingClientRect();
            if(Math.abs((mr.left+mr.width/2)-rootX)>1) axis=false;
          });
          return JSON.stringify({ok:ok,bad:bad,axis:axis});})()"""))
        g = json.loads(geo) if geo.startswith('{') else {'ok': 0, 'bad': 9, 'axis': False}
        rec('tree-a2-geometry', g['ok'] == 3 and g['bad'] == 0 and g['axis'],
            'links ok=%s bad=%s axis=%s' % (g['ok'], g['bad'], g['axis']))

        # A3 点数 == summary.chats 数
        dots = dev.eval_js("document.querySelectorAll('.tr-dot').length")
        rec('tree-a3-dots', dots == n_chats, 'dots=%s chats=%s' % (dots, n_chats))

        # A4 泳道 = 路线工序(5) + 计划外(2)；计划外带 is-extra
        lanes = dev.eval_js("document.querySelectorAll('.tr-lane-line').length")
        extras = dev.eval_js("document.querySelectorAll('.tr-lane-line.is-extra').length")
        rec('tree-a4-lanes', lanes == 7 and extras == 2,
            'lanes=%s(期待7) extras=%s(期待2)' % (lanes, extras))

        # A5 点第二个「制作」→ 恰 1 个 is-active；中栏切到该会话
        dev.eval_js("(function(){var ds=[].slice.call(document.querySelectorAll('.tr-dot'))"
                    ".filter(function(d){return (d.getAttribute('aria-label')||'').indexOf('制作 第2轮')>=0;});"
                    "if(ds.length)ds[0].click(); return ds.length;})()")
        time.sleep(0.4)
        act = dev.eval_js("(function(){var t=document.querySelector('.tr-center-title');"
                          "return {n:document.querySelectorAll('.tr-dot.is-active').length,"
                          "title:t?t.textContent:''};})()")
        rec('tree-a5-dot-click', act and act['n'] == 1 and '会话' in str(act.get('title')),
            'active=%s title=%r' % (act and act['n'], act and act.get('title')))

        # A6 点偏离菱形 → 打开主对话 + 定位高亮（is-flash 出现）
        dev.eval_js("(function(){var m=document.querySelector('.tr-mark.k-dev');"
                    "if(m)m.click(); return !!m;})()")
        time.sleep(0.8)
        mstate = dev.eval_js("(function(){var t=document.querySelector('.tr-center-title');"
                             "return {title:t?t.textContent:'',"
                             "flash:document.querySelectorAll('#tr-center .is-flash').length};})()")
        rec('tree-a6-mark-flash', mstate and '主对话' in str(mstate.get('title'))
            and (mstate.get('flash') or 0) >= 1,
            'title=%r flash=%s' % (mstate and mstate.get('title'), mstate and mstate.get('flash')))

        # A7 宽度边界：200→钳 220；600→钳 560；刷新后保持
        dev.eval_js('window.__tr.setTreeWidth(200)')
        w1 = dev.eval_js("document.getElementById('tr-tree-col').getBoundingClientRect().width")
        dev.eval_js('window.__tr.setTreeWidth(600)')
        w2 = dev.eval_js("document.getElementById('tr-tree-col').getBoundingClientRect().width")
        dev2 = Page(BASE + '/traveler/ticket/' + dev_tid)   # 新页面读 localStorage
        w3 = dev2.eval_js("document.getElementById('tr-tree-col').getBoundingClientRect().width")
        rec('tree-a7-clamp', w1 == 220 and w2 == 560 and w3 == 560,
            'w1=%s w2=%s reload=%s' % (w1, w2, w3))
        dev.close()

        # A8 <240 降级为列表：行数 == 会话数（含主对话），点一个不少
        dev2.eval_js('window.__tr.setTreeWidth(220)')
        time.sleep(0.2)
        nodes = dev2.eval_js("document.querySelectorAll('.tr-tree-node[data-chat]').length")
        dots0 = dev2.eval_js("document.querySelectorAll('.tr-dot').length")
        rec('tree-a8-degrade', nodes == n_all_chats and dots0 == 0,
            'rows=%s(期待%d) dots=%s' % (nodes, n_all_chats, dots0))
        dev2.eval_js('window.__tr.setTreeWidth(340)')
        time.sleep(0.2)

        # A9 打印媒体：无 separator 可见、右栏固定 360、lane 仍全渲染
        dev2.send('Emulation.setEmulatedMedia', media='print')
        time.sleep(0.3)
        pr = dev2.eval_js("(function(){var g=document.getElementById('tr-tree-grip'),"
                          "c=document.getElementById('tr-tree-col');"
                          "var vis=0;document.querySelectorAll('[role=separator]').forEach(function(s){"
                          "if(getComputedStyle(s).display!=='none')vis++;});"
                          "return {grip:getComputedStyle(g).display,"
                          "w:getComputedStyle(c).width,"
                          "lanes:document.querySelectorAll('.tr-lane-line').length,"
                          "seps:vis};})()")
        dev2.send('Emulation.setEmulatedMedia', media='')
        time.sleep(0.2)
        rec('tree-a9-print', pr and pr['grip'] == 'none' and pr['w'] == '360px'
            and pr['lanes'] == 7 and pr['seps'] == 0,
            'grip=%s w=%s lanes=%s seps=%s' % (pr and pr.get('grip'), pr and pr.get('w'),
                                               pr and pr.get('lanes'), pr and pr.get('seps')))

        # A10 键盘：聚焦 separator → 方向键 ±10，aria-valuenow 同步
        kv = dev2.eval_js("(function(){var g=document.getElementById('tr-tree-grip');"
                          "g.focus();"
                          "var before=g.getAttribute('aria-valuenow');"
                          "g.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft',bubbles:true}));"
                          "var after=g.getAttribute('aria-valuenow');"
                          "var w=getComputedStyle(document.getElementById('tr-tree-col')).width;"
                          "return {b:before,a:after,w:w};})()")
        dev2.eval_js('window.__tr.setTreeWidth(340)')
        rec('tree-a10-keyboard', kv and int(kv['a']) == int(kv['b']) + 10
            and kv['w'] == str(int(kv['b']) + 10) + 'px',
            'before=%s after=%s w=%s' % (kv and kv['b'], kv and kv['a'], kv and kv['w']))

        # A11 干净工单：页面无紫色偏离/红色退回元素（剥掉脚本样式后查类名）
        clean = Page(BASE + '/traveler/ticket/' + clean_tid)
        body_txt = str(clean.eval_js("(function(){var c=document.body.cloneNode(true);"
                                     "c.querySelectorAll('script,style').forEach(function(n){n.remove();});"
                                     "return c.innerHTML;})()"))
        rec('tree-a11-clean', all(t not in body_txt for t in
                                  ('tr-mark', 'is-extra', 'tr-tree-deviate', 'v-fail', 'ov-dev')),
            'len=%d 无偏离/退回痕迹=%s' % (len(body_txt),
                                          all(t not in body_txt for t in
                                              ('tr-mark', 'is-extra', 'tr-tree-deviate', 'v-fail'))))

        # A29 执行中总览：卡片数 == 会话数；当前列 is-current；未开始卡灰虚线
        dev2.eval_js("(function(){var o=document.getElementById('tr-overview');"
                     "o.open=true; if(window.__tr) window.__tr.drawOvLinks();})()")
        time.sleep(0.3)
        ov = dev2.eval_js("(function(){return {cards:document.querySelectorAll('.ov-card').length,"
                          "cur:document.querySelectorAll('.ov-lane.is-current').length,"
                          "idle:document.querySelectorAll('.ov-card.is-idle').length};})()")
        rec('ov-a29-running', ov and ov['cards'] == n_chats and ov['cur'] == 1 and ov['idle'] == 1,
            'cards=%s(期待%d) current=%s idle=%s' % (ov and ov['cards'], n_chats,
                                                     ov and ov['cur'], ov and ov['idle']))

        # A30 连线：n-1 条正交折线，端点贴卡片边 ±1px；含紫偏离/红退回
        ovgeo = str(dev2.eval_js("""(function(){
          var svg=document.getElementById('ov-links'), wrap=document.getElementById('ov-lanes');
          if(!svg) return 'NO';
          var wr=wrap.getBoundingClientRect(), sr=svg.getBoundingClientRect();
          var pols=[].slice.call(svg.querySelectorAll('polyline'));
          var ok=0, bad=0, dev=0, rew=0;
          pols.forEach(function(p){
            if(p.classList.contains('ov-dev'))dev++;
            if(p.classList.contains('ov-rework'))rew++;
            var a=document.querySelector('.ov-card[data-chat="'+p.getAttribute('data-from')+'"]');
            var b=document.querySelector('.ov-card[data-chat="'+p.getAttribute('data-to')+'"]');
            if(!a||!b){bad++;return;}
            var ra=a.getBoundingClientRect(), rb=b.getBoundingClientRect();
            var pts=p.getAttribute('points').split(' ');
            var p1=pts[0].split(','), p2=pts[pts.length-1].split(',');
            var x1=parseFloat(p1[0])+sr.left, y1=parseFloat(p1[1])+sr.top;
            var x2=parseFloat(p2[0])+sr.left, y2=parseFloat(p2[1])+sr.top;
            var aOk=Math.abs(y1-ra.bottom)<=1 && x1>=ra.left-1 && x1<=ra.right+1;
            var bOk=Math.abs(y2-rb.top)<=1 && x2>=rb.left-1 && x2<=rb.right+1;
            (aOk&&bOk)?ok++:bad++;
          });
          return JSON.stringify({n:pols.length,ok:ok,bad:bad,dev:dev,rew:rew});})()"""))
        og = json.loads(ovgeo) if ovgeo.startswith('{') else {}
        rec('ov-a30-links', og.get('n') == n_chats - 1 and og.get('bad') == 0
            and og.get('dev') == 2 and og.get('rew') == 1,
            'n=%s ok=%s bad=%s dev=%s rework=%s' % (og.get('n'), og.get('ok'),
                                                    og.get('bad'), og.get('dev'), og.get('rew')))

        # A31 卡片整卡可点 → /traveler/chat/<id>；可聚焦
        focusable = dev2.eval_js("(function(){var c=document.querySelector('.ov-card');"
                                 "if(!c) return 'NO'; c.focus();"
                                 "return document.activeElement===c;})()")
        dev2.eval_js("(function(){var c=document.querySelector('.ov-card'); if(c)c.click();})()")
        time.sleep(0.8)
        loc = dev2.eval_js('location.pathname')
        rec('ov-a31-card-link', focusable is True and loc == '/traveler/chat/csD1',
            'focusable=%s loc=%s' % (focusable, loc))

        # A32 已结束总览：顶条六要素（结果/总耗时/tokens/工具/偏离/退回/独立检验）
        clean.eval_js("(function(){var o=document.getElementById('tr-overview'); o.open=true;})()")
        time.sleep(0.3)
        top = str(clean.eval_js("(function(){var t=document.querySelector('.ov-top');"
                                "return t?t.textContent:'';})()"))
        cards2 = clean.eval_js("document.querySelectorAll('.ov-card').length")
        rec('ov-a32-ended', all(k in top for k in
                                ('已通过', '总耗时', 'tokens', '工具', '偏离', '退回', '独立检验'))
            and cards2 == 5,
            'top=%r cards=%s' % (top[:90], cards2))

        # ── 交付截图（P1 树/总览，须在 P2 的 A22 重启 svc 之前拍：重启后
        #    dev_tid 的 running 主对话会被启动恢复逻辑 reap 成 interrupted）──
        if args.shots:
            os.makedirs(args.shots, exist_ok=True)
            dev2.send('Emulation.setEmulatedMedia', media='')
            shots = Page(BASE + '/traveler/ticket/' + dev_tid)
            # 三栏布局 750 视口装不下（右栏在横向滚动区外）：截图用桌面视口
            shots.send('Emulation.setDeviceMetricsOverride',
                       width=1440, height=960, deviceScaleFactor=1, mobile=False)
            time.sleep(0.5)

            def shot_when(marker_js, path, timeout=8):
                """等右栏真渲染出 marker（loadAll 异步完成）再截，防骨架同帧。"""
                end = time.time() + timeout
                while time.time() < end:
                    if shots.eval_js(marker_js):
                        break
                    time.sleep(0.3)
                time.sleep(0.3)
                shots.shot(path)

            shots.eval_js('window.__tr.setTreeWidth(340)')
            shot_when("document.querySelectorAll('.tr-dot').length >= 6"
                      " && document.querySelectorAll('.tr-mark').length >= 3",
                      os.path.join(args.shots, '01-tree-lanes.png'))
            shots.eval_js('window.__tr.setTreeWidth(220)')
            shot_when("document.querySelectorAll('.tr-tree-node[data-chat]').length >= 7"
                      " && document.querySelectorAll('.tr-dot').length === 0",
                      os.path.join(args.shots, '02-tree-list.png'))
            shots.eval_js('window.__tr.setTreeWidth(360)')
            shot_when("document.querySelectorAll('.tr-dot').length >= 6",
                      os.path.join(args.shots, '03-tree-wide.png'))
            shots.eval_js("(function(){var o=document.getElementById('tr-overview');"
                          "o.open=true; if(window.__tr) window.__tr.drawOvLinks();})()")
            shot_when("document.querySelectorAll('.ov-card').length >= 6",
                      os.path.join(args.shots, '04-overview-open.png'))
            pshot = Page(BASE + '/traveler/ticket/%s/print' % dev_tid)
            pshot.send('Emulation.setDeviceMetricsOverride',
                       width=1440, height=960, deviceScaleFactor=1, mobile=False)
            time.sleep(0.4)
            pshot.shot(os.path.join(args.shots, '05-print-swimlane.png'))
            pshot.close()
            shots.close()
            print('[shots] P1 %s' % args.shots)

        # ─── v1.5.2 P2：会话详情页两态（§12.6 A15–A24）───
        seed_detail_data()

        def wait_js(page, expr, timeout=10):
            end = time.time() + timeout
            while time.time() < end:
                try:
                    if page.eval_js(expr):
                        return True
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(0.3)
            return False

        def api_events(cid):
            return http_json(BASE + '/api/traveler/chats/%s/events?limit=10000'
                             % cid)['data']

        # A17 实时态：#cl-status.is-running；已跑/最后活动每秒变；当前步骤 is-doing
        rp = Page(BASE + '/traveler/chat/csRUN')
        wait_js(rp, "document.querySelectorAll('#cl-events [data-seq]').length >= 8")
        t1 = rp.eval_js("(function(){var e=document.getElementById('cl-elapsed'),"
                        "a=document.getElementById('cl-act');"
                        "return {run:!!document.querySelector('#cl-status.is-running'),"
                        "el:e?e.textContent:'',act:a?a.textContent:'',"
                        "doing:document.querySelectorAll('#cl-events .is-doing').length};})()")
        time.sleep(1.6)
        t2 = rp.eval_js("(function(){var e=document.getElementById('cl-elapsed'),"
                        "a=document.getElementById('cl-act');"
                        "return {el:e?e.textContent:'',act:a?a.textContent:''};})()")
        rec('chat-a17-running', bool(t1) and t1['run'] and t1['doing'] >= 1
            and bool(t2) and t2['el'] != t1['el'] and t2['act'] != t1['act'],
            'run=%s doing=%s 已跑 %r→%r 活动 %r→%r'
            % (t1 and t1['run'], t1 and t1['doing'], t1 and t1['el'],
               t2 and t2['el'], t1 and t1['act'], t2 and t2['act']))

        # A15 只追加：等 6s（≥2 个轮询周期）→ [data-seq] 只增、先前节点仍
        # isConnected（插 text 先闭合尾组，再开新步骤组 → 出现新顶层节点）
        rp.eval_js("window.__hold=document.querySelector('#cl-events [data-seq]')")
        n0 = rp.eval_js("document.querySelectorAll('#cl-events [data-seq]').length")
        s0 = rp.eval_js('window.__cl.lastSeq')
        ins_events_now('csRUN', [
            ('text', {'role': 'assistant', 'text': '第 8 步完成，继续。'}, 1),
            ('thinking', {'text': '增量插入的思考'}, 0),
            ('tool_call', {'name': 'read_file'}, 0)])
        time.sleep(6)
        n1 = rp.eval_js("document.querySelectorAll('#cl-events [data-seq]').length")
        s1 = rp.eval_js('window.__cl.lastSeq')
        held = rp.eval_js('window.__hold && window.__hold.isConnected')
        rec('chat-a15-append', n1 > n0 and s1 > s0 and held is True,
            'nodes %s→%s lastSeq %s→%s heldConnected=%s' % (n0, n1, s0, s1, held))

        # A16 贴底跟随：滚顶后来新事件位置不变；#cl-new 显示 N 条新；点击贴底清零
        rp.eval_js("document.getElementById('cl-body').scrollTop = 0")
        top0 = rp.eval_js("document.getElementById('cl-body').scrollTop")
        ins_events_now('csRUN', [
            ('text', {'role': 'assistant', 'text': 'A16 批次：上翻时来新事件'}, 1),
            ('thinking', {'text': 'A16 思考'}, 0),
            ('tool_call', {'name': 'edit_file'}, 0)])
        time.sleep(5)
        top1 = rp.eval_js("document.getElementById('cl-body').scrollTop")
        nb = rp.eval_js("(function(){var b=document.getElementById('cl-new');"
                        "return {hidden:!b||b.hidden, txt:b?b.textContent:''};})()")
        rp.eval_js("(function(){var b=document.getElementById('cl-new');"
                   "if(b&&!b.hidden)b.click();})()")
        time.sleep(0.4)
        nb2 = rp.eval_js("(function(){var b=document.getElementById('cl-body');"
                         "var n=document.getElementById('cl-new');"
                         "return {near:b.scrollHeight-b.scrollTop-b.clientHeight<60,"
                         "hidden:!n||n.hidden};})()")
        rec('chat-a16-newbelow', top1 == top0 and bool(nb) and not nb['hidden']
            and '3 条新' in str(nb['txt']) and bool(nb2) and nb2['near'] and nb2['hidden'],
            'scrollTop %s→%s btn=%r after=%r' % (top0, top1, nb and nb['txt'], nb2))

        if args.shots:
            rp.send('Emulation.setDeviceMetricsOverride',
                    width=1440, height=960, deviceScaleFactor=1, mobile=False)
            time.sleep(0.5)
            rp.shot(os.path.join(args.shots, '06-chat-running.png'))

        # A22 断线：停服务 3.5s → is-offline + "连接中断"；期间直插事件，
        # 重启后（reap 会把 csRUN 置 interrupted → 页面转结束态并全量重取）
        # 新事件自动补上，不需要手动刷新
        sA = rp.eval_js('window.__cl.lastSeq')
        stop_service()
        time.sleep(3.5)
        off = rp.eval_js("(function(){var s=document.getElementById('cl-status');"
                         "return !!s && s.classList.contains('is-offline') &&"
                         "((document.getElementById('cl-state')||{}).textContent"
                         ".indexOf('连接中断')>=0);})()")
        ins_events_now('csRUN', [
            ('text', {'role': 'assistant', 'text': '断线期间产生的事件'}, 0),
            ('thinking', {'text': '断线期间的思考'}, 0)])
        start_service()
        ok22 = wait_js(rp, 'window.__cl.lastSeq >= %d' % (sA + 2), timeout=15)
        sB = rp.eval_js('window.__cl.lastSeq')
        rec('chat-a22-offline', off is True and ok22,
            'offline=%s lastSeq %s→%s' % (off, sA, sB))
        rp.close()

        # A18 结束态：结论卡首屏可见 + 摘要行 4 个数字 + 过程默认折叠 + 只读
        dp = Page(BASE + '/traveler/chat/csDONE')
        wait_js(dp, "document.getElementById('cl-conclusion') && document.getElementById('cl-fold')")
        a18 = dp.eval_js("""(function(){
          var c=document.getElementById('cl-conclusion').getBoundingClientRect();
          var s=document.getElementById('cl-summary');
          var nums=(s?s.textContent:'').match(/\\d+(?:\\.\\d+)?/g)||[];
          return {vis:c.top>=0 && c.bottom<=innerHeight,
                  nums:nums.length,
                  foldOpen:document.getElementById('cl-fold').open,
                  cancel:!!document.getElementById('cl-cancel'),
                  /* R2.2：判可见性而非 hidden 属性（display:flex 会覆盖 [hidden] 的 UA 样式） */
                  statusbar:getComputedStyle(document.getElementById('cl-status')).display!=='none',
                  composer:getComputedStyle(document.getElementById('cl-composer')).display!=='none',
                  ro:(document.querySelector('.cl-readonly')||{}).textContent||''};})()""")
        rec('chat-a18-done', bool(a18) and a18['vis'] and a18['nums'] >= 4
            and a18['foldOpen'] is False and not a18['cancel']
            and not a18['statusbar'] and not a18['composer'] and '只读' in a18['ro'],
            'vis=%s nums=%s foldOpen=%s cancel=%s statusbar=%s composer=%s ro=%r'
            % (a18 and a18['vis'], a18 and a18['nums'], a18 and a18['foldOpen'],
               a18 and a18['cancel'], a18 and a18['statusbar'],
               a18 and a18['composer'], a18 and a18['ro']))

        if args.shots:
            dp.send('Emulation.setDeviceMetricsOverride',
                    width=1440, height=960, deviceScaleFactor=1, mobile=False)
            time.sleep(0.5)
            dp.shot(os.path.join(args.shots, '07-chat-done-folded.png'))
            dp.eval_js("(function(){var f=document.getElementById('cl-fold'); if(f)f.open=true;})()")
            time.sleep(0.3)
            dp.shot(os.path.join(args.shots, '08-chat-done-open.png'))

        # A19 导出：文件名含 chat id；内容含结论卡文字（结论+证据）与 ≥3 个步骤标题
        dp.eval_js('window.__clExport=null')
        dp.eval_js("(function(){var b=document.getElementById('cl-export'); if(b)b.click();})()")
        time.sleep(0.3)
        ex = dp.eval_js("(function(){var e=window.__clExport||{};"
                        "return {name:e.name||'', md:e.md||'',"
                        "steps:((e.md||'').match(/^### /gm)||[]).length};})()")
        rec('chat-a19-export', bool(ex) and 'csDONE' in ex['name']
            and '修复完成' in ex['md'] and '证据' in ex['md'] and ex['steps'] >= 3,
            'name=%r steps=%s 结论在文=%s'
            % (ex and ex['name'], ex and ex['steps'], ex and ('修复完成' in ex['md'])))

        # A21 打印：无按钮/输入/折叠控件（summary 藏起且内容已展开）；结论卡首屏
        dp.send('Emulation.setEmulatedMedia', media='print')
        time.sleep(0.4)
        a21 = dp.eval_js("""(function(){
          function vis(sel){var el=document.querySelector(sel);if(!el)return false;
            var r=el.getBoundingClientRect();   // 父容器 display:none 时子元素
            return r.width>0 && r.height>0       // 自身 computed display 仍是原值，
              && getComputedStyle(el).display!=='none';}  // 必须用盒尺寸判（见文件头注 3）
          var c=document.getElementById('cl-conclusion').getBoundingClientRect();
          return {exportBtn:vis('#cl-export'), back:vis('#cl-back'), cmp:vis('#cl-cmp'),
                  foldSummary:vis('#cl-fold > summary'),
                  rawSummary:vis('.cl-step-raw > summary'),
                  concl:c.top>=0 && c.bottom<=innerHeight,
                  stepsShown:document.querySelectorAll('#cl-steps .cl-step-line').length};})()""")
        if args.shots:
            dp.shot(os.path.join(args.shots, '09-chat-print.png'))
        dp.send('Emulation.setEmulatedMedia', media='')
        time.sleep(0.2)
        rec('chat-a21-print', bool(a21) and not a21['exportBtn'] and not a21['back']
            and not a21['cmp'] and not a21['foldSummary'] and not a21['rawSummary']
            and a21['concl'] and a21['stepsShown'] >= 3,
            '按钮=%s/%s/%s 折叠控件=%s/%s 结论首屏=%s 步骤可见=%s'
            % (a21 and a21['exportBtn'], a21 and a21['back'], a21 and a21['cmp'],
               a21 and a21['foldSummary'], a21 and a21['rawSummary'],
               a21 and a21['concl'], a21 and a21['stepsShown']))
        dp.close()

        # A23 对比上一轮：csD4（制作第 2 轮）可对比，展开并排两段结论；
        # csD1（第 1 轮）无上一轮 → disabled
        cp = Page(BASE + '/traveler/chat/csD4')
        wait_js(cp, "document.getElementById('cl-cmp')")
        cp.eval_js("(function(){var b=document.getElementById('cl-cmp');"
                   "if(b&&!b.disabled)b.click();})()")
        time.sleep(0.3)
        c4 = cp.eval_js("(function(){var box=document.getElementById('cl-cmp-box');"
                        "return {dis:document.getElementById('cl-cmp').disabled,"
                        "txt:(box&&!box.hidden)?box.textContent:''};})()")
        cp.close()
        c1p = Page(BASE + '/traveler/chat/csD1')
        wait_js(c1p, "document.getElementById('cl-cmp')")
        d1dis = c1p.eval_js("document.getElementById('cl-cmp').disabled")
        c1p.close()
        rec('chat-a23-compare', bool(c4) and not c4['dis']
            and '修改完成' in c4['txt'] and '重做完成' in c4['txt'] and d1dis is True,
            'csD4 dis=%s 双段=%s csD1 dis=%s'
            % (c4 and c4['dis'],
               c4 and ('修改完成' in c4['txt'] and '重做完成' in c4['txt']), d1dis))

        # A24 折叠行数字 == 实际步数/工具调用数（两条数据数字不同 → 不是写死）
        def fold_numbers(cid):
            p = Page(BASE + '/traveler/chat/' + cid)
            wait_js(p, "document.getElementById('cl-fold')")
            txt = str(p.eval_js("(document.querySelector('#cl-fold > summary')||"
                                "{textContent:''}).textContent"))
            evs = api_events(cid)
            steps, tools, prev_step = 0, 0, False
            for ev in evs:
                is_step = ev['type'] in ('thinking', 'tool_call', 'tool_result')
                if is_step and not prev_step:
                    steps += 1
                prev_step = is_step
                if ev['type'] == 'tool_call':
                    tools += 1
            m = re.search(r'(\d+)\s*步\s*·\s*(\d+)\s*次工具调用', txt)
            nums = (int(m.group(1)), int(m.group(2))) if m else None
            dom = p.eval_js("document.querySelectorAll('#cl-steps .cl-step-line').length")
            p.close()
            return nums, (steps, tools), dom

        f1, real1, dom1 = fold_numbers('csDONE')
        f2, real2, dom2 = fold_numbers('csDONE2')
        rec('chat-a24-folddigits', f1 == real1 and f2 == real2 and f1[0] == dom1
            and f2[0] == dom2 and f1 != f2,
            'csDONE %s==%s(dom %s)；csDONE2 %s==%s(dom %s)'
            % (f1, real1, dom1, f2, real2, dom2))

        # ─── P3 会话总览（A25–A28） ─────────────────────────
        seed_chats_data()

        def chats_rows_and_chip(p):
            rows = p.eval_js("document.querySelectorAll('.chats-row').length")
            chip = p.eval_js("(function(){var b=document.querySelector('.chats-chip.is-active b');"
                             "return b?b.textContent.trim():null;})()")
            return rows, chip

        # A25 行数 == API total == chips 当前筛选计数（切筛选后仍相等）
        # R3.1 全覆盖校验：sum(四个筛选计数) == 全部计数（互斥且不重不漏，09 原则 2）
        a25_ok, a25_det = True, []
        api_counts = http_json(BASE + '/api/traveler/chats?status=all')['data']['counts']
        for st in ('all', 'attention', 'running', 'failed', 'done'):
            p = Page(BASE + '/traveler?tab=chats&status=' + st)
            rows, chip = chats_rows_and_chip(p)
            p.close()
            api_total = http_json(BASE + '/api/traveler/chats?status=' + st)['data']['total']
            ok = chip is not None and int(chip) == api_total == rows
            a25_ok = a25_ok and ok
            a25_det.append('%s=%s/%s/%s' % (st, rows, chip, api_total))
        sum_four = sum(api_counts.get(k, 0) for k in ('attention', 'running', 'failed', 'done'))
        a25_ok = a25_ok and (sum_four == api_counts.get('all', 0))
        a25_det.append('sum=%s/all=%s' % (sum_four, api_counts.get('all', 0)))
        rec('chat-a25-counts', a25_ok, ' '.join(a25_det))

        # A26 结论 == final 首句；无 final 显示状态描述（不空白、不出现乱码）
        p = Page(BASE + '/traveler?tab=chats')
        concl = p.eval_js("(function(){return Array.from(document.querySelectorAll('.chats-conclusion-text'))"
                          ".map(function(e){return e.textContent.trim();});})()")
        desc = p.eval_js("(function(){return Array.from(document.querySelectorAll('.chats-conclusion-desc'))"
                         ".map(function(e){return e.textContent.trim();});})()")
        p.close()
        has_concl = all(x in concl for x in ('修复登录超时完成', '自检用例全绿', '专检验证通过'))
        ok_desc = all(d and (d.startswith('进行中') or d.startswith('排队中') or d == '—')
                      for d in desc)
        rec('chat-a26-conclusion', has_concl and ok_desc,
            'concl样本=%s desc=%s' % (has_concl, desc))

        # A27 点「待我处理」：无已完成/运行中/排队中混入；全为 need_human/fail/interrupted
        p = Page(BASE + '/traveler?tab=chats&status=attention')
        info = p.eval_js("(function(){return Array.from(document.querySelectorAll('.chats-row')).map(function(r){"
                         "var st=r.querySelector('.chats-cell [class*=st-]');"
                         "var v=r.querySelector('.chats-cell [class*=v-]');"
                         "return {st: st?st.className:'', v: v?v.className:''};});})()")
        p.close()
        a27_ok = len(info) >= 1 and all(
            ('st-done' not in i['st'] and 'st-run' not in i['st'] and 'st-wait' not in i['st'])
            and ('v-need_human' in i['v'] or 'v-fail' in i['v'] or 'st-alert' in i['st'])
            for i in info)
        rec('chat-a27-attention', a27_ok, 'info=%s' % info)

        # A28 行链接 + 详情页面包屑「会话」回跳（带 from/status/offset；无 query 兜底）
        lp = Page(BASE + '/traveler?tab=chats&status=attention&offset=0')
        link = lp.eval_js("(function(){var a=document.querySelector('.chats-row-link');"
                          "return a?a.getAttribute('href'):null;})()")
        lp.close()
        ok_link = bool(link) and link.startswith('/traveler/chat/') \
            and 'from=chats&status=attention&offset=0' in link
        crumb = back_active = back_off = crumb2 = None
        if link:
            dp = Page(BASE + link)
            wait_js(dp, "document.querySelector('.cl-crumbs a[href*=\"tab=chats\"]')")
            crumb = dp.eval_js("(function(){var a=document.querySelector('.cl-crumbs a[href*=\"tab=chats\"]');"
                               "return a?a.getAttribute('href'):null;})()")
            dp.close()
            bp = Page(BASE + crumb)
            back_active = bp.eval_js("(function(){var a=document.querySelector('.chats-chip.is-active');"
                                     "return a?a.textContent.trim():'';})()")
            back_off = bp.eval_js("window.__chats ? window.__chats.offset : -1")
            bp.close()
        dp2 = Page(BASE + '/traveler/chat/csP1')
        crumb2 = dp2.eval_js("(function(){var a=document.querySelector('.cl-crumbs a[href*=\"tab=chats\"]');"
                             "return a?a.getAttribute('href'):null;})()")
        dp2.close()
        a28_ok = ok_link and crumb == '/traveler?tab=chats&status=attention&offset=0' \
            and bool(back_active) and '待我处理' in back_active and back_off == 0 \
            and crumb2 == '/traveler?tab=chats'
        rec('chat-a28-backlink', a28_ok,
            'link=%s crumb=%s back=%r/off=%s fallback=%s'
            % (link, crumb, back_active, back_off, crumb2))

        # 截图（P3 全部 / 待我处理 / 加载更多）
        if args.shots:
            os.makedirs(args.shots, exist_ok=True)
            seed_chats_bulk()

            def chat_shot(url, path, wait_expr):
                sp = Page(url)
                sp.send('Emulation.setDeviceMetricsOverride', width=1440, height=960,
                        deviceScaleFactor=1, mobile=False)
                time.sleep(0.4)
                if wait_expr:
                    wait_js(sp, wait_expr, timeout=8)
                sp.shot(path)
                sp.close()

            chat_shot(BASE + '/traveler?tab=chats',
                      os.path.join(args.shots, '10-chats-all.png'),
                      "document.querySelectorAll('.chats-row').length >= 50")
            chat_shot(BASE + '/traveler?tab=chats&status=attention',
                      os.path.join(args.shots, '11-chats-attention.png'),
                      "document.querySelectorAll('.chats-row').length >= 1")
            chat_shot(BASE + '/traveler?tab=chats&status=all&offset=50',
                      os.path.join(args.shots, '12-chats-more.png'),
                      "document.querySelectorAll('.chats-row').length >= 1")
            print('[shots] P3 %s' % args.shots)

        # ─── v1.5.2 P4：需求池/工单卡片墙 + 项目关联本地文件夹（§14.8 A33–A43）───
        sd = seed_pool_data()
        J = json.dumps

        # A33 需求池：树节点计数==该节点卡片数；泳道 3 列（空列也渲染）；列内卡片和==筛选后需求数
        pp = Page(BASE + '/traveler?tab=pool')
        wait_js(pp, "document.querySelectorAll('.pool-card').length >= 5")
        a33 = pp.eval_js("(function(){"
                         "var cards=[].slice.call(document.querySelectorAll('.pool-card'));"
                         "var lanes=document.querySelectorAll('.pool-lane').length;"
                         "var colSum=0;document.querySelectorAll('.pool-lane').forEach(function(l){"
                         "colSum+=l.querySelectorAll('.pool-card:not(.hidden)').length;});"
                         "var treeOk=true,det=[];"
                         "document.querySelectorAll('#pool-tree .pool-tree-node').forEach(function(n){"
                         "var key=n.getAttribute('data-node');var cnt=parseInt(n.getAttribute('data-count')||'0',10);var exp=0;"
                         "if(key==='all'){exp=cards.length;}"
                         "else if(key.indexOf('project:')===0){var p=n.getAttribute('data-project');exp=cards.filter(function(c){return c.getAttribute('data-project')===p;}).length;}"
                         "else if(key.indexOf('demand:')===0){var id=n.getAttribute('data-demand');exp=cards.filter(function(c){return c.getAttribute('data-id')===id;}).length;}"
                         "if(cnt!==exp){treeOk=false;det.push(key+'='+cnt+'/'+exp);}});"
                         "return {lanes:lanes,cards:cards.length,visible:document.querySelectorAll('.pool-card:not(.hidden)').length,colSum:colSum,treeOk:treeOk,det:det.join(';')};"
                         "})()")
        rec('a33',
            isinstance(a33, dict) and a33['lanes'] == 3 and a33['treeOk']
            and a33['colSum'] == a33['visible'] == a33['cards'],
            'lanes=%s cards=%s colSum=%s treeOk=%s det=%s'
            % (a33 and a33.get('lanes'), a33 and a33.get('cards'),
               a33 and a33.get('colSum'), a33 and a33.get('treeOk'), a33 and a33.get('det')))
        total_pool_cards = (a33 or {}).get('cards', 0)

        # A35 点树节点：只过滤卡片、列数不变、URL 记 node=；点「全部项目」恢复
        pp.eval_js("(function(){var n=document.querySelector('#pool-tree .pool-tree-node[data-node=\"project:项目A\"]');if(n)n.click();return !!n;})()")
        time.sleep(0.4)
        a35 = pp.eval_js("(function(){return {lanes:document.querySelectorAll('.pool-lane').length,"
                         "visible:document.querySelectorAll('.pool-card:not(.hidden)').length,"
                         "node:new URL(location.href).searchParams.get('node')};})()")
        pp.eval_js("(function(){var n=document.querySelector('#pool-tree .pool-tree-node[data-node=\"all\"]');if(n)n.click();return !!n;})()")
        time.sleep(0.4)
        a35r = pp.eval_js("(function(){return {visible:document.querySelectorAll('.pool-card:not(.hidden)').length,"
                          "node:new URL(location.href).searchParams.get('node')};})()")
        rec('a35', isinstance(a35, dict) and a35['lanes'] == 3 and a35['visible'] == 2
            and a35['node'] == 'project:项目A'
            and isinstance(a35r, dict) and a35r['visible'] == total_pool_cards and not a35r['node'],
            'lanes=%s visible=%s/%s node=%s' % (a35 and a35.get('lanes'), a35 and a35.get('visible'),
                                                a35r and a35r.get('visible'), a35 and a35.get('node')))

        # ─── v1.5.4 左树改版（A1–A4）───
        # A1 量计算样式：项目行 height 34±1 / radius 12；depth1 padding-left 20 / depth2 32
        a1 = pp.eval_js("(function(){"
                        "var p=document.querySelector('#pool-tree .tree-proj');"
                        "var l=document.querySelector('#pool-tree .pool-tree-node[data-demand]');"
                        "if(!p||!l) return null;"
                        "var pc=getComputedStyle(p), lc=getComputedStyle(l);"
                        "return {ph:Math.round(parseFloat(pc.height)), pr:pc.borderRadius, ppl:pc.paddingLeft,"
                        "lpl:lc.paddingLeft, lh:Math.round(parseFloat(lc.height))};})()")
        rec('tree-a1-geometry',
            a1 and 33 <= a1['ph'] <= 35 and a1['pr'] == '12px' and a1['ppl'] == '20px'
            and a1['lpl'] == '32px' and a1['lh'] == 32,
            'proj h=%s r=%s pl=%s leaf pl=%s h=%s'
            % (a1 and a1['ph'], a1 and a1['pr'], a1 and a1['ppl'], a1 and a1['lpl'], a1 and a1['lh']))

        # A2 悬浮：项目行 folder 隐去、chevron 出现；移开恢复
        hover(pp, '#pool-tree .tree-proj')
        time.sleep(0.25)
        a2h = pp.eval_js("(function(){var p=document.querySelector('#pool-tree .tree-proj');"
                         "return {f:getComputedStyle(p.querySelector('.tree-folder-icon')).display,"
                         "c:getComputedStyle(p.querySelector('.tree-chevron')).display};})()")
        hover_away(pp)
        time.sleep(0.25)
        a2r = pp.eval_js("(function(){var p=document.querySelector('#pool-tree .tree-proj');"
                         "return {f:getComputedStyle(p.querySelector('.tree-folder-icon')).display,"
                         "c:getComputedStyle(p.querySelector('.tree-chevron')).display};})()")
        rec('tree-a2-hover',
            a2h and a2h['f'] == 'none' and a2h['c'] != 'none'
            and a2r and a2r['f'] != 'none' and a2r['c'] == 'none',
            'hover folder=%s chevron=%s leave folder=%s chevron=%s'
            % (a2h and a2h['f'], a2h and a2h['c'], a2r and a2r['f'], a2r and a2r['c']))

        # A3 点图标槽：折叠→子级 display:none、箭头不转；再点恢复→箭头转 90°；刷新持久化
        def tree_disp(page):
            return page.eval_js("(function(){var p=document.querySelector('#pool-tree .tree-proj');"
                                "var g=p.nextElementSibling;"
                                "return {disp:getComputedStyle(g).display, open:p.classList.contains('is-open')};})()")

        def tree_rotated(page):
            hover(page, '#pool-tree .tree-proj')
            time.sleep(0.15)
            r = page.eval_js("(function(){var p=document.querySelector('#pool-tree .tree-proj');"
                             "var t=getComputedStyle(p.querySelector('.tree-chevron')).transform;"
                             "return (t!=='none'&&t.indexOf('1, -1')>=0);})()")
            hover_away(page)
            return r

        pp.eval_js("(function(){var s=document.querySelector('#pool-tree .tree-proj .tree-slot');if(s)s.click();return !!s;})()")
        time.sleep(0.35)
        a3c = tree_disp(pp)
        a3cr = tree_rotated(pp)
        pp.eval_js("(function(){var s=document.querySelector('#pool-tree .tree-proj .tree-slot');if(s)s.click();return !!s;})()")
        time.sleep(0.35)
        a3e = tree_disp(pp)
        a3er = tree_rotated(pp)
        pp.eval_js("(function(){var s=document.querySelector('#pool-tree .tree-proj .tree-slot');if(s)s.click();return !!s;})()")
        time.sleep(0.35)
        pp2 = Page(BASE + '/traveler?tab=pool')
        wait_js(pp2, "document.querySelectorAll('.pool-card').length >= 5")
        a3p = tree_disp(pp2)
        pp2.close()
        rec('tree-a3-collapse',
            a3c and a3c['disp'] == 'none' and not a3c['open'] and not a3cr
            and a3e and a3e['disp'] != 'none' and a3e['open'] and a3er
            and a3p and a3p['disp'] == 'none' and not a3p['open'],
            'collapse disp=%s open=%s rot=%s | expand disp=%s open=%s rot=%s | reload disp=%s open=%s'
            % (a3c and a3c['disp'], a3c and a3c['open'], a3cr,
               a3e and a3e['disp'], a3e and a3e['open'], a3er,
               a3p and a3p['disp'], a3p and a3p['open']))

        # A4 点项目行行体：过滤生效、URL node=、列数不变；且不折叠（点行体≠折叠）
        pp.eval_js("(function(){var p=document.querySelector('#pool-tree .tree-proj');"
                   "if(p.nextElementSibling.classList.contains('is-collapsed')){p.querySelector('.tree-slot').click();} return 1;})()")
        time.sleep(0.35)
        pp.eval_js("(function(){var p=document.querySelector('#pool-tree .tree-proj');p.click();return !!p;})()")
        time.sleep(0.4)
        a4 = pp.eval_js("(function(){var p=document.querySelector('#pool-tree .tree-proj');"
                        "var g=p.nextElementSibling;"
                        "return {lanes:document.querySelectorAll('.pool-lane').length,"
                        "visible:document.querySelectorAll('.pool-card:not(.hidden)').length,"
                        "node:new URL(location.href).searchParams.get('node'),"
                        "collapsed:g.classList.contains('is-collapsed'),"
                        "open:p.classList.contains('is-open')};})()")
        rec('tree-a4-filter',
            a4 and a4['lanes'] == 3 and a4['node'] == 'project:项目A'
            and a4['visible'] == 2 and not a4['collapsed'] and a4['open'],
            'lanes=%s node=%s visible=%s collapsed=%s open=%s'
            % (a4 and a4['lanes'], a4 and a4['node'], a4 and a4['visible'],
               a4 and a4['collapsed'], a4 and a4['open']))

        # ─── v1.5.4 P2（O1 段头 + O2 线稿图标）───
        # A5 段头：两页各恰 1 个 .tree-section；文本含「项目」；数字==项目行数；高 36±1、字号 12px
        tp5 = Page(BASE + '/traveler?tab=run&stage=all')
        wait_js(tp5, "document.querySelector('#tk-tree .tree-section') !== null")

        def sec_state(page, tree_sel, node_sel):
            return page.eval_js("(function(){var s=document.querySelector(%r+' .tree-section');"
                                "if(!s) return null; var c=getComputedStyle(s);"
                                "var cnt=s.querySelector('.tree-section-count');"
                                "return {n:document.querySelectorAll(%r+' .tree-section').length,"
                                "txt:s.textContent, cnt:cnt?cnt.textContent:'',"
                                "rows:document.querySelectorAll(%r).length,"
                                "h:Math.round(parseFloat(c.height)), fs:c.fontSize};})()"
                                % (tree_sel, tree_sel, node_sel))

        def a5_ok(r):
            return (isinstance(r, dict) and r['n'] == 1 and '项目' in r['txt']
                    and r['cnt'] == str(r['rows'])
                    and 35 <= r['h'] <= 37 and r['fs'] == '12px')

        a5p = sec_state(pp, '#pool-tree', '#pool-tree .pool-tree-node[data-project]')
        a5t = sec_state(tp5, '#tk-tree', '#tk-tree .tk-tree-node[data-project]')
        rec('tree-a5-section', a5_ok(a5p) and a5_ok(a5t),
            'pool n=%s txt=%s cnt=%s/%s h=%s fs=%s | tk n=%s txt=%s cnt=%s/%s h=%s fs=%s'
            % (a5p and a5p['n'], a5p and a5p['txt'].strip(), a5p and a5p['cnt'], a5p and a5p['rows'],
               a5p and a5p['h'], a5p and a5p['fs'],
               a5t and a5t['n'], a5t and a5t['txt'].strip(), a5t and a5t['cnt'], a5t and a5t['rows'],
               a5t and a5t['h'], a5t and a5t['fs']))

        # A6 线稿图标：.tree-folder-icon 的 fill=none 且 stroke≠none（两页）
        a6p = pp.eval_js("(function(){var i=document.querySelector('#pool-tree .tree-folder-icon');"
                         "if(!i) return null; var c=getComputedStyle(i);"
                         "return {f:c.fill, s:c.stroke};})()")
        a6t = tp5.eval_js("(function(){var i=document.querySelector('#tk-tree .tree-folder-icon');"
                          "if(!i) return null; var c=getComputedStyle(i);"
                          "return {f:c.fill, s:c.stroke};})()")
        tp5.close()

        def a6_ok(r):
            return isinstance(r, dict) and r['f'] == 'none' and r['s'] != 'none'

        rec('tree-a6-outline', a6_ok(a6p) and a6_ok(a6t),
            'pool fill=%s stroke=%s | tk fill=%s stroke=%s'
            % (a6p and a6p['f'], a6p and a6p['s'], a6t and a6t['f'], a6t and a6t['s']))

        # A36 点需求卡开抽屉（不跳页）；键盘 Enter 同效（原生 button/a）
        click(pp, '.pool-card[data-id="%s"]' % sd['dA1']['id'])
        time.sleep(0.4)
        a36d = pp.eval_js("(function(){var d=document.getElementById('pool-drawer');"
                          "var c=document.querySelector('.pool-card[data-id=\"%s\"]');"
                          "return {drawer:d?d.textContent:'',tag:c?c.tagName.toLowerCase():'x'};})()" % sd['dA1']['id'])
        a36_drawer_ok = isinstance(a36d, dict) and (sd['dA1']['id'] in (a36d.get('drawer') or '')) and a36d.get('tag') == 'button'

        # A37 抽屉改标题+项目保存 → PATCH 200；左树/卡片/项目徽标三处同步
        pp.eval_js("window.__pool.openEdit()")
        time.sleep(0.2)
        pp.eval_js("(function(){document.getElementById('pool-edit-title').value='A-待排-改';"
                   "document.getElementById('pool-edit-project').value='项目X';"
                   "document.getElementById('pool-edit-body').value='改后正文';})()")
        pp.eval_js("window.__pool.submitEdit()")
        time.sleep(0.7)
        a37 = pp.eval_js("(function(){var c=document.querySelector('.pool-card[data-id=\"%s\"]');"
                         "var t=document.querySelector('#pool-tree .pool-tree-node[data-project=\"项目X\"]');"
                         "return {cardTitle:c?c.querySelector('.pool-card-title').textContent:'',"
                         "cardProj:c?c.getAttribute('data-project'):'',treeX:!!t,"
                         "drawer:document.getElementById('pool-drawer').textContent};})()" % sd['dA1']['id'])
        rec('a37',
            isinstance(a37, dict) and a37['cardTitle'] == 'A-待排-改' and a37['cardProj'] == '项目X'
            and a37['treeX'] and 'A-待排-改' in (a37.get('drawer') or ''),
            'cardTitle=%s cardProj=%s treeX=%s' % (a37 and a37.get('cardTitle'), a37 and a37.get('cardProj'), a37 and a37.get('treeX')))

        # A38 关闭/重开：卡片在「已关闭」与原列间移动，数据不丢
        pp.eval_js("window.__pool.toggleStatus()")
        time.sleep(0.7)
        a38a = pp.eval_js("(function(){var c=document.querySelector('.pool-card[data-id=\"%s\"]');return c?c.getAttribute('data-status'):null;})()" % sd['dA1']['id'])
        pp.eval_js("window.__pool.toggleStatus()")
        time.sleep(0.7)
        a38b = pp.eval_js("(function(){var c=document.querySelector('.pool-card[data-id=\"%s\"]');return c?c.getAttribute('data-status'):null;})()" % sd['dA1']['id'])
        rec('a38', a38a == 'closed' and a38b == 'pool',
            'closed=%s reopen=%s' % (a38a, a38b))

        # A41 关联文件夹保存：树节点出文件夹图标+路径；projects.yaml 多一条；刷新保持
        pp.eval_js("window.__pool.openLinkFolder()")
        time.sleep(0.2)
        pp.eval_js("(function(){document.getElementById('pool-link-project').value='项目A';"
                   "document.getElementById('pool-link-path').value=%s;})()" % J(HOME))
        pp.eval_js("window.__pool.submitFolder()")
        time.sleep(0.7)
        a41 = pp.eval_js("(function(){var h=%s;return Array.from(document.querySelectorAll('#pool-tree .pool-tree-folder')).some(function(f){return f.getAttribute('title')===h;});})()" % J(HOME))
        projs41 = http_json(BASE + '/api/traveler/projects')['data']
        pp2 = Page(BASE + '/traveler?tab=pool')
        wait_js(pp2, "document.querySelectorAll('.pool-card').length >= 5")
        a41r = pp2.eval_js("(function(){var h=%s;return Array.from(document.querySelectorAll('#pool-tree .pool-tree-folder')).some(function(f){return f.getAttribute('title')===h;});})()" % J(HOME))
        pp2.close()
        rec('a41', bool(a41) and any(p['name'] == '项目A' and p['path'] == HOME for p in projs41) and bool(a41r),
            'treeFolder=%s projects=%d refresh=%s' % (bool(a41), len(projs41), bool(a41r)))

        # A42 非法路径（相对）拒且不写文件；校验按钮红灯原因
        pp.eval_js("window.__pool.openLinkFolder()")
        time.sleep(0.2)
        pp.eval_js("(function(){document.getElementById('pool-link-project').value='项目B';"
                   "document.getElementById('pool-link-path').value='相对/路径';})()")
        pp.eval_js("window.__pool.checkFolder()")
        time.sleep(0.4)
        a42h = pp.eval_js("(function(){var h=document.getElementById('pool-check-hint');return {cls:h.className,text:h.textContent};})()")
        before42 = http_json(BASE + '/api/traveler/projects')['data']
        pp.eval_js("window.__pool.submitFolder()")
        time.sleep(0.5)
        after42 = http_json(BASE + '/api/traveler/projects')['data']
        rec('a42',
            isinstance(a42h, dict) and 'red' in (a42h.get('cls') or '') and '绝对路径' in (a42h.get('text') or '')
            and len(after42) == len(before42) and not any(p['name'] == '项目B' for p in after42),
            'hint=%s/%s before=%d after=%d' % (a42h and a42h.get('cls'), a42h and a42h.get('text'),
                                               len(before42), len(after42)))

        # A43 该项目下排工单：确认执行弹窗 workspace 预填该路径；解除关联后不预填
        click(pp, '.pool-card[data-id="%s"]' % sd['dA2']['id'])
        time.sleep(0.4)
        a43pre = pp.eval_js("(function(){var w=document.getElementById('pool-d-workspace');return w?w.value:'';})()")
        http_json(BASE + '/api/traveler/projects/' + urllib.parse.quote('项目A'), method='DELETE')
        pp.eval_js("window.__pool.reload()")
        time.sleep(0.6)
        click(pp, '.pool-card[data-id="%s"]' % sd['dA2']['id'])
        time.sleep(0.4)
        a43after = pp.eval_js("(function(){var w=document.getElementById('pool-d-workspace');return w?w.value:'';})()")
        rec('a43', a43pre == HOME and a43after == '',
            'prefill=%r after=%r' % (a43pre, a43after))
        pp.close()

        # A34 工单：泳道 6 列；树节点计数==项目下工单数；改需求 project → 工单树跟随
        tp = Page(BASE + '/traveler?tab=run&stage=all')
        wait_js(tp, "document.querySelectorAll('.tk-row').length >= 2")
        a34 = tp.eval_js("(function(){"
                         "var cards=[].slice.call(document.querySelectorAll('.tk-row'));"
                         "var lanes=document.querySelectorAll('.tk-lane').length;"
                         "var treeOk=true,det=[];"
                         "document.querySelectorAll('#tk-tree .tk-tree-node[data-project]').forEach(function(n){"
                         "var p=n.getAttribute('data-project');var cnt=parseInt(n.getAttribute('data-count')||'0',10);"
                         "var exp=cards.filter(function(c){return c.getAttribute('data-project')===p;}).length;"
                         "if(cnt!==exp){treeOk=false;det.push(p+'='+cnt+'/'+exp);}});"
                         "return {lanes:lanes,cards:cards.length,treeOk:treeOk,det:det.join(';')};})()")

        # A36 工单卡进工单页；Enter 同效（原生 a）
        a36t = tp.eval_js("(function(){var c=document.querySelector('.tk-row[data-id=\"%s\"]');return {tag:c?c.tagName.toLowerCase():'x',href:c?c.getAttribute('href'):''};})()" % sd['tA2']['id'])
        click(tp, '.tk-row[data-id="%s"]' % sd['tA2']['id'])
        time.sleep(0.9)
        a36loc = tp.eval_js('location.pathname')
        a36_ticket_ok = isinstance(a36t, dict) and a36t['tag'] == 'a' and a36loc == '/traveler/ticket/' + sd['tA2']['id']
        tp.close()

        # A34 继承：改 dA2 需求 project → 工单树分类跟随
        http_json(BASE + '/api/traveler/demands/%s' % sd['dA2']['id'],
                  {'project': '项目C'}, method='PATCH')
        tp2 = Page(BASE + '/traveler?tab=run&stage=all')
        wait_js(tp2, "document.querySelectorAll('.tk-row').length >= 2")
        follow = tp2.eval_js("(function(){var n=document.querySelector('#tk-tree .tk-tree-node[data-project=\"项目C\"]');return n?n.getAttribute('data-count'):null;})()")
        tp2.close()
        rec('a34', isinstance(a34, dict) and a34['lanes'] == 6 and a34['treeOk'] and a34['cards'] >= 2 and follow == '1',
            'lanes=%s cards=%s treeOk=%s follow=%s det=%s' % (a34 and a34.get('lanes'), a34 and a34.get('cards'),
                                                              a34 and a34.get('treeOk'), follow, a34 and a34.get('det')))
        rec('a36', a36_drawer_ok and a36_ticket_ok,
            'drawerTag=%s ticketTag=%s path=%s' % ('button' if a36_drawer_ok else '?', a36t and a36t.get('tag'), a36loc))

        # A39 全站无「删除」按钮 + 实体 DELETE 405 + projects DELETE 200（仅删映射）
        def del_code(url):
            try:
                http_json(url, method='DELETE')
                return 200
            except urllib.error.HTTPError as e:
                return e.code

        pp3 = Page(BASE + '/traveler?tab=pool')
        wait_js(pp3, "document.querySelectorAll('.pool-card').length >= 5")
        no_del_pool = pp3.eval_js("(function(){return Array.from(document.querySelectorAll('button')).every(function(b){return b.textContent.indexOf('删除')<0;});})()")
        pp3.close()
        rl3 = Page(BASE + '/traveler?tab=run&stage=all')
        wait_js(rl3, "document.querySelectorAll('.tk-row').length >= 2")
        no_del_run = rl3.eval_js("(function(){return Array.from(document.querySelectorAll('button')).every(function(b){return b.textContent.indexOf('删除')<0;});})()")
        rl3.close()
        codes = {}
        for ent in ('demands', 'tickets', 'chats', 'roles', 'routes'):
            codes[ent] = del_code(BASE + '/api/traveler/' + ent)
        http_json(BASE + '/api/traveler/projects', {'name': '临时项目', 'path': HOME}, method='POST')
        proj_del = del_code(BASE + '/api/traveler/projects/' + urllib.parse.quote('临时项目'))
        rec('a39',
            bool(no_del_pool) and bool(no_del_run) and all(v == 405 for v in codes.values()) and proj_del == 200,
            'noDelPool=%s noDelRun=%s codes=%s projDel=%s' % (no_del_pool, no_del_run, codes, proj_del))

        # A40 角色 PUT 200 角色数不变；非法 id → 400
        roles_before = http_json(BASE + '/api/traveler/roles')['data']
        rid = roles_before[0]['id'] if roles_before else 'x'
        put_ok = http_json(BASE + '/api/traveler/roles/%s' % rid,
                           {'name': roles_before[0].get('name', 'x')}, method='PUT')
        roles_after = http_json(BASE + '/api/traveler/roles')['data']

        inv_resp = http_json(BASE + '/api/traveler/roles/' + urllib.parse.quote('非法'),
                             {'name': 'x'}, method='PUT')
        inv_code = inv_resp.get('code') if isinstance(inv_resp, dict) else None
        rec('a40', put_ok and put_ok.get('code') == 200
            and len(roles_after) == len(roles_before) and inv_code == 400,
            'put=%s roles=%d/%d invalid=%s' % (put_ok and put_ok.get('code'),
                                               len(roles_before), len(roles_after), inv_code))

        # ── 交付截图（P4 卡片墙 5 张：§14.9 第 3 条）──
        # 上面 A37/A41/A43 已把 sd 改乱（dA1→项目X、项目A 映射删除），截图用干净造数 sd2
        if args.shots:
            os.makedirs(args.shots, exist_ok=True)
            sd2 = seed_pool_data()

            def open_wide(url, wait_expr):
                s = Page(url)
                s.send('Emulation.setDeviceMetricsOverride',
                       width=1440, height=960, deviceScaleFactor=1, mobile=False)
                time.sleep(0.4)
                wait_js(s, wait_expr, timeout=8)
                return s

            # 13：需求池（按项目分组，左树 + 3 泳道）
            s = open_wide(BASE + '/traveler?tab=pool',
                          "document.querySelectorAll('.pool-card').length >= 5")
            s.shot(os.path.join(args.shots, '13-pool-grouped.png'))
            # 14：点「项目A」过滤后（列数不变，只滤卡片）
            s.eval_js("(function(){var n=document.querySelector('#pool-tree .pool-tree-node[data-node=\"project:项目A\"]');"
                      "if(n)n.click();return !!n;})()")
            time.sleep(0.5)
            s.shot(os.path.join(args.shots, '14-pool-filtered.png'))
            s.close()

            # 15：关联文件夹弹窗（项目A + 合法路径）
            s = open_wide(BASE + '/traveler?tab=pool',
                          "document.querySelectorAll('.pool-card').length >= 5")
            s.eval_js("window.__pool.openLinkFolder()")
            time.sleep(0.3)
            s.eval_js("(function(){document.getElementById('pool-link-project').value='项目A';"
                      "document.getElementById('pool-link-path').value=%s;})()" % J(HOME))
            time.sleep(0.2)
            s.shot(os.path.join(args.shots, '15-pool-link-folder.png'))
            s.close()

            # 16：需求抽屉编辑态（点卡开抽屉 → openEdit）
            s = open_wide(BASE + '/traveler?tab=pool',
                          "document.querySelectorAll('.pool-card').length >= 5")
            s.eval_js("(function(){var c=document.querySelector('.pool-card[data-id=\"%s\"]');"
                      "if(c)c.click();return !!c;})()" % sd2['dA1']['id'])
            time.sleep(0.5)
            s.eval_js("window.__pool.openEdit()")
            time.sleep(0.4)
            s.shot(os.path.join(args.shots, '16-pool-drawer-edit.png'))
            s.close()

            # 17：工单卡片墙（6 列泳道）
            s = open_wide(BASE + '/traveler?tab=run&stage=all',
                          "document.querySelectorAll('.tk-row').length >= 2")
            s.shot(os.path.join(args.shots, '17-run-6lane.png'))
            s.close()

            print('[shots] P4 %s' % args.shots)

        dev2.close()
        clean.close()

        for p in opened.values():
            p.close()
        return finish()
    finally:
        stop_browser()
        stop_service()
        if args.keep:
            print('[keep] %s' % root)
        else:
            shutil.rmtree(root, ignore_errors=True)


def finish():
    bad = [n for n, ok in results if not ok]
    print('=' * 66)
    print('RESULT: %d checks, %d failed%s' % (len(results), len(bad),
                                              (' -> ' + ', '.join(bad)) if bad else ''))
    print('VERDICT:', 'PASS' if not bad else 'FAIL')
    return 0 if not bad else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    finally:
        stop_browser()
        stop_service()
