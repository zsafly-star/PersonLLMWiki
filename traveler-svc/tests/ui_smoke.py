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
    ap.add_argument('--shots', metavar='DIR', help='另存 5 张交付截图（v1.5.2 P1 §11.7）')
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
            print('[shots] %s' % args.shots)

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
