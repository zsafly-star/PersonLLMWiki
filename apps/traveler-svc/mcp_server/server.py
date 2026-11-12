"""MCP Streamable HTTP 传输（v1.5.0 P2 · R2.1，D12 鉴权）。

- `POST /mcp`：initialize / ping / tools/list / tools/call；
  无 id 的 notification → 202 空体；错误码 -32700/-32600/-32601/-32603；
  HTTP 一律 200（鉴权失败 401 例外）。
- `GET /mcp`：text/event-stream，只下发 notifications/tools/list_changed，
  空闲 15s 心跳；断连即退。
- `DELETE /mcp`：带合法 Mcp-Session-Id 移除会话（幂等）。
- 鉴权（D12）：只绑 127.0.0.1；设了 TRAVELER_MCP_TOKEN 才要求
  Authorization: Bearer；禁止监听 0.0.0.0（settings 层约束）。
"""
import json
import os
import threading
import time
import uuid
from collections import deque

from flask import Blueprint, Response, jsonify, request

from settings import APP_VERSION, Config
from domain import store
from mcp_server import groups, tools as mcp_tools

PROTOCOL_VERSION = '2025-06-18'
SERVER_NAME = 'traveler'
SSE_HEARTBEAT_S = 15

mcp_bp = Blueprint('mcp', __name__)

_sessions = {}          # sid -> _Session
_sessions_lock = threading.Lock()


class _Session:
    """一个 MCP 会话：绑定的工单 + 组变化通知队列。"""

    def __init__(self):
        self.id = str(uuid.uuid4())
        self.ticket_id = None          # 首个带 ticket_id 的工具调用后绑定
        self.queue = deque()           # 待下发的 SSE 事件（list_changed 标记）
        self.last_tools = None         # 上次暴露集（frozenset），变化才通知


def _token():
    return os.environ.get('TRAVELER_MCP_TOKEN', '')


def _meta_enabled():
    return os.environ.get('TRAVELER_MCP_META', '') == '1'


def _authorized():
    """D12：未设 token 完全放行；设了必须 Bearer 匹配。"""
    token = _token()
    if not token:
        return True
    auth = request.headers.get('Authorization', '')
    return auth == 'Bearer ' + token


def _rpc_result(result, request_id, session_id=None):
    body = {'jsonrpc': '2.0', 'result': result}
    if request_id is not None:
        body['id'] = request_id
    resp = jsonify(body)
    if session_id:
        resp.headers['Mcp-Session-Id'] = session_id
    return resp


def _rpc_error(code, message, request_id=None, data=None):
    err = {'code': code, 'message': message}
    if data is not None:
        err['data'] = data
    body = {'jsonrpc': '2.0', 'error': err}
    if request_id is not None:
        body['id'] = request_id
    return jsonify(body)


def _session_or_none(sid):
    if not sid:
        return None
    with _sessions_lock:
        return _sessions.get(sid)


def _bound_ticket(session):
    """会话绑定的工单（已删/未绑定 → None，等价未绑定口径）。"""
    if session is None or not session.ticket_id:
        return None
    return store.load_ticket(session.ticket_id)


def _exposed_names(session):
    """当前应暴露的工具名（含 TRAVELER_MCP_META=1 时的元工具）。"""
    ticket = _bound_ticket(session)
    names = groups.tools_for(ticket)
    if _meta_enabled():
        names = names + list(mcp_tools.META_TOOL_FUNCS)
    return names


def _maybe_notify_list_changed(session):
    """组变化 → 入队一条 list_changed（下一次 GET /mcp 的 SSE 下发）。"""
    if session is None:
        return
    names = frozenset(_exposed_names(session))
    if session.last_tools is not None and names != session.last_tools:
        session.queue.append('tools/list_changed')
    session.last_tools = names


# ─── POST /mcp ────────────────────────────────────────────────

@mcp_bp.route('/mcp', methods=['POST'])
def mcp_post():
    if not _authorized():
        return Response(json.dumps({'error': 'unauthorized'}), status=401,
                        mimetype='application/json')
    try:
        body = json.loads(request.get_data(cache=False, as_text=True) or '')
    except (ValueError, UnicodeDecodeError):
        return _rpc_error(-32700, 'Parse error')
    if (not isinstance(body, dict) or body.get('jsonrpc') != '2.0'
            or not isinstance(body.get('method'), str)):
        return _rpc_error(-32600, 'Invalid Request')

    if 'id' not in body:  # notification：接受即丢，202 空体
        return Response('', status=202)

    sid = request.headers.get('Mcp-Session-Id', '')
    session = _session_or_none(sid)
    if sid and session is None:  # 带了头但对不上 → 会话不存在
        return Response('', status=404)

    method = body['method']
    params = body.get('params') if isinstance(body.get('params'), dict) else {}
    try:
        if method == 'initialize':
            return _handle_initialize(body)
        if method == 'ping':
            return _rpc_result({}, body.get('id'))
        if method == 'tools/list':
            return _rpc_result({'tools': mcp_tools.tool_descriptors(
                _exposed_names(session))}, body.get('id'))
        if method == 'tools/call':
            return _handle_tools_call(body, params, session)
        return _rpc_error(-32601, 'Method not found: %s' % method,
                          request_id=body.get('id'))
    except Exception as e:  # noqa: BLE001 —— 边界统一兜 -32603
        return _rpc_error(-32603, 'Internal error: %s' % e,
                          request_id=body.get('id'))


