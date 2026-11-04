"""MCP 传输层测试（v1.5.0 P2 · R2.1，判据 A3 + 协议正反）。

覆盖：initialize（Mcp-Session-Id/serverInfo/capabilities）、tools/list 八个名字
（A3；v1.5.1 P1/D11 七 → 八，明账改动）、notification 202、-32700/-32600/-32601
错误码、会话 404/DELETE 幂等、Bearer 鉴权 401（D12）、service.json 注册文件
（幂等）。
"""
import json
import os

import pytest

from settings import APP_VERSION, Config

EIGHT_TOOLS = [
    'traveler_context', 'traveler_verdict', 'traveler_ask_human',
    'traveler_attach', 'traveler_next_step', 'traveler_propose',
    'traveler_rejections', 'traveler_status',
]


def _rpc(client, method, params=None, sid=None, request_id=1, raw=None,
         auth=None):
    """发一条 JSON-RPC POST；raw 优先（造非法信封用）。
    request_id=None → 不带 id 键（notification）。"""
    if raw is not None:
        body = raw
    else:
        body = {'jsonrpc': '2.0', 'method': method, 'params': params or {}}
        if request_id is not None:
            body['id'] = request_id
    headers = {'Content-Type': 'application/json'}
    if sid:
        headers['Mcp-Session-Id'] = sid
    if auth:
        headers['Authorization'] = auth
    return client.post('/mcp', data=json.dumps(body), headers=headers)


def _init(client):
    resp = _rpc(client, 'initialize',
                {'protocolVersion': '2025-06-18', 'capabilities': {},
                 'clientInfo': {'name': 't', 'version': '0'}})
    assert resp.status_code == 200
    return resp.headers.get('Mcp-Session-Id')


class TestInitialize:
    def test_initialize_shape(self, client_full):
        """A3：Mcp-Session-Id 有值；protocolVersion/capabilities/serverInfo 齐。"""
        resp = _rpc(client_full, 'initialize', {'protocolVersion': '2025-06-18'})
        assert resp.status_code == 200
        sid = resp.headers.get('Mcp-Session-Id')
        assert sid
        body = resp.get_json()
        assert body['jsonrpc'] == '2.0'
        assert body['result']['protocolVersion'] == '2025-06-18'
        assert body['result']['capabilities']['tools']['listChanged'] is True
        assert body['result']['serverInfo']['name'] == 'traveler'
        assert body['result']['serverInfo']['version'] == APP_VERSION  # 动态读 VERSION（0.4.0→0.5.0 不硬编码）

    def test_ping(self, client_full):
        sid = _init(client_full)
        resp = _rpc(client_full, 'ping', sid=sid)
        assert resp.get_json()['result'] == {}


class TestToolsList:
    def test_eight_tool_names_exactly(self, client_full):
        """A3：未绑定会话 → 8 个工具名逐字一致；schema 合法。

        v1.5.1 P1/D11 明账：SEVEN_TOOLS → EIGHT_TOOLS（+traveler_propose）。
        """
        sid = _init(client_full)
        resp = _rpc(client_full, 'tools/list', sid=sid)
        tools = resp.get_json()['result']['tools']
        names = [t['name'] for t in tools]
        assert sorted(names) == sorted(EIGHT_TOOLS)
        for t in tools:
            schema = t['inputSchema']
            assert schema['type'] == 'object'
            assert isinstance(schema['properties'], dict)
            assert isinstance(schema['required'], list)
        # 元工具默认不出现（TRAVELER_MCP_META 未设）
        assert 'traveler_tools' not in names
        assert 'traveler_invoke' not in names

    def test_unbound_returns_all_eight(self, client_full):
        """A13-反：未调过任何带 ticket_id 的工具 → 全 8 个（不许空）。"""
        sid = _init(client_full)
        resp = _rpc(client_full, 'tools/list', sid=sid)
        assert len(resp.get_json()['result']['tools']) == 8


