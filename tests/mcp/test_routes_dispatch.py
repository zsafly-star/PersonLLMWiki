"""MCP /mcp 端点 JSON-RPC 分发测试。

覆盖：
- 协议握手 initialize（返回 protocolVersion / capabilities / serverInfo）
- notifications/initialized（notification，无 JSON-RPC 响应）
- ping（返回空 result）
- tools/list（返回工具清单数组）
- tools/call 成功路径（调 handler，返回 content）
- tools/call 未知工具（-32602 Invalid params）
- tools/call handler 抛 MCPError（透传 JSON-RPC error）
- tools/call handler 抛普通异常（isError=true）
- method 不存在（-32601 Method not found）
- 非 JSON body（-32700 Parse error）
- 缺 method 字段（-32600 Invalid request）
- Mcp-Session-Id 校验：initialize 创建 session，后续请求需要带
- 可选 token 鉴权：设置了 MCP_TOKEN 后无 Authorization → -32001
"""
import json

import pytest
from config import Config


# ---------- helpers ----------

def rpc(client, method, params=None, request_id=1, session_id=None, raw=None, headers=None):
    """发一个 JSON-RPC 请求。raw 非 None 时直接用 raw 作为 body。"""
    body = raw if raw is not None else {
        'jsonrpc': '2.0',
        'id': request_id,
        'method': method,
    }
    if params is not None:
        body['params'] = params

    h = {'Content-Type': 'application/json'}
    if session_id:
        h['Mcp-Session-Id'] = session_id
    if headers:
        h.update(headers)

    return client.post('/mcp', data=json.dumps(body), headers=h)


def assert_rpc_success(resp):
    """断言响应是成功的 JSON-RPC（有 result，无 error）。"""
    assert resp.status_code == 200, resp.get_data(as_text=True)
    payload = resp.get_json()
    assert payload is not None, '响应不是 JSON'
    assert 'error' not in payload, f'意外错误: {payload}'
    assert 'result' in payload
    return payload


def assert_rpc_error(resp, expected_code):
    """断言响应是 JSON-RPC error 且 code 匹配。"""
    payload = resp.get_json()
    assert payload is not None, '响应不是 JSON'
    assert 'error' in payload, f'应该返回 error，实际: {payload}'
    assert payload['error']['code'] == expected_code, (
        f'错误码应为 {expected_code}，实际 {payload["error"]["code"]}: {payload["error"].get("message")}'
    )
    return payload


# ---------- initialize / 握手 ----------

class TestInitialize:

    def test_initialize_returns_protocol_version_and_capabilities(self, client):
        resp = rpc(client, 'initialize', params={
            'protocolVersion': '2025-06-18',
            'capabilities': {},
            'clientInfo': {'name': 'test-client', 'version': '0.0.1'},
        })
        payload = assert_rpc_success(resp)
        result = payload['result']
        assert result['protocolVersion'] == '2025-06-18'
        assert 'capabilities' in result
        assert 'serverInfo' in result
        assert 'name' in result['serverInfo']

    def test_initialize_assigns_session_id(self, client):
        resp = rpc(client, 'initialize', params={})
        assert 'Mcp-Session-Id' in resp.headers
        sid = resp.headers['Mcp-Session-Id']
        assert sid and len(sid) > 0

    def test_initialize_id_zero_is_valid(self, client):
        resp = rpc(client, 'initialize', params={}, request_id=0)
        payload = resp.get_json()
        assert payload is not None
        assert payload.get('id') == 0


# ---------- notification ----------

class TestNotification:

    def test_initialized_notification_no_jsonrpc_body(self, client):
        # notification：无 id 的请求
        body = {'jsonrpc': '2.0', 'method': 'notifications/initialized'}
        resp = client.post('/mcp', data=json.dumps(body),
                           headers={'Content-Type': 'application/json'})
        # notification 规范要求服务端不返回 JSON-RPC 响应
        assert resp.status_code in (202, 200)
        # body 应为空（不能是 JSON-RPC 响应对象）
        assert resp.data == b'' or resp.data.strip() in (b'', b'null')


# ---------- ping ----------

class TestPing:

    def test_ping_returns_empty_result(self, client):
        resp = rpc(client, 'ping')
        assert_rpc_success(resp)