def _handle_initialize(body):
    with _sessions_lock:
        session = _Session()
        _sessions[session.id] = session
    session.last_tools = frozenset(_exposed_names(None))
    result = {
        'protocolVersion': PROTOCOL_VERSION,
        'capabilities': {'tools': {'listChanged': True}},
        'serverInfo': {'name': SERVER_NAME, 'version': APP_VERSION},
    }
    return _rpc_result(result, body.get('id'), session_id=session.id)


def _handle_tools_call(body, params, session):
    name = params.get('name')
    args = params.get('arguments') if isinstance(params.get('arguments'), dict) else {}
    if name in mcp_tools.TOOL_FUNCS:
        fn = mcp_tools.TOOL_FUNCS[name]
    elif name in mcp_tools.META_TOOL_FUNCS:
        fn = mcp_tools.META_TOOL_FUNCS[name]
    else:
        return _rpc_error(-32602, 'Unknown tool: %s' % name,
                          request_id=body.get('id'))

    # 绑定：任何带 ticket_id 的工具调用都会把会话绑到该工单（A13 口径）
    if session is not None and _s(args.get('ticket_id')):
        session.ticket_id = _s(args.get('ticket_id'))

    try:
        data = fn(args)
        is_error = False
    except mcp_tools.ToolError as e:
        data, is_error = e.to_dict(), True

    if session is not None:
        _maybe_notify_list_changed(session)
    text = json.dumps(data, ensure_ascii=False)
    result = {'content': [{'type': 'text', 'text': text}],
              'structuredContent': data, 'isError': is_error}
    return _rpc_result(result, body.get('id'))


def _s(value):
    return (value or '').strip() if isinstance(value, str) else ''


# ─── GET /mcp（SSE：只下发 list_changed） ──────────────────────

@mcp_bp.route('/mcp', methods=['GET'])
def mcp_get():
    if not _authorized():
        return Response(json.dumps({'error': 'unauthorized'}), status=401,
                        mimetype='application/json')
    session = _session_or_none(request.headers.get('Mcp-Session-Id', ''))
    if session is None:
        return Response('', status=404)

    def generate():
        yield ': connect\n\n'
        while True:
            try:
                _marker = session.queue.popleft()
                data = json.dumps(
                    {'jsonrpc': '2.0',
                     'method': 'notifications/tools/list_changed'})
                yield 'event: message\ndata: %s\n\n' % data
            except IndexError:
                yield ': ping\n\n'   # 15s 心跳，断连即退
                time.sleep(SSE_HEARTBEAT_S)

    return Response(generate(), mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache'})


# ─── DELETE /mcp（会话移除，幂等） ─────────────────────────────

@mcp_bp.route('/mcp', methods=['DELETE'])
def mcp_delete():
    if not _authorized():
        return Response(json.dumps({'error': 'unauthorized'}), status=401,
                        mimetype='application/json')
    sid = request.headers.get('Mcp-Session-Id', '')
    if sid:
        with _sessions_lock:
            _sessions.pop(sid, None)
    return Response('', status=200)


# ─── 注册文件（启动时幂等写 ~/.traveler/mcp/service.json） ─────

def write_service_json(app):
    """幂等写 MCP 注册文件；内容不变则不落盘（防 mtime 抖动）。"""
    home = app.config.get('TRAVELER_SVC_HOME') or Config.TRAVELER_SVC_HOME
    path = os.path.join(home, 'mcp', 'service.json')
    data = {
        'name': SERVER_NAME,
        'type': 'http',
        'transport': 'streamable-http',
        'host': Config.TRAVELER_SVC_HOST,
        'port': Config.TRAVELER_SVC_PORT,
        'path': '/mcp',
        'url': 'http://%s:%s/mcp' % (Config.TRAVELER_SVC_HOST,
                                     Config.TRAVELER_SVC_PORT),
        'version': APP_VERSION,
        'tools': len(groups.ALL_TOOLS),
    }
    content = json.dumps(data, ensure_ascii=False, indent=2) + '\n'
    try:
        if os.path.isfile(path):
            with open(path, 'r', encoding='utf-8') as f:
                if f.read() == content:
                    return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)
    except OSError:
        pass  # 注册文件写失败不阻断启动（README 记录排查方式）
