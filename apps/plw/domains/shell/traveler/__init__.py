"""随工单同源代理蓝图（v1.6.0 P1 R1.1：302 → 服务端代理）。

traveler 子系统独立为 traveler-svc（本仓 traveler-svc/ 目录，自包含服务，
默认 http://127.0.0.1:8091，见 Config.TRAVELER_SVC_URL）。PLW 侧 v1.6.0
起不再 302 跳转（302 会让 iframe 跨源：壳读不到 DOM、CSS 不能共享、
fetch 被 CORS 拦），改为**同源服务端代理**：

- /traveler、/traveler/<path:sub>：页面路由。ensure_svc()（探活失败先
  按需拉起一次，TRAVELER_SVC_AUTOSTART=0 关闭）→ 可达则代理透传；
  仍不可达 → 200 兜底 HTML（带 reason，说明为什么没起来）。
- /traveler/static/<path:sub>：svc 静态资源（app.css / tr-events.js 等）。
  svc 侧真实路径是 /static/<sub>，此处剥掉 /traveler 前缀转发。
- /api/traveler/<path:sub>、/api/ops/<path:sub>：API 代理，**不触发
  拉起**（避免 fetch 触发 spawn）；连接失败 → 502 JSON，由调用方兜底。
- /api/traveler/svc_hint：版本一致性提示（v1.5.3），保留本地不透传
  （Werkzeug 静态规则优先于 <path:sub> 通配）。

SSE（Content-Type 含 text/event-stream）用 stream_with_context 流式
透传（D2：详情页"正在思考"依赖首字节尽快到达，不许 read() 后整体返回）。

历史数据不迁移删除：PLW 库 traveler_chat/traveler_event/traveler_run
三张旧表保留不动，数据迁出用 traveler-svc/tools/import_from_plw.py。
"""
import os
from urllib.parse import quote

from flask import Blueprint, Response, jsonify, redirect, request, stream_with_context

import requests

from config import Config
from domains.shell.traveler.svc import ensure_svc, pending_hint

traveler_bp = Blueprint('traveler', __name__)

# 代理转发时保留的请求头（hop-by-hop 头一律不转）
_PROXY_REQ_HEADERS = ('Content-Type', 'Accept', 'Authorization',
                      'X-Requested-With')
# 代理回传时透传的响应头（Content-Type 单独走 content_type 参数）
_PROXY_RESP_HEADERS = ('Content-Disposition',)

_API_METHODS = ['GET', 'POST', 'PUT', 'DELETE', 'PATCH']

# 连接/发起超时 5s；读超时分流（§10 复核 O6）：
# - SSE 候选（Accept 含 text/event-stream，或 /events 端点）读不限时
#   （长连接不能掐；EventSource 必发该 Accept，代理原样转发）；
# - 其余（普通 API/页面/静态）读超时 30s——上游僵死时不许永久挂住。
# 响应侧的流式分流仍按 Content-Type 判（D2），此处只影响超时。
_TIMEOUT_SSE = (5.0, None)
_TIMEOUT_FAST = (5.0, 30.0)


def _read_timeout():
    accept = request.headers.get('Accept', '')
    if 'text/event-stream' in accept or request.path.endswith('/events'):
        return _TIMEOUT_SSE
    return _TIMEOUT_FAST


def _svc_alive():
    """探活（保留为模块级入口，供旧调用方/测试引用）。"""
    from domains.shell.traveler.svc import svc_alive
    return svc_alive()


def _svc_url(path_with_query):
    """拼接目标 URL：保路径与 query（request.full_path 末尾可能带 ?，剥掉）。"""
    target = Config.TRAVELER_SVC_URL.rstrip('/') + path_with_query
    return target[:-1] if target.endswith('?') else target


_FALLBACK_HTML = (
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">'
    '<title>随工单服务未启动</title>'
    '<style>body{font-family:"Microsoft YaHei UI",system-ui,sans-serif;'
    'background:#F8FAFC;color:#1E293B;display:flex;align-items:center;'
    'justify-content:center;height:100vh;margin:0}'
    '.card{background:#fff;border:1px solid #E2E8F0;border-radius:12px;'
    'padding:32px 40px;max-width:480px;text-align:center}'
    'code{background:#F1F5F9;border-radius:6px;padding:2px 8px;font-size:13px}'
    'h1{font-size:17px;margin:0 0 12px}p{font-size:13px;color:#475569;'
    'line-height:1.8;margin:6px 0}</style></head><body><div class="card">'
    '<h1>随工单已独立为 traveler-svc，当前未启动</h1>'
    '<p>未自动拉起原因：<code>%(reason)s</code></p>'
    '<p>随工单子系统自 v1.5.0 起独立运行，可手动在仓库根目录执行：</p>'
    '<p><code>cd traveler-svc &amp;&amp; python -m app</code></p>'
    '<p>默认地址 <code>%(url)s</code>（可用 TRAVELER_SVC_URL 配置），'
    '启动后刷新本页即可。</p>'
    '<p>历史数据导入：<code>python tools/import_from_plw.py</code></p>'
    '</div></body></html>'
)


