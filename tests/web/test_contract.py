"""契约测试（v1.8.0 D0）：解析 contract/api.md，逐条断言 endpoint 在当前 app 里真实存在。

判据（task/v1.8.0.md §1.3）：
- A1：输出「契约 N 条 → 缺失 0」，N ≥ 138
- A2：负例有效——构造不存在的端点时检查函数必须返回 False
- A10：纯读 app.url_map，不连 svc、不连网络、不伪造请求

匹配方式：把契约路径里的参数占位 `<...>` 归一化成具体占位值后交给
werkzeug 的 url_map 规则匹配。这样 `<int:id>` / `<slug>` 的 converter 差异、
`<path:sub>` 通配（svc 接口经 `/api/traveler/<path:sub>` 代理）都由
url_map 的既有语义覆盖，无需手写字符串比对。
"""
import os
import re

import pytest

from werkzeug.exceptions import HTTPException

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CONTRACT_PATH = os.path.join(_REPO_ROOT, 'contract', 'api.md')

# 表行内的 endpoint 声明：| `GET /api/foo` | … 或 | `GET/POST /api/foo` | …
_ENDPOINT_RE = re.compile(r'^\|\s*`([A-Z/]+)\s+([^`\s]+)`\s*\|')


def _load_contract_text():
    with open(_CONTRACT_PATH, 'r', encoding='utf-8') as f:
        return f.read()


def _parse_endpoints(text):
    """解析契约文档，返回 [(method, path), ...]，多方法（如 GET/POST）已拆开。"""
    endpoints = []
    for line in text.splitlines():
        m = _ENDPOINT_RE.match(line)
        if not m:
            continue
        methods, path = m.group(1), m.group(2)
        path = path.split('?', 1)[0]  # 去掉 ?after_seq=&limit= 之类 query
        for method in methods.split('/'):
            endpoints.append((method, path))
    return endpoints


def _concretize(path):
    """把 `<...>` 归一化为具体占位值 '1'。

    '1' 同时满足 int/string/path 三类 converter，因此 `<int:id>` / `<slug>` /
    `<path:sub>` 的归一化差异统一交给 url_map 的规则匹配语义处理。
    """
    return re.sub(r'<[^>]+>', '1', path)


def endpoint_exists(url_map, method, path):
    """判断 (method, path) 是否命中 url_map 中某条规则（不伪造请求）。"""
    adapter = url_map.bind('localhost')
    try:
        adapter.match(_concretize(path), method=method)
        return True
    except HTTPException:
        return False


def test_contract_endpoints_all_exist(app_full):
    """A1：契约里每条 endpoint 都在当前 app 的 url_map 中真实存在。"""
    endpoints = _parse_endpoints(_load_contract_text())
    assert len(endpoints) >= 138, f'契约条目数 {len(endpoints)} < 138'

    missing = [
        f'{method} {path}'
        for method, path in endpoints
        if not endpoint_exists(app_full.url_map, method, path)
    ]
    print(f'契约 {len(endpoints)} 条 → 缺失 {len(missing)}')
    assert not missing, (
        f'契约 {len(endpoints)} 条 → 缺失 {len(missing)}；'
        '契约里有、实现里没有：\n' + '\n'.join(missing)
    )


def test_contract_check_rejects_missing_endpoint(app_full):
    """A2 负例：故意构造不存在的端点，检查函数必须返回 False（防摆设）。"""
    assert endpoint_exists(
        app_full.url_map, 'GET', '/api/definitely-not-a-real-endpoint') is False
    # 方法不匹配同样算不存在：/api/articles 只有 GET/POST，没有 DELETE
    assert endpoint_exists(app_full.url_map, 'DELETE', '/api/articles') is False
