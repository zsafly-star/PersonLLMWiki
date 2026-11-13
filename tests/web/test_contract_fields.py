"""字段级契约测试（v1.8.1 E2）：把契约声明的字段变成机检断言。

三层：
1. 空库形状 —— 列表类 data==[]（或 data.items==[]）、字典类 data 非空 dict；
2. 造数据后字段 —— list/list_items 类先造 ≥1 条，再断言字段都在条目里；
3. 一致性守卫 —— 字段名必须出现在契约对应行的「→ … |」声明片段里（防自编字段）。

判据（task/v1.8.1.md §14）：
- A1：FIELD_CASES ≥ 10 条，字段均在响应里
- A2：一致性守卫对正例通过、对负例拒绝
- A3：纯 test_client，不起服务、不访问网络
"""
import json
import os
import re
import tempfile

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CONTRACT_PATH = os.path.join(_REPO_ROOT, 'contract', 'api.md')


# ─── 契约解析（一致性守卫用）──────────────────────────────

def _contract_lines():
    with open(_CONTRACT_PATH, encoding='utf-8') as f:
        return f.read().splitlines()


def _decl_fragment(method, path):
    """在契约里找 `METHOD path` 那一行，返回「→」之后到「|」之前的声明片段。"""
    needle = f'`{method} {path}`'
    for line in _contract_lines():
        if needle not in line:
            continue
        idx = line.find('→')
        if idx < 0:
            continue
        rest = line[idx + 1:]
        pipe = rest.find('|')
        if pipe >= 0:
            rest = rest[:pipe]
        return rest
    return None


def field_in_contract(method, path, field):
    """字段名是否出现在契约对应行的声明片段里（只看 → 到 |，反引号内匹配）。

    只看声明片段（不含端点路径），避免 `status` 撞 `/api/wiki/status` 这类路径同名；
    反引号内匹配，兼容 `` `field` `` 与 `` `data.field` `` 两种写法。
    """
    decl = _decl_fragment(method, path)
    if decl is None:
        return False
    decl = re.sub(r'（[^）]*）', '', decl)  # 剥括号说明
    return bool(re.search(r'`[^`]*' + re.escape(field) + r'[^`]*`', decl))


# ─── 用例表 ──────────────────────────────────────────────

# kind：
#   'list'       —— data 是数组，空库 data==[]；造数据后取 data[0]
#   'list_items' —— data 是 dict，字段在 data['items'][0]
#   'dict'       —— data 是 dict，字段在 data 直接键上，无需造数据
FIELD_CASES = [
    # —— 必选 6（Q1：以实际响应为准）——
    ('GET', '/api/articles', ['id', 'title', 'content', 'folder_id', 'created_at', 'updated_at'], 'list'),
    ('GET', '/api/wiki/pages', ['slug', 'title', 'summary'], 'list'),
    ('GET', '/api/wiki/stats', ['db_pages', 'pending_candidates', 'local_concepts', 'common_concepts'], 'dict'),
    ('GET', '/api/agent/status', ['status', 'installed', 'version', 'running', 'url'], 'dict'),
    ('GET', '/api/wiki/status', ['running', 'progress', 'completed', 'total'], 'dict'),
    ('GET', '/api/wiki/embeddings/status', ['indexed_count', 'index_exists', 'configured', 'engine'], 'dict'),
    # —— 自选 4（Q4：本地造数据，无网络）——
    ('GET', '/api/todos', ['id', 'title', 'done'], 'list'),
    ('GET', '/api/automation/tasks', ['id', 'name', 'is_active'], 'list'),
    ('GET', '/api/memory/list', ['slug', 'kind', 'status'], 'list_items'),
    ('GET', '/api/settings/version', ['current', 'python_version', 'mode'], 'dict'),
]


# ─── 造数据 ──────────────────────────────────────────────

