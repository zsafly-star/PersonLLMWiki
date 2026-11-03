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
import json
import os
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