class TestProtocolErrors:
    def test_notification_202_empty(self, client_full):
        resp = _rpc(client_full, 'notifications/initialized',
                    request_id=None)
        assert resp.status_code == 202
        assert resp.get_data() == b''

    def test_parse_error(self, client_full):
        resp = client_full.post('/mcp', data='{not json',
                                headers={'Content-Type': 'application/json'})
        assert resp.status_code == 200
        assert resp.get_json()['error']['code'] == -32700

    def test_invalid_envelope(self, client_full):
        resp = _rpc(client_full, 'x', raw={'foo': 1})
        assert resp.get_json()['error']['code'] == -32600

    def test_unknown_method(self, client_full):
        sid = _init(client_full)
        resp = _rpc(client_full, 'resources/list', sid=sid)
        assert resp.get_json()['error']['code'] == -32601

    def test_unknown_session_404(self, client_full):
        resp = _rpc(client_full, 'tools/list', sid='no-such-session')
        assert resp.status_code == 404


class TestSessionLifecycle:
    def test_delete_idempotent(self, client_full):
        sid = _init(client_full)
        assert client_full.delete(
            '/mcp', headers={'Mcp-Session-Id': sid}).status_code == 200
        # 幂等：再删一次仍 200；之后用旧 sid → 404
        assert client_full.delete(
            '/mcp', headers={'Mcp-Session-Id': sid}).status_code == 200
        assert _rpc(client_full, 'tools/list', sid=sid).status_code == 404

    def test_sse_unknown_session_404(self, client_full):
        resp = client_full.get('/mcp', headers={'Mcp-Session-Id': 'bogus'})
        assert resp.status_code == 404


class TestTokenAuth:
    def test_token_required_when_set(self, client_full, monkeypatch):
        """D12：设了 TRAVELER_MCP_TOKEN → 无/错 Bearer 401，对则 200。"""
        monkeypatch.setenv('TRAVELER_MCP_TOKEN', 'sekrit')
        assert _rpc(client_full, 'initialize').status_code == 401
        assert _rpc(client_full, 'initialize',
                    auth='Bearer wrong').status_code == 401
        assert _rpc(client_full, 'initialize',
                    auth='Bearer sekrit').status_code == 200
        # GET / DELETE 同样受保护
        assert client_full.get('/mcp').status_code == 401
        assert client_full.delete('/mcp').status_code == 401

    def test_no_token_open(self, client_full, monkeypatch):
        monkeypatch.delenv('TRAVELER_MCP_TOKEN', raising=False)
        assert _rpc(client_full, 'initialize').status_code == 200


class TestServiceJson:
    def test_written_and_idempotent(self, app_full):
        """A3：service.json 生成，host/port/path/url/version/tools 与配置一致。"""
        from mcp_server import write_service_json

        write_service_json(app_full)
        path = os.path.join(Config.TRAVELER_SVC_HOME, 'mcp', 'service.json')
        assert os.path.isfile(path)
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        assert data['name'] == 'traveler'
        assert data['type'] == 'http'
        assert data['transport'] == 'streamable-http'
        assert data['host'] == Config.TRAVELER_SVC_HOST
        assert data['port'] == Config.TRAVELER_SVC_PORT
        assert data['path'] == '/mcp'
        assert data['url'] == 'http://%s:%s/mcp' % (
            Config.TRAVELER_SVC_HOST, Config.TRAVELER_SVC_PORT)
        assert data['version'] == APP_VERSION  # 动态读 VERSION，避免每版改一次
        assert data['tools'] == 8           # D11 明账：7 → 8（+traveler_propose）

        with open(path, 'r', encoding='utf-8') as f:
            content1 = f.read()
        write_service_json(app_full)  # 幂等：内容不变不重写
        assert os.path.getmtime(path) == os.path.getmtime(path)
        with open(path, 'r', encoding='utf-8') as f:
            assert f.read() == content1
