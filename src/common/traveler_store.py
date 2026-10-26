"""随工单存储层（v1.3.0 P3）。

事实入文件（D8）：
- 卡（随工单）→ cards/TNNN.md（front matter + 正文）
- 路线 → routes/*.yaml
- 角色 → roles/<角色>.md

运行流水入库（traveler_run 表），由 dispatch.py 与 migrate.py 负责，不在本模块。

约束（C5/C7）：
- 卡文件用 ASCII 文件名 TNNN.md，中文写标题行
- 卡写入用临时文件 + os.replace 原子替换（租约由 dispatch 层保证）
"""
import os
import re

import yaml

from config import Config

# 工序类型枚举（R3.3）：开卡/制作/自检/检验/评审/收口/巡检
STEP_TYPES = ('开卡', '制作', '自检', '检验', '评审', '收口', '巡检')
# 检验类工序（D12 引用）
CHECK_TYPES = ('检验', '评审')
# 只读工序（A15：定时只跑只读，写操作工序挂 cron 在挂任务时拒绝）
READ_ONLY_STEPS = ('巡检',)

_CARD_RE = re.compile(r'^T(\d{3,})\.md$')

# 路线 step.actor（中文，system 例外）→ 角色文件 key（C5 ASCII 文件名）
ACTOR_TO_ROLE_KEY = {
    '提出方': 'proposer',
    '开发方': 'developer',
    '专检方': 'inspector',
    '系统': 'system',
    'system': 'system',
}


def _cards_dir():
    return os.path.join(Config.TRAVELER_PATH, 'cards')


def _routes_dir():
    return os.path.join(Config.TRAVELER_PATH, 'routes')


def _roles_dir():
    return os.path.join(Config.TRAVELER_PATH, 'roles')


# ─── 路线 ──────────────────────────────────────────────

def load_route(route_ref):
    """加载路线。route_ref 形如 'bugfix' 或 'bugfix@v2'。

    返回 {route, version, title, steps}；不存在返回 None。
    """
    if not route_ref:
        return None
    name = str(route_ref).split('@')[0].strip()
    path = os.path.join(_routes_dir(), name + '.yaml')
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}
    except (yaml.YAMLError, IOError):
        return None
    steps = data.get('steps') or []
    if not isinstance(steps, list):
        steps = []
    return {
        'route': data.get('route', name),
        'version': data.get('version', 1),
        'title': data.get('title', ''),
        'steps': steps,
    }


def list_routes():
    """列出所有路线（供空状态模板卡 / 建卡下拉）。"""
    routes = []
    if not os.path.isdir(_routes_dir()):
        return routes
    for entry in sorted(os.listdir(_routes_dir())):
        if not entry.endswith('.yaml'):
            continue
        name = entry[:-5]
        rt = load_route(name)
        if rt is None:
            continue
        routes.append({
            'key': name,
            'title': rt['title'],
            'version': rt['version'],
            'steps': rt['steps'],
        })
    return routes


def validate_route(route_name, steps):
    """校验路线不变量（D12），独立成函数（D9），可脱离执行被调用。

    规则：
    - 无「制作」工序（如 patrol）豁免
    - 有「制作」工序时：必须至少有一道检验类工序，且每道检验类工序的
      执行角色 ≠ 它前面最近一道「制作」工序的执行角色

    返回 (ok, code, detail)。A14 的拒绝点在「建卡时」，本函数供建卡调用。
    """
    make_actors = [s for s in steps if s.get('type') == '制作']
    if not make_actors:
        return True, None, None  # patrol 豁免

    check_steps = [s for s in steps if s.get('type') in CHECK_TYPES]
    if not check_steps:
        return (False, 'ROUTE_NO_INDEPENDENT_CHECK',
                f'路线「{route_name}」含制作工序但缺少检验/评审工序')

    for s in check_steps:
        idx = steps.index(s)
        prev_make = None
        for prev in reversed(steps[:idx]):
            if prev.get('type') == '制作':
                prev_make = prev
                break
        if prev_make is not None and prev_make.get('actor') == s.get('actor'):
            return (False, 'ROUTE_NO_INDEPENDENT_CHECK',
                    f'检验工序「{s.get("id")}」与制作工序「{prev_make.get("id")}」同角色，'
                    f'不允许独立检验（D12）')

    return True, None, None