# ---------- tools/list ----------

class TestToolsList:

    def test_list_returns_tools_array(self, client):
        resp = rpc(client, 'tools/list')
        payload = assert_rpc_success(resp)
        result = payload['result']
        assert 'tools' in result
        assert isinstance(result['tools'], list)

    def test_listed_tool_has_required_fields(self, client):
        from domains.tools.mcp.registry import register_tool, clear_registry, Tool
        clear_registry()
        register_tool(Tool(
            name='dummy',
            description='测试工具',
            input_schema={'type': 'object', 'properties': {}},
            handler=lambda args: {'content': [{'type': 'text', 'text': 'ok'}]},
        ))
        try:
            resp = rpc(client, 'tools/list')
            payload = assert_rpc_success(resp)
            tools = payload['result']['tools']
            assert any(t['name'] == 'dummy' for t in tools)
            dummy = next(t for t in tools if t['name'] == 'dummy')
            assert 'description' in dummy
            assert 'inputSchema' in dummy
        finally:
            clear_registry()


# ---------- tools/call ----------

class TestToolsCall:

    def test_call_invokes_handler_and_returns_content(self, client):
        from domains.tools.mcp.registry import register_tool, clear_registry, Tool
        clear_registry()
        register_tool(Tool(
            name='echo',
            description='回显参数',
            input_schema={
                'type': 'object',
                'properties': {'msg': {'type': 'string'}},
                'required': ['msg'],
            },
            handler=lambda args: {'content': [{'type': 'text', 'text': args.get('msg', '')}]},
        ))
        try:
            resp = rpc(client, 'tools/call', params={
                'name': 'echo',
                'arguments': {'msg': 'hello'},
            })
            payload = assert_rpc_success(resp)
            result = payload['result']
            assert 'content' in result
            assert result['content'][0]['text'] == 'hello'
        finally:
            clear_registry()

    def test_call_unknown_tool_returns_invalid_params(self, client):
        from domains.tools.mcp.registry import clear_registry
        clear_registry()
        resp = rpc(client, 'tools/call', params={
            'name': 'does_not_exist',
            'arguments': {},
        })
        assert_rpc_error(resp, -32602)

    def test_call_handler_raises_mcperror_returns_error(self, client):
        from domains.tools.mcp.registry import register_tool, clear_registry, Tool
        from domains.tools.mcp.errors import MCPError, INVALID_PARAMS
        clear_registry()

        def bad_handler(args):
            raise MCPError(INVALID_PARAMS, '坏参数')

        register_tool(Tool(
            name='bad',
            description='会失败的工具',
            input_schema={'type': 'object'},
            handler=bad_handler,
        ))
        try:
            resp = rpc(client, 'tools/call', params={'name': 'bad', 'arguments': {}})
            assert_rpc_error(resp, -32602)
        finally:
            clear_registry()

    def test_call_handler_raises_generic_exception_returns_isError(self, client):
        """工具内部异常按 MCP 规范返回 isError=true（非 JSON-RPC error）。"""
        from domains.tools.mcp.registry import register_tool, clear_registry, Tool
        clear_registry()

        def crash_handler(args):
            raise RuntimeError('boom')

        register_tool(Tool(
            name='crash',
            description='会崩溃的工具',
            input_schema={'type': 'object'},
            handler=crash_handler,
        ))
        try:
            resp = rpc(client, 'tools/call', params={'name': 'crash', 'arguments': {}})
            payload = resp.get_json()
            assert payload is not None
            # 规范要求：工具异常返回 isError=true（仍 200 OK）
            assert resp.status_code == 200
            result = payload.get('result', {})
            assert result.get('isError') is True
            assert 'content' in result
        finally:
            clear_registry()

    def test_call_missing_name_returns_invalid_params(self, client):
        resp = rpc(client, 'tools/call', params={'arguments': {}})
        assert_rpc_error(resp, -32602)


# ---------- method 分发错误 ----------

class TestMethodDispatch:

    def test_unknown_method_returns_method_not_found(self, client):
        resp = rpc(client, 'nonexistent/method')
        assert_rpc_error(resp, -32601)

    def test_missing_method_field_returns_invalid_request(self, client):
        # 只有 jsonrpc 和 id，没有 method
        body = {'jsonrpc': '2.0', 'id': 1}
        resp = client.post('/mcp', data=json.dumps(body),
                           headers={'Content-Type': 'application/json'})
        assert_rpc_error(resp, -32600)