def _proxy(target=None):
    """同源代理核心：转发 method/Content-Type/body，回传 status 与
    Content-Type；SSE 流式透传；上游连接失败 → 502 JSON。

    target=None 时按 request.full_path（保路径与 query）拼接目标 URL。
    """
    url = target if target is not None else _svc_url(request.full_path)
    headers = {k: request.headers[k] for k in _PROXY_REQ_HEADERS
               if k in request.headers}
    body = request.get_data(cache=False) or None
    try:
        upstream = requests.request(
            method=request.method, url=url, headers=headers, data=body,
            stream=True, allow_redirects=False, timeout=_read_timeout())
    except requests.RequestException:
        return jsonify({'code': 502,
                        'msg': 'traveler-svc 不可达（代理连接失败）'}), 502

    ct = upstream.headers.get('Content-Type', 'application/octet-stream')
    if 'text/event-stream' in ct:
        def _stream():
            try:
                for chunk in upstream.iter_content(chunk_size=None):
                    if chunk:
                        yield chunk
            finally:
                upstream.close()
        resp = Response(stream_with_context(_stream()),
                        status=upstream.status_code, content_type=ct)
    else:
        resp = Response(upstream.content, status=upstream.status_code,
                        content_type=ct)
        upstream.close()
    for k in _PROXY_RESP_HEADERS:
        if k in upstream.headers:
            resp.headers[k] = upstream.headers[k]
    return resp


def _redirect_to_app(sub):
    """R5e 302 切流（§22.2 / 裁决 §22.0.1）：返回 302 目标 str 或 None（透传）。

    只拦 GET 页面路径（forward_page 仅注册 GET）；/api/**、静态、打印页、
    pool（legacy island #2）均透传。TRAVELER_LEGACY_REDIRECT=0 时整体关闭
    （A10 线上回滚开关）。
    """
    if os.environ.get('TRAVELER_LEGACY_REDIRECT', '1') == '0':
        return None

    tab = request.args.get('tab')
    ticket = request.args.get('ticket')

    # 主入口 /traveler（无子路径）
    if not sub:
        if tab is None:
            return '/app/run'          # Q1(a)：无 tab 默认落地 run（有意改 pool 语义）
        if tab == 'run':
            if ticket:
                return '/app/run?ticket=' + quote(ticket, safe='')
            return '/app/run'
        if tab == 'roles':
            return '/app/roles'
        if tab == 'chats':
            return '/app/chats'
        if tab == 'routes':
            return '/app/routes'
        return None                    # tab=pool 及其它未知 tab → 透传

    # 打印页优先保留（200 透传）
    if sub.endswith('/print'):
        return None
    # 快捷路径（Q3：消双重 302）
    if sub == 'routes':
        return '/app/routes'
    if sub == 'roles':
        return '/app/roles'
    # 工单详情 /traveler/ticket/<id>
    if sub.startswith('ticket/') and '/' not in sub[len('ticket/'):]:
        tid = sub[len('ticket/'):]
        if tid:
            return '/app/run?ticket=' + quote(tid, safe='')
        return None
    # 会话详情 /traveler/chat/<id>
    if sub.startswith('chat/') and '/' not in sub[len('chat/'):]:
        cid = sub[len('chat/'):]
        if cid:
            return '/app/chat/' + quote(cid, safe='')
        return None
    # 其它未知路径 → 透传（避免误伤）
    return None


@traveler_bp.route('/traveler')
@traveler_bp.route('/traveler/<path:sub>')
def forward_page(sub=''):
    target = _redirect_to_app(sub)
    if target:
        return redirect(target, code=302)
    alive, _started, detail = ensure_svc()
    if not alive:
        return _FALLBACK_HTML % {'url': Config.TRAVELER_SVC_URL,
                                 'reason': detail}, 200
    return _proxy()


@traveler_bp.route('/traveler/static/<path:sub>')
def forward_static(sub=''):
    """svc 静态资源代理：svc 真实路径是 /static/<sub>，剥掉 /traveler 前缀。"""
    return _proxy(Config.TRAVELER_SVC_URL.rstrip('/') + '/static/' + sub)


@traveler_bp.route('/api/traveler/<path:sub>', methods=_API_METHODS)
@traveler_bp.route('/api/ops/<path:sub>', methods=_API_METHODS)
def forward_api(sub=''):
    """API 代理：不触发拉起（fetch 不该引起 spawn）；不可达 → 502 JSON。"""
    return _proxy()


@traveler_bp.route('/api/traveler/svc_hint')
def svc_hint():
    """版本一致性提示（v1.5.3）：只读当前提示，**不触发拉起**。"""
    return jsonify({'code': 200, 'data': {'hint': pending_hint()}})


__all__ = ['traveler_bp']