# ─── 工序 ──────────────────────────────────────────────

def find_step(route, step_id):
    """在路线步骤里按 id 找工序。找不到返回 None。"""
    for s in (route or {}).get('steps', []):
        if s.get('id') == step_id:
            return s
    return None


# ─── 角色 ──────────────────────────────────────────────

def list_roles():
    """列出角色（key + 显示名）。"""
    roles = []
    if not os.path.isdir(_roles_dir()):
        return roles
    for entry in sorted(os.listdir(_roles_dir())):
        if not entry.endswith('.md'):
            continue
        path = os.path.join(_roles_dir(), entry)
        meta = _parse_front_matter_file(path)
        roles.append({
            'key': meta.get('role', entry[:-3]),
            'name': meta.get('name', entry[:-3]),
            'path': path,
        })
    return roles


def load_role_spec(role_key):
    """读取角色规范全文（用于注入执行 prompt / 页面展示）。"""
    path = os.path.join(_roles_dir(), role_key + '.md')
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()
    except IOError:
        return None


# ─── 卡 ──────────────────────────────────────────────

def _parse_front_matter_file(path):
    with open(path, 'r', encoding='utf-8') as f:
        content = f.read()
    meta, _body = _parse_front_matter(content)
    return meta


def _parse_front_matter(content):
    match = re.match(r'^---\s*\n(.*?)\n---\s*\n?(.*)', content, re.DOTALL)
    if not match:
        return {}, content
    try:
        meta = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), match.group(2)


def next_card_id():
    """分配下一个 TNNN 编号（ASCII 文件名，C5）。"""
    os.makedirs(_cards_dir(), exist_ok=True)
    max_n = 0
    for entry in os.listdir(_cards_dir()):
        m = _CARD_RE.match(entry)
        if m:
            max_n = max(max_n, int(m.group(1)))
    return 'T%03d' % (max_n + 1)


def _card_path(card_id):
    return os.path.join(_cards_dir(), card_id + '.md')


def card_path(card_id):
    """卡文件绝对路径（C8：prompt 里引用卡一律绝对路径）。"""
    return _card_path(card_id)


def load_card(card_id):
    """读取卡。返回 dict 或 None。"""
    if not card_id or not re.match(r'^T\d{3,}$', card_id):
        return None
    path = _card_path(card_id)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            content = f.read()
    except IOError:
        return None

    meta, body = _parse_front_matter(content)
    route_ref = str(meta.get('route', ''))
    route_name = route_ref.split('@')[0]
    try:
        route_version = int(route_ref.split('@')[1]) if '@' in route_ref else 0
    except (ValueError, IndexError):
        route_version = 0

    return {
        'id': meta.get('id', card_id),
        'title': meta.get('title', ''),
        'route': route_ref,
        'route_name': route_name,
        'route_version': route_version,
        'status': meta.get('status', 'active'),
        'current_step': meta.get('current_step', ''),
        'workspace': meta.get('workspace', ''),
        'steps': meta.get('steps') if isinstance(meta.get('steps'), dict) else {},
        'body': body or '',
    }


def save_card(card, lock_owner=''):
    """原子写回卡（C7：临时文件 + os.replace）。

    card 为 load_card 返回结构的 dict；调用方（dispatch）保证在租约内调用。
    """
    os.makedirs(_cards_dir(), exist_ok=True)
    path = _card_path(card['id'])

    meta = {
        'id': card['id'],
        'title': card.get('title', ''),
        'route': card.get('route', ''),
        'status': card.get('status', 'active'),
        'current_step': card.get('current_step', ''),
        'workspace': card.get('workspace', ''),
        'steps': card.get('steps', {}),
    }
    fm = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, default_flow_style=False)
    content = '---\n' + fm + '---\n\n' + (card.get('body', '') or '').rstrip() + '\n'

    import tempfile
    fd, tmp = tempfile.mkstemp(dir=_cards_dir(), prefix='.' + card['id'] + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(content)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def list_cards():
    """列出所有卡（摘要，供泳道 / 列表）。"""
    cards = []
    if not os.path.isdir(_cards_dir()):
        return cards
    for entry in sorted(os.listdir(_cards_dir())):
        if not _CARD_RE.match(entry):
            continue
        card = load_card(entry[:-3])
        if card is None:
            continue
        cards.append(card)
    return cards