# ---------- JSON 解析错误 ----------

class TestParseErrors:

    def test_invalid_json_returns_parse_error(self, client):
        resp = client.post('/mcp', data='not json{',
                           headers={'Content-Type': 'application/json'})
        assert_rpc_error(resp, -32700)


# ---------- 可选 token 鉴权 ----------

class TestTokenAuth:

    def test_token_set_but_missing_header_returns_unauthorized(self, client, monkeypatch):
        monkeypatch.setattr(Config, 'MCP_ADMIN_TOKEN', 'secret')
        monkeypatch.setattr(Config, 'MCP_SUBMITTER_TOKEN', '')
        resp = rpc(client, 'ping')
        assert_rpc_error(resp, -32001)

    def test_token_set_wrong_value_returns_unauthorized(self, client, monkeypatch):
        monkeypatch.setattr(Config, 'MCP_ADMIN_TOKEN', 'secret')
        monkeypatch.setattr(Config, 'MCP_SUBMITTER_TOKEN', '')
        resp = rpc(client, 'ping', headers={'Authorization': 'Bearer wrong'})
        assert_rpc_error(resp, -32001)

    def test_token_set_correct_value_passes(self, client, monkeypatch):
        monkeypatch.setattr(Config, 'MCP_ADMIN_TOKEN', 'secret')
        monkeypatch.setattr(Config, 'MCP_SUBMITTER_TOKEN', '')
        resp = rpc(client, 'ping', headers={'Authorization': 'Bearer secret'})
        assert_rpc_success(resp)


# ---------- 全局共享技能：Tools + Resources ----------

def _write_shared_skills():
    """在临时全局共享目录写入一个目录技能和一个单文件技能。"""
    import os

    root = Config.SKILLS_DIR
    demo = os.path.join(root, 'demo')
    os.makedirs(os.path.join(demo, 'scripts'), exist_ok=True)
    with open(os.path.join(demo, 'SKILL.md'), 'w', encoding='utf-8') as f:
        f.write('---\nname: demo\ndescription: 演示技能\n---\n# Demo\n')
    with open(os.path.join(demo, 'scripts', 'run.py'), 'w', encoding='utf-8') as f:
        f.write('print("ok")\n')
    with open(os.path.join(root, 'officecli.md'), 'w', encoding='utf-8') as f:
        f.write('---\nname: officecli\ndescription: 单文件技能\n---\n# OfficeCLI\n')
    # 没有 front matter name 的普通 markdown 不应被当成技能
    with open(os.path.join(root, 'README.md'), 'w', encoding='utf-8') as f:
        f.write('# README\n')
    # enabled: false 的技能对 PLW / MCP 隐藏（用户可停用 seed 技能）
    with open(os.path.join(root, 'paused.md'), 'w', encoding='utf-8') as f:
        f.write('---\nname: paused\ndescription: 已停用\nenabled: false\n---\n# Paused\n')