def _seed(client, method, path):
    """对 list/list_items 端点造 ≥1 条数据；dict 端点无需造。"""
    if (method, path) == ('GET', '/api/articles'):
        r = client.post('/api/articles', json={'title': 'E2 测试文章', 'content': '正文'})
    elif (method, path) == ('GET', '/api/todos'):
        r = client.post('/api/todos', json={'title': 'E2 测试待办'})
    elif (method, path) == ('GET', '/api/automation/tasks'):
        r = client.post('/api/automation/tasks', json={'name': 'E2 测试任务', 'prompt': '提示词'})
    elif (method, path) == ('GET', '/api/memory/list'):
        r = client.post('/api/memory/remember', json={'body': 'E2 测试记忆'})
    elif (method, path) == ('GET', '/api/wiki/pages'):
        # wiki 空库无 DB 页，走文件系统 list_concept_pages；写一个概念页造数据
        from domains.knowledge.wiki.wiki_service import get_concepts_dir
        concepts_dir = get_concepts_dir()
        os.makedirs(concepts_dir, exist_ok=True)
        with open(os.path.join(concepts_dir, 'e2-test.md'), 'w', encoding='utf-8') as f:
            f.write('---\n' + json.dumps({'title': 'E2 测试概念', 'summary': '摘要'}) + '\n---\n正文\n')
        return
    else:
        return  # dict 端点无需造
    assert r.status_code == 200, f'造数据失败 {method} {path}: {r.status_code} {r.get_json()}'


def _extract_items(body, kind):
    """从响应体里取出字段所在的条目列表。"""
    data = body['data']
    if kind == 'list':
        return data if isinstance(data, list) else [data]
    if kind == 'list_items':
        return data.get('items', [])
    return [data]  # dict：字段在 data 直接键上


# ─── 断言 ────────────────────────────────────────────────

@pytest.mark.parametrize('method,path,fields,kind', FIELD_CASES)
def test_contract_field_present(method, path, fields, kind, app_full, monkeypatch):
    """两层断言：空库形状 + 造数据后字段存在。"""
    # app_full 未隔离 MEMORIES_DIR（类属性在 import 时已按默认 RESOURCE_BASE_PATH 求值，
    # monkeypatch RESOURCE_BASE_PATH 不会重算它）→ memory 端点补隔离，避免读真实记忆。
    if path == '/api/memory/list':
        from config import Config
        mdir = tempfile.mkdtemp(prefix='e2_memory_')
        monkeypatch.setattr(Config, 'MEMORIES_DIR', mdir)
        monkeypatch.setattr(Config, 'MEMORIES_RAW_DIR', os.path.join(mdir, '_raw'))
    client = app_full.test_client()

    # ① 空库形状
    r0 = client.get(path)
    assert r0.status_code == 200, f'{method} {path} 空库 → {r0.status_code}'
    body0 = r0.get_json()
    assert 'data' in body0, f'{path} 响应缺 data 键'
    data0 = body0['data']
    if kind == 'list':
        assert data0 == [], f'{path} 空库应返回 data==[]，实际 {data0!r}'
    elif kind == 'list_items':
        assert data0.get('items') == [], f'{path} 空库应返回 data.items==[]'
    else:
        assert isinstance(data0, dict) and data0, f'{path} 应返回非空 dict'

    # ② 造数据后字段
    _seed(client, method, path)
    r1 = client.get(path)
    assert r1.status_code == 200, f'{method} {path} 造数据后 → {r1.status_code}'
    items = _extract_items(r1.get_json(), kind)
    assert len(items) >= 1, f'{path} 造数据后仍为空'
    item = items[0]
    missing = [f for f in fields if f not in item]
    assert not missing, f'{path} 缺字段 {missing}；实际字段 {sorted(item.keys())}'


# ─── 一致性守卫 ──────────────────────────────────────────

def test_guard_accepts_declared_field():
    """守卫正例：字段确实在契约声明片段里 → 通过。"""
    assert field_in_contract('GET', '/api/articles', 'content') is True
    assert field_in_contract('GET', '/api/wiki/stats', 'db_pages') is True
    assert field_in_contract('GET', '/api/agent/status', 'status') is True


def test_guard_rejects_unknown_field():
    """§14.3 负例①：契约里没有的字段名 → 守卫拒绝。"""
    assert field_in_contract('GET', '/api/articles', 'nonexistent_field') is False


def test_guard_rejects_path_collision_field():
    """§14.3 负例② + Q3：status 与 /api/wiki/status 路径同名，但声明片段已无 status → 拒绝。"""
    assert field_in_contract('GET', '/api/wiki/status', 'status') is False