class TestSkillToolsAndResources:

    def test_initialize_declares_resources_capability(self, client):
        resp = rpc(client, 'initialize', params={})
        payload = assert_rpc_success(resp)
        capabilities = payload['result']['capabilities']
        assert 'tools' in capabilities
        assert 'resources' in capabilities

    def test_tools_list_contains_skill_tools(self, client):
        from domains.tools.mcp.tools_registration import _register_all
        _register_all()
        resp = rpc(client, 'tools/list')
        payload = assert_rpc_success(resp)
        names = {t['name'] for t in payload['result']['tools']}
        assert {'list_skills', 'get_skill', 'create_skill', 'update_skill'} <= names

    def test_tools_call_list_and_get_skill(self, client):
        from domains.tools.mcp.tools_registration import _register_all
        _write_shared_skills()
        _register_all()

        resp = rpc(client, 'tools/call', params={
            'name': 'list_skills', 'arguments': {},
        })
        payload = assert_rpc_success(resp)
        skills = json.loads(payload['result']['content'][0]['text'])['skills']
        assert {s['name'] for s in skills} == {'demo', 'officecli'}
        demo_meta = next(s for s in skills if s['name'] == 'demo')
        assert demo_meta['version'] == '1.0.0'
        assert demo_meta['updated_at']

        resp = rpc(client, 'tools/call', params={
            'name': 'get_skill', 'arguments': {'name': 'demo'},
        })
        payload = assert_rpc_success(resp)
        data = json.loads(payload['result']['content'][0]['text'])
        assert data['name'] == 'demo'
        assert data['description'] == '演示技能'
        assert data['version'] == '1.0.0'
        assert data['updated_at']
        assert 'SKILL.md' in data['files']
        assert 'scripts/run.py' in data['files']
        assert '# Demo' in data['content']

    def test_create_skill_writes_skill_and_files(self, client):
        import os
        from domains.tools.mcp.tools_registration import _register_all
        _register_all()

        resp = rpc(client, 'tools/call', params={
            'name': 'create_skill',
            'arguments': {
                'name': 'new-skill',
                'description': '新技能',
                'body': '# New Skill\n\n步骤说明',
                'files': [
                    {'path': 'scripts/check.py', 'content': 'print("check")\n'},
                    {'path': 'references/guide.md', 'content': '# Guide\n'},
                ],
            },
        })
        payload = assert_rpc_success(resp)
        result = json.loads(payload['result']['content'][0]['text'])
        assert result['created'] is True
        assert result['name'] == 'new-skill'
        assert result['version'] == '1.0.0'
        assert 'SKILL.md' in result['files']
        assert 'scripts/check.py' in result['files']

        skill_dir = os.path.join(Config.SKILLS_DIR, 'new-skill')
        with open(os.path.join(skill_dir, 'SKILL.md'), 'r', encoding='utf-8') as f:
            content = f.read()
        assert 'name: new-skill' in content
        assert 'description: 新技能' in content
        assert 'version: 1.0.0' in content
        assert '# New Skill' in content
        with open(os.path.join(skill_dir, 'scripts', 'check.py'), 'r', encoding='utf-8') as f:
            assert f.read() == 'print("check")\n'

        resp = rpc(client, 'tools/call', params={'name': 'list_skills', 'arguments': {}})
        payload = assert_rpc_success(resp)
        skills = json.loads(payload['result']['content'][0]['text'])['skills']
        assert any(s['name'] == 'new-skill' for s in skills)

        # 重名新增返回工具错误
        resp = rpc(client, 'tools/call', params={
            'name': 'create_skill',
            'arguments': {'name': 'new-skill', 'description': '重复', 'body': '# Dup'},
        })
        payload = assert_rpc_success(resp)
        assert payload['result'].get('isError') is True

    def test_update_skill_preserves_front_matter_and_updates_files(self, client):
        import os
        from domains.tools.mcp.tools_registration import _register_all
        _register_all()

        skill_dir = os.path.join(Config.SKILLS_DIR, 'existing')
        os.makedirs(os.path.join(skill_dir, 'scripts'), exist_ok=True)
        with open(os.path.join(skill_dir, 'SKILL.md'), 'w', encoding='utf-8') as f:
            f.write(
                '---\nname: existing\ndescription: 旧描述\n'
                'version: 1\nenabled: true\n---\n# Old\n'
            )
        with open(os.path.join(skill_dir, 'scripts', 'old.py'), 'w', encoding='utf-8') as f:
            f.write('print("old")\n')

        resp = rpc(client, 'tools/call', params={
            'name': 'update_skill',
            'arguments': {
                'name': 'existing',
                'description': '新描述',
                'body': '# New\n',
                'files': [
                    {'path': 'scripts/new.py', 'content': 'print("new")\n'},
                    {'path': 'references/note.md', 'content': 'note\n'},
                ],
            },
        })
        payload = assert_rpc_success(resp)
        result = json.loads(payload['result']['content'][0]['text'])
        assert result['updated'] is True
        assert result['version'] == '1.0.1'
        assert 'scripts/new.py' in result['files']
        assert 'references/note.md' in result['files']

        with open(os.path.join(skill_dir, 'SKILL.md'), 'r', encoding='utf-8') as f:
            content = f.read()
        assert 'name: existing' in content
        assert 'description: 新描述' in content
        assert 'version: 1.0.1' in content
        assert 'enabled: true' in content
        assert '# New' in content
        assert '# Old' not in content
        # 未列出的旧附件保留
        assert os.path.exists(os.path.join(skill_dir, 'scripts', 'old.py'))
        with open(os.path.join(skill_dir, 'references', 'note.md'), 'r', encoding='utf-8') as f:
            assert f.read() == 'note\n'

        # 显式指定版本
        resp = rpc(client, 'tools/call', params={
            'name': 'update_skill',
            'arguments': {'name': 'existing', 'version': '2.1.0'},
        })
        payload = assert_rpc_success(resp)
        result = json.loads(payload['result']['content'][0]['text'])
        assert result['version'] == '2.1.0'
        with open(os.path.join(skill_dir, 'SKILL.md'), 'r', encoding='utf-8') as f:
            assert 'version: 2.1.0' in f.read()

        # 非法版本号拒绝
        resp = rpc(client, 'tools/call', params={
            'name': 'update_skill',
            'arguments': {'name': 'existing', 'version': 'abc'},
        })
        assert_rpc_error(resp, -32602)

    def test_update_skill_rejects_invalid_paths_and_missing_skill(self, client):
        from domains.tools.mcp.tools_registration import _register_all
        _write_shared_skills()
        _register_all()

        resp = rpc(client, 'tools/call', params={
            'name': 'update_skill',
            'arguments': {
                'name': 'demo',
                'files': [{'path': '../evil.txt', 'content': 'bad'}],
            },
        })
        assert_rpc_error(resp, -32602)

        resp = rpc(client, 'tools/call', params={
            'name': 'update_skill',
            'arguments': {'name': 'missing', 'body': '# Missing'},
        })
        payload = assert_rpc_success(resp)
        assert payload['result'].get('isError') is True

        # 单文件技能不支持附件
        resp = rpc(client, 'tools/call', params={
            'name': 'update_skill',
            'arguments': {
                'name': 'officecli',
                'files': [{'path': 'scripts/a.py', 'content': 'x'}],
            },
        })
        assert_rpc_error(resp, -32602)

    def test_resources_list_includes_skill_and_attached_files(self, client):
        _write_shared_skills()
        resp = rpc(client, 'resources/list')
        payload = assert_rpc_success(resp)
        resources = payload['result']['resources']
        uris = {r['uri'] for r in resources}
        assert 'skill://demo/SKILL.md' in uris
        assert 'skill://demo/scripts/run.py' in uris
        assert 'skill://officecli/SKILL.md' in uris
        assert all('README' not in r['uri'] for r in resources)
        assert all('paused' not in r['uri'] for r in resources)

    def test_resources_read_skill_md_and_attached_file(self, client):
        _write_shared_skills()
        resp = rpc(client, 'resources/read', params={
            'uri': 'skill://demo/SKILL.md',
        })
        payload = assert_rpc_success(resp)
        contents = payload['result']['contents']
        assert contents[0]['mimeType'] == 'text/markdown'
        assert '# Demo' in contents[0]['text']

        resp = rpc(client, 'resources/read', params={
            'uri': 'skill://officecli/SKILL.md',
        })
        payload = assert_rpc_success(resp)
        assert '# OfficeCLI' in payload['result']['contents'][0]['text']

        resp = rpc(client, 'resources/read', params={
            'uri': 'skill://demo/scripts/run.py',
        })
        payload = assert_rpc_success(resp)
        assert 'print("ok")' in payload['result']['contents'][0]['text']

    def test_resources_read_rejects_missing_and_traversal(self, client):
        _write_shared_skills()
        resp = rpc(client, 'resources/read', params={
            'uri': 'skill://demo/../../secret.txt',
        })
        assert_rpc_error(resp, -32602)

        resp = rpc(client, 'resources/read', params={
            'uri': 'skill://missing/SKILL.md',
        })
        assert_rpc_error(resp, -32002)

        resp = rpc(client, 'resources/read', params={
            'uri': 'skill://paused/SKILL.md',
        })
        assert_rpc_error(resp, -32002)

        resp = rpc(client, 'resources/read', params={})
        assert_rpc_error(resp, -32602)

    def test_create_skill_with_optional_metadata(self, client):
        import os
        from domains.tools.mcp.tools_registration import _register_all
        _register_all()

        resp = rpc(client, 'tools/call', params={
            'name': 'create_skill',
            'arguments': {
                'name': 'invoice-helper',
                'description': '处理发票报销',
                'body': '# Invoice\n',
                'when_to_use': '当用户需要处理发票报销时',
                'enabled': True,
                'author': 'alice',
                'maintainer': 'bob',
                'license': 'MIT',
                'category': '财务',
                'tags': ['invoice', 'finance'],
                'allowed_tools': ['read_note', 'write_note'],
            },
        })
        payload = assert_rpc_success(resp)
        result = json.loads(payload['result']['content'][0]['text'])
        assert result['created'] is True
        assert result['version'] == '1.0.0'

        path = os.path.join(Config.SKILLS_DIR, 'invoice-helper', 'SKILL.md')
        with open(path, 'r', encoding='utf-8') as f:
            content = f.read()
        assert 'when_to_use: 当用户需要处理发票报销时' in content
        assert 'enabled: true' in content
        assert 'author: alice' in content
        assert 'maintainer: bob' in content
        assert 'license: MIT' in content
        assert 'category: 财务' in content
        assert 'tags: [invoice, finance]' in content
        assert 'allowed-tools: [read_note, write_note]' in content

        resp = rpc(client, 'tools/call', params={
            'name': 'get_skill', 'arguments': {'name': 'invoice-helper'},
        })
        data = json.loads(assert_rpc_success(resp)['result']['content'][0]['text'])
        assert data['when_to_use'] == '当用户需要处理发票报销时'
        assert data['enabled'] is True
        assert data['author'] == 'alice'
        assert data['maintainer'] == 'bob'
        assert data['license'] == 'MIT'
        assert data['category'] == '财务'
        assert data['tags'] == ['invoice', 'finance']
        assert data['allowed_tools'] == ['read_note', 'write_note']

        resp = rpc(client, 'tools/call', params={'name': 'list_skills', 'arguments': {}})
        skills = json.loads(assert_rpc_success(resp)['result']['content'][0]['text'])['skills']
        item = next(s for s in skills if s['name'] == 'invoice-helper')
        assert item['when_to_use'] == '当用户需要处理发票报销时'
        assert item['author'] == 'alice'
        assert item['license'] == 'MIT'
        assert item['category'] == '财务'
        assert item['tags'] == ['invoice', 'finance']
        assert item['allowed_tools'] == ['read_note', 'write_note']

    def test_update_skill_metadata_and_disable_reenable(self, client):
        from domains.tools.mcp.tools_registration import _register_all
        _register_all()

        rpc(client, 'tools/call', params={
            'name': 'create_skill',
            'arguments': {
                'name': 'meta-skill',
                'description': '元数据技能',
                'body': '# Meta\n',
            },
        })

        resp = rpc(client, 'tools/call', params={
            'name': 'update_skill',
            'arguments': {
                'name': 'meta-skill',
                'category': '运维',
                'tags': 'ops, deploy',
                'allowed_tools': ['read_note'],
                'author': 'team-a',
                'when_to_use': '部署服务时',
            },
        })
        result = json.loads(assert_rpc_success(resp)['result']['content'][0]['text'])
        assert result['updated'] is True
        assert result['version'] == '1.0.1'

        def get_meta():
            r = rpc(client, 'tools/call', params={
                'name': 'get_skill', 'arguments': {'name': 'meta-skill'},
            })
            return json.loads(assert_rpc_success(r)['result']['content'][0]['text'])

        data = get_meta()
        assert data['category'] == '运维'
        assert data['tags'] == ['ops', 'deploy']
        assert data['allowed_tools'] == ['read_note']
        assert data['author'] == 'team-a'
        assert data['maintainer'] == 'team-a'
        assert data['when_to_use'] == '部署服务时'
        assert data['enabled'] is True

        # 停用：列表 / 资源隐藏，但 get_skill 仍可读取
        resp = rpc(client, 'tools/call', params={
            'name': 'update_skill',
            'arguments': {'name': 'meta-skill', 'enabled': False},
        })
        result = json.loads(assert_rpc_success(resp)['result']['content'][0]['text'])
        assert result['version'] == '1.0.2'
        assert get_meta()['enabled'] is False

        resp = rpc(client, 'tools/call', params={'name': 'list_skills', 'arguments': {}})
        names = {
            s['name']
            for s in json.loads(assert_rpc_success(resp)['result']['content'][0]['text'])['skills']
        }
        assert 'meta-skill' not in names

        resp = rpc(client, 'resources/list')
        uris = {r['uri'] for r in assert_rpc_success(resp)['result']['resources']}
        assert 'skill://meta-skill/SKILL.md' not in uris

        resp = rpc(client, 'resources/read', params={'uri': 'skill://meta-skill/SKILL.md'})
        assert_rpc_error(resp, -32002)

        # 重新启用
        resp = rpc(client, 'tools/call', params={
            'name': 'update_skill',
            'arguments': {'name': 'meta-skill', 'enabled': True},
        })
        assert_rpc_success(resp)
        assert get_meta()['enabled'] is True
        resp = rpc(client, 'tools/call', params={'name': 'list_skills', 'arguments': {}})
        names = {
            s['name']
            for s in json.loads(assert_rpc_success(resp)['result']['content'][0]['text'])['skills']
        }
        assert 'meta-skill' in names

        # 清空单行字段与列表字段
        resp = rpc(client, 'tools/call', params={
            'name': 'update_skill',
            'arguments': {'name': 'meta-skill', 'author': '', 'tags': []},
        })
        assert_rpc_success(resp)
        data = get_meta()
        assert data['author'] == ''
        assert data['maintainer'] == ''
        assert data['tags'] == []

    def test_skill_metadata_validation_and_aliases(self, client):
        import os
        from domains.tools.mcp.tools_registration import _register_all
        _write_shared_skills()
        _register_all()

        for extra in (
            {'enabled': 'maybe'},
            {'tags': [1, 2]},
            {'author': 'line1\nline2'},
        ):
            resp = rpc(client, 'tools/call', params={
                'name': 'update_skill',
                'arguments': {'name': 'demo', **extra},
            })
            assert_rpc_error(resp, -32602)

        # 没有任何可更新字段
        resp = rpc(client, 'tools/call', params={
            'name': 'update_skill', 'arguments': {'name': 'demo'},
        })
        assert_rpc_error(resp, -32602)

        # 别名与多种列表写法（whenToUse / maintainer / 缩进列表 / 逗号分隔）
        with open(os.path.join(Config.SKILLS_DIR, 'alias.md'), 'w', encoding='utf-8') as f:
            f.write(
                '---\nname: alias\ndescription: 别名技能\n'
                'whenToUse: 别名匹配\nmaintainer: 运维组\nlicense: Apache-2.0\n'
                'category: 平台\ntags:\n  - alpha\n  - beta\n'
                'allowed_tools: read_note, write_note\n---\n# Alias\n'
            )
        resp = rpc(client, 'tools/call', params={
            'name': 'get_skill', 'arguments': {'name': 'alias'},
        })
        data = json.loads(assert_rpc_success(resp)['result']['content'][0]['text'])
        assert data['when_to_use'] == '别名匹配'
        assert data['author'] == '运维组'
        assert data['maintainer'] == '运维组'
        assert data['license'] == 'Apache-2.0'
        assert data['category'] == '平台'
        assert data['tags'] == ['alpha', 'beta']
        assert data['allowed_tools'] == ['read_note', 'write_note']

    def test_skill_match_uses_when_to_use_category_and_tags(self, client):
        from common.skill_loader import match_skill
        from domains.tools.mcp.tools_registration import _register_all
        _register_all()

        rpc(client, 'tools/call', params={
            'name': 'create_skill',
            'arguments': {
                'name': 'ledger-helper',
                'description': '通用助手',
                'body': '# Ledger\n',
                'when_to_use': '处理发票报销，财务对账',
                'category': '财务',
                'tags': ['invoice', 'reimbursement'],
            },
        })
        assert match_skill('帮我处理发票报销') == 'ledger-helper'
        assert match_skill('需要 invoice 支持') == 'ledger-helper'
        assert match_skill('完全无关的问题') is None
