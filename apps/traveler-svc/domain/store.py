"""随工单存储层（v1.4.0）。

真源划分（PRD §3.1，硬规则）：
- role    → 文件 roles/<id>.yaml
- route   → 文件 routes/<name>.yaml（v3：step 用 `role` 引用角色 + `on` verdict 去向）
- demand  → 文件 demands/RQNNN.md（frontmatter + 正文）
- ticket  → 文件 tickets/TNNN.md（frontmatter + 工序签/跳转事件）
- chat/event → DB（traveler_chat / traveler_event，由 dispatch/migrate 负责，不在本模块）

任何对象不得"文件 + 表"双真源（R1.6/PRD §3.1）。

约束（C4/C5/C7）：
- 文件名 ASCII（RQNNN.md / TNNN.md / roles/<id>.yaml / routes/<name>.yaml），中文写内容。
- 写文件用临时文件 + os.replace 原子替换（租约由 dispatch 层保证）。
"""
import os
import re

import yaml

from settings import Config


class _TravelerLoader(yaml.SafeLoader):
    """YAML 1.1 会把 on/off/yes/no 也解释成布尔，吞掉路线里 `on:` 的键名。

    收窄布尔解析到 true/false（保留 workspace_required / optional 的布尔语义），
    其余（含 on）一律按字符串处理（PRD §3.3 用 `on` 作 verdict 去向的键名）。
    """


_BOOL_TAG = 'tag:yaml.org,2002:bool'
_TravelerLoader.yaml_implicit_resolvers = {
    ch: [(tag, rx) for (tag, rx) in resolvers if tag != _BOOL_TAG]
    for ch, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_TravelerLoader.add_implicit_resolver(
    _BOOL_TAG,
    re.compile(r'^(?:true|True|TRUE|false|False|FALSE)$'),
    list('tTfF'),
)


def _yaml_load(stream):
    """用收窄布尔解析的 SafeLoader 读取 YAML（避免 `on` 键被吞）。"""
    return yaml.load(stream, Loader=_TravelerLoader)


# 工序类型枚举（R3.3）：开卡/制作/自检/检验/评审/收口/巡检
STEP_TYPES = ('开卡', '制作', '自检', '检验', '评审', '收口', '巡检')
# 检验类工序（D12 引用）
CHECK_TYPES = ('检验', '评审')
# 只读工序（A15：定时只跑只读，写操作工序挂 cron 在挂任务时拒绝）
READ_ONLY_STEPS = ('巡检',)

# verdict 合法值（R2.3）
VALID_VERDICTS = ('pass', 'fail', 'rework', 'need_human')
# on 的合法去向终点
VALID_ON_TARGETS = ('pause', 'done')

# 内置四个角色（R1.1）
BUILTIN_ROLES = ('proposer', 'developer', 'inspector', 'system')

# v1.3.0 旧路线用 `actor`（中文角色名）引用角色；映射到 v1.4.0 的 role key。
# 仅作旧卡路径的兼容（P1 无执行变化），新路线用 `role: <id>` 直接引用。
ACTOR_TO_ROLE_KEY = {
    '提出方': 'proposer',
    '开发方': 'developer',
    '专检方': 'inspector',
    'system': 'system',
}

_DEMAND_RE = re.compile(r'^RQ(\d{3,})\.md$')
_TICKET_RE = re.compile(r'^T(\d{3,})\.md$')
_CARD_RE = re.compile(r'^T(\d{3,})\.md$')
# 对象 id（不含 .md 后缀），供 load_* 校验入参
_DEMAND_ID_RE = re.compile(r'^RQ\d{3,}$')
_TICKET_ID_RE = re.compile(r'^T\d{3,}$')


def _roles_dir():
    return os.path.join(Config.TRAVELER_PATH, 'roles')


def _routes_dir():
    return os.path.join(Config.TRAVELER_PATH, 'routes')


def _demands_dir():
    return os.path.join(Config.TRAVELER_PATH, 'demands')


def _tickets_dir():
    return os.path.join(Config.TRAVELER_PATH, 'tickets')


def _cards_dir():
    return os.path.join(Config.TRAVELER_PATH, 'cards')


def _atomic_write(path, content, dir_path):
    """临时文件 + os.replace 原子替换（C7）。"""
    os.makedirs(dir_path, exist_ok=True)
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=dir_path, prefix='.' + os.path.basename(path) + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(content)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def _parse_front_matter(content):
    match = re.match(r'^---\s*\n(.*?)\n---\s*\n?(.*)', content, re.DOTALL)
    if not match:
        return {}, content
    try:
        meta = _yaml_load(match.group(1)) or {}
    except yaml.YAMLError:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), match.group(2)


def _parse_front_matter_file(path):
    with open(path, 'r', encoding='utf-8') as f:
        content = f.read()
    meta, _body = _parse_front_matter(content)
    return meta


# ─── 路线（v3：role + on） ──────────────────────────────

def load_route(route_ref):
    """加载路线。route_ref 形如 'bugfix' 或 'bugfix@v3'。

    返回 {route, version, title, workspace_required, steps, plan, allowed}；
    不存在返回 None。

    v1.5.1 P1（D10）：v5 路线直取 plan/allowed；v3/v4 归一化为
    plan = [s.id for s in steps]、allowed = []（老文件不改造）。
    """
    if not route_ref:
        return None
    name = str(route_ref).split('@')[0].strip()
    path = os.path.join(_routes_dir(), name + '.yaml')
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = _yaml_load(f) or {}
    except (yaml.YAMLError, IOError):
        return None
    steps = data.get('steps') or []
    if not isinstance(steps, list):
        steps = []
    version = data.get('version', 1)
    if isinstance(version, int) and version >= 5:
        plan = [str(x) for x in (data.get('plan') or [])]
        allowed = [str(x) for x in (data.get('allowed') or [])]
    else:
        plan = [s.get('id') for s in steps]
        allowed = []
    return {
        'route': data.get('route', name),
        'version': version,
        'title': data.get('title', ''),
        'workspace_required': bool(data.get('workspace_required', False)),
        'steps': steps,
        'plan': plan,
        'allowed': allowed,
    }


def list_routes():
    """列出所有路线（含 workspace_required / 校验状态）。"""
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
        ok, code, detail = validate_route(rt['route'], rt['steps'], role_ids())
        routes.append({
            'key': name,
            'title': rt['title'],
            'version': rt['version'],
            'workspace_required': rt['workspace_required'],
            'steps': rt['steps'],
            'valid': ok,
            'error_code': code,
            'error_detail': detail,
        })
    return routes


def _step_role(step):
    """取工序角色：优先 role（v3），回退 actor（v1.3 旧路线）。"""
    return (step or {}).get('role') or (step or {}).get('actor') or ''


def validate_route(route_name, steps, roles=None):
    """校验路线不变量（D12 + R1.3 扩展），独立成函数（D9）。

    规则（PRD §3.3）：
    1. 无「制作」工序（如 patrol）豁免；有制作工序时，必须至少有一道检验类工序，
       且每道检验类工序的 role ≠ 它前面最近一道「制作」工序的 role。
    2. 每个 step 的 `role` 必须存在于 roles/（roles 为空集合时跳过该检查）。
    3. `on` 必须含 `pass` 与 `fail`（ROUTE_INCOMPLETE）。
    4. `on` 的目标 ∈ 本路线工序 id ∪ {pause, done}（ROUTE_BAD_TARGET）。

    roles: set[str]，角色 id 集合；None 表示不校验角色存在性（向后兼容）。
    返回 (ok, code, detail)。A14/A15 的拒绝点在「建工单时」，本函数供建工单调用。
    """
    steps = steps or []
    make_steps = [s for s in steps if s.get('type') == '制作']
    if make_steps:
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
            if prev_make is not None and _step_role(prev_make) == _step_role(s):
                return (False, 'ROUTE_NO_INDEPENDENT_CHECK',
                        f'检验工序「{s.get("id")}」与制作工序「{prev_make.get("id")}」同角色，'
                        f'不允许独立检验（D12）')

    step_ids = [s.get('id') for s in steps]
    for s in steps:
        role_id = (_step_role(s) or '').strip()
        if roles is not None:
            if not role_id:
                return (False, 'ROLE_NOT_FOUND', f'工序「{s.get("id")}」缺少 role')
            if role_id not in roles:
                return (False, 'ROLE_NOT_FOUND', f'路线引用了角色「{role_id}」，但角色库中没有')
        # v3 工序（声明了 role 或 on）必须给全 on 的 pass/fail；v2 旧路线无 on 则豁免，
        # 以兼容 v1.3.0 卡片路径（P1 无执行变化）。A15 的「on 缺 fail」指向「有 on 但缺 fail」。
        if 'on' in s or 'role' in s:
            on = s.get('on')
            if not isinstance(on, dict):
                return (False, 'ROUTE_INCOMPLETE', f'工序「{s.get("id")}」的 on 不是合法映射')
            if 'pass' not in on:
                return (False, 'ROUTE_INCOMPLETE', f'工序「{s.get("id")}」缺少 pass 去向')
            if 'fail' not in on:
                return (False, 'ROUTE_INCOMPLETE', f'工序「{s.get("id")}」缺少 fail 去向')
            for verdict, target in on.items():
                if verdict not in VALID_VERDICTS:
                    return (False, 'ROUTE_INCOMPLETE',
                            f'工序「{s.get("id")}」含非法 verdict「{verdict}」')
                if target not in step_ids and target not in VALID_ON_TARGETS:
                    return (False, 'ROUTE_BAD_TARGET',
                            f'工序「{s.get("id")}」的 {verdict} 目标「{target}」不在本路线')

    return True, None, None


def validate_route_plan(route_name, plan, allowed, steps):
    """v5 计划校验（v1.5.1 P1 · R1.1/§11.1，建单时与 validate_route 一起跑）。

    1. plan 非空且每个 id 在 steps 里（PLAN_BAD_TARGET）；
    2. plan 里的工序不许 optional: true（PLAN_HAS_OPTIONAL）；
    3. allowed 每个 id 在 steps 里且该 step optional: true（ALLOWED_NOT_OPTIONAL）。

    v3/v4 归一化结果（plan=steps[].id、allowed=[]）天然满足，调用方只对
    version>=5 触发——patrol 的 optional 开卡在 v3 下不受本函数管辖。
    返回 (ok, code, detail)。
    """
    steps = steps or []
    step_map = {}
    for s in steps:
        if isinstance(s, dict):
            step_map[s.get('id')] = s
    if not plan:
        return (False, 'PLAN_BAD_TARGET', '路线「%s」的 plan 为空（v5 必须声明计划工序）'
                % route_name)
    for sid in plan:
        if sid not in step_map:
            return (False, 'PLAN_BAD_TARGET',
                    'plan 工序「%s」不在 steps 里' % sid)
        if step_map[sid].get('optional'):
            return (False, 'PLAN_HAS_OPTIONAL',
                    'plan 工序「%s」不许 optional（计划内工序必走）' % sid)
    for sid in (allowed or []):
        if sid not in step_map:
            return (False, 'ALLOWED_NOT_OPTIONAL',
                    'allowed 工序「%s」不在 steps 里' % sid)
        if not step_map[sid].get('optional'):
            return (False, 'ALLOWED_NOT_OPTIONAL',
                    'allowed 工序「%s」必须声明 optional: true' % sid)
    return True, None, None


def find_step(route, step_id):
    """在路线步骤里按 id 找工序。找不到返回 None。"""
    for s in (route or {}).get('steps', []):
        if s.get('id') == step_id:
            return s
    return None


# ─── 角色（一等对象，roles/<id>.yaml） ──────────────────

def role_ids():
    """角色 id 集合（供 validate_route 校验角色存在性）。"""
    ids = set()
    if not os.path.isdir(_roles_dir()):
        return ids
    for entry in os.listdir(_roles_dir()):
        if entry.endswith('.yaml'):
            ids.add(entry[:-5])
    return ids


def load_role(role_id):
    """读取角色 yaml。返回 dict（含 id/name/prompt/can_read/can_write/forbidden/skills_allowed）。"""
    if not role_id:
        return None
    path = os.path.join(_roles_dir(), role_id + '.yaml')
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = _yaml_load(f) or {}
    except (yaml.YAMLError, IOError):
        return None
    if not isinstance(data, dict):
        return None
    return _normalize_role(data, role_id)


def _normalize_role(data, role_id):
    def _str_list(v):
        if v is None:
            return []
        if isinstance(v, list):
            return [str(x) for x in v]
        return [str(v)]

    return {
        'id': data.get('id', role_id),
        'name': data.get('name', role_id),
        'prompt': data.get('prompt', '') or '',
        'can_read': _str_list(data.get('can_read')),
        'can_write': _str_list(data.get('can_write')),
        'forbidden': _str_list(data.get('forbidden')),
        'skills_allowed': _str_list(data.get('skills_allowed')),
    }


def save_role(role_id, data):
    """保存角色 yaml。data 为角色字段 dict。返回 (ok, error)。"""
    if not role_id or not re.match(r'^[A-Za-z0-9_-]+$', role_id):
        return False, '角色 id 非法（仅 ASCII）'
    data = dict(data or {})
    payload = {
        'id': role_id,
        'name': data.get('name', role_id),
        'prompt': data.get('prompt', '') or '',
        'can_read': list(data.get('can_read') or []),
        'can_write': list(data.get('can_write') or []),
        'forbidden': list(data.get('forbidden') or []),
        'skills_allowed': list(data.get('skills_allowed') or []),
    }
    try:
        content = yaml.safe_dump(payload, allow_unicode=True, sort_keys=False, default_flow_style=False)
    except yaml.YAMLError as e:
        return False, f'角色序列化失败: {e}'
    _atomic_write(os.path.join(_roles_dir(), role_id + '.yaml'), content, _roles_dir())
    return True, ''


def list_roles():
    """列出角色（完整字段，供角色列表页 / 路线引用）。"""
    roles = []
    if not os.path.isdir(_roles_dir()):
        return roles
    for entry in sorted(os.listdir(_roles_dir())):
        if not entry.endswith('.yaml'):
            continue
        role = load_role(entry[:-5])
        if role is None:
            continue
        roles.append(role)
    return roles


def load_role_spec(role_key):
    """读取角色规范正文（prompt），供注入执行 prompt。角色不存在返回 None。"""
    role = load_role(role_key)
    return role['prompt'] if role else None


# ─── 需求池（demands/RQNNN.md） ────────────────────────

def next_demand_id():
    """分配下一个 RQNNN 编号（ASCII 文件名，C4）。"""
    os.makedirs(_demands_dir(), exist_ok=True)
    max_n = 0
    for entry in os.listdir(_demands_dir()):
        m = _DEMAND_RE.match(entry)
        if m:
            max_n = max(max_n, int(m.group(1)))
    return 'RQ%03d' % (max_n + 1)


def demand_path(demand_id):
    return os.path.join(_demands_dir(), demand_id + '.md')


def load_demand(demand_id):
    """读取需求。返回 dict 或 None。"""
    if not demand_id or not _DEMAND_ID_RE.match(demand_id):
        return None
    path = demand_path(demand_id)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            content = f.read()
    except IOError:
        return None
    meta, body = _parse_front_matter(content)
    return {
        'id': meta.get('id', demand_id),
        'project': meta.get('project', ''),
        'title': meta.get('title', ''),
        'status': meta.get('status', 'pool'),
        'created_at': meta.get('created_at', ''),
        'source': meta.get('source', 'manual'),
        'body': body or '',
        'tickets': _demand_tickets(demand_id),
    }


def _demand_tickets(demand_id):
    """派生的关联工单 id 列表（扫 tickets/ 目录，R1.2）。"""
    tickets = []
    if not os.path.isdir(_tickets_dir()):
        return tickets
    for entry in sorted(os.listdir(_tickets_dir())):
        if not _TICKET_RE.match(entry):
            continue
        t = load_ticket(entry[:-3])
        if t and t.get('demand') == demand_id:
            tickets.append(t['id'])
    return tickets


def save_demand(demand):
    """写需求文件（原子替换）。"""
    os.makedirs(_demands_dir(), exist_ok=True)
    path = demand_path(demand['id'])
    meta = {
        'id': demand['id'],
        'project': demand.get('project', ''),
        'title': demand.get('title', ''),
        'status': demand.get('status', 'pool'),
        'created_at': demand.get('created_at', ''),
        'source': demand.get('source', 'manual'),
    }
    fm = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, default_flow_style=False)
    content = '---\n' + fm + '---\n\n' + (demand.get('body', '') or '').rstrip() + '\n'
    _atomic_write(path, content, _demands_dir())


def list_demands(status=None, q=None):
    """列出需求（列表直接扫目录，不建索引表，PRD §5.3）。"""
    demands = []
    if not os.path.isdir(_demands_dir()):
        return demands
    for entry in sorted(os.listdir(_demands_dir())):
        if not _DEMAND_RE.match(entry):
            continue
        d = load_demand(entry[:-3])
        if d is None:
            continue
        if status and d.get('status') != status:
            continue
        if q:
            needle = q.lower()
            hay = ' '.join([d.get('id', ''), d.get('title', ''), d.get('project', ''), d.get('body', '')]).lower()
            if needle not in hay:
                continue
        demands.append(d)
    return demands


# ─── 工单（tickets/TNNN.md） ───────────────────────────

def next_ticket_id():
    """分配下一个 TNNN 编号（ASCII 文件名，C4）。"""
    os.makedirs(_tickets_dir(), exist_ok=True)
    max_n = 0
    for entry in os.listdir(_tickets_dir()):
        m = _TICKET_RE.match(entry)
        if m:
            max_n = max(max_n, int(m.group(1)))
    return 'T%03d' % (max_n + 1)


def ticket_path(ticket_id):
    return os.path.join(_tickets_dir(), ticket_id + '.md')


def load_ticket(ticket_id):
    """读取工单。返回 dict 或 None。"""
    if not ticket_id or not _TICKET_ID_RE.match(ticket_id):
        return None
    path = ticket_path(ticket_id)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            content = f.read()
    except IOError:
        return None
    meta, _body = _parse_front_matter(content)
    # D18（§13.0）：status 收敛为 confirmed/verified/cancelled；旧文件的
    # running|paused 读入时归一为 confirmed（不改文件，不写迁移脚本）
    status = meta.get('status', 'confirmed')
    if status in ('running', 'paused'):
        status = 'confirmed'
    return {
        'id': meta.get('id', ticket_id),
        'demand': meta.get('demand', ''),
        'route': meta.get('route', ''),
        'route_version': meta.get('route_version', 0),
        'workspace': meta.get('workspace', ''),
        'status': status,
        'current_step': meta.get('current_step', ''),
        'root_chat': meta.get('root_chat', ''),
        'created_at': meta.get('created_at', ''),
        'finished_at': meta.get('finished_at', ''),
        'signatures': meta.get('signatures') if isinstance(meta.get('signatures'), list) else [],
        'transitions': meta.get('transitions') if isinstance(meta.get('transitions'), list) else [],
        # v1.5.1 P1（D6/C3）：route_mode 建单锁定，缺省 fixed（老工单读入即 fixed）
        'route_mode': meta.get('route_mode') if meta.get('route_mode') in ('fixed', 'adaptive') else 'fixed',
        # v1.5.1 P1（D8）：计划偏离记录；老工单没有 → []
        'deviations': meta.get('deviations') if isinstance(meta.get('deviations'), list) else [],
        # §12.3：MCP 工具写入的两个可选列表字段；老工单没有 → []，不报错
        'attention': meta.get('attention') if isinstance(meta.get('attention'), list) else [],
        'attachments': meta.get('attachments') if isinstance(meta.get('attachments'), list) else [],
        # R3.1/R3.2（P3）：运行态三字段；assignment/delivery_failed 缺省空 dict，
        # last_report 原样透传（str 或 {'report','at'}）
        'assignment': meta.get('assignment') if isinstance(meta.get('assignment'), dict) else {},
        'last_report': meta.get('last_report'),
        'delivery_failed': meta.get('delivery_failed') if isinstance(meta.get('delivery_failed'), dict) else {},
    }


def save_ticket(ticket):
    """写工单文件（原子替换）。工序签与跳转记录存 frontmatter，保持可 diff。"""
    os.makedirs(_tickets_dir(), exist_ok=True)
    path = ticket_path(ticket['id'])
    meta = {
        'id': ticket['id'],
        'demand': ticket.get('demand', ''),
        'route': ticket.get('route', ''),
        'route_version': ticket.get('route_version', 0),
        'workspace': ticket.get('workspace', ''),
        'status': ticket.get('status', 'confirmed'),
        'current_step': ticket.get('current_step', ''),
        'root_chat': ticket.get('root_chat', ''),
        'created_at': ticket.get('created_at', ''),
        'finished_at': ticket.get('finished_at', ''),
        'signatures': ticket.get('signatures', []) or [],
        'transitions': ticket.get('transitions', []) or [],
        # v1.5.1 P1：route_mode 仅 adaptive 落键（fixed 是缺省，不落键减少老文件
        # diff 噪声，与 assignment 同法；load 读回对称）；deviations 缺省写 []
        'route_mode': ticket.get('route_mode') if ticket.get('route_mode') == 'adaptive' else None,
        'deviations': ticket.get('deviations', []) or [],
        # §12.3：可选列表字段，缺省写 []（load 读回对称）
        'attention': ticket.get('attention', []) or [],
        'attachments': ticket.get('attachments', []) or [],
        # R3.1/R3.2（P3）：运行态三字段（assignment/delivery_failed 空则不落键，
        # 减少老文件 diff 噪声；load 读回为 {}，语义等价）
        'assignment': ticket.get('assignment') or None,
        'last_report': ticket.get('last_report') or None,
        'delivery_failed': ticket.get('delivery_failed') or None,
    }
    meta = {k: v for k, v in meta.items() if v is not None}
    fm = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, default_flow_style=False)
    content = '---\n' + fm + '---\n'
    _atomic_write(path, content, _tickets_dir())


def list_tickets(status=None, limit=None):
    """列出工单（摘要）。按 created_at 倒序；可按状态过滤、limit 截断。

    status 为 None/'all' 时返回全部；limit 为 None 时不截断（v1.4.1 R2.1）。
    """
    tickets = []
    if not os.path.isdir(_tickets_dir()):
        return tickets
    for entry in sorted(os.listdir(_tickets_dir())):
        if not _TICKET_RE.match(entry):
            continue
        t = load_ticket(entry[:-3])
        if t is None:
            continue
        tickets.append(t)
    # created_at 倒序（空值排最后）
    tickets.sort(key=lambda t: t.get('created_at') or '', reverse=True)
    if status and status != 'all':
        tickets = [t for t in tickets if t.get('status') == status]
    if limit is not None:
        tickets = tickets[:limit]
    return tickets


# 活跃工单状态（D18 收敛后）：尚未终态（verified/cancelled）即 confirmed
ACTIVE_TICKET_STATUS = ('confirmed',)


def has_active_ticket(demand_id):
    """该需求是否存在活跃工单（D18 后=confirmed；旧 running/paused 读入即归一）。"""
    for t in list_tickets():
        if t.get('demand') == demand_id and t.get('status') in ACTIVE_TICKET_STATUS:
            return True
    return False


def awaiting_human(ticket):
    """未决 attention 的薄封装（v1.5.0 P3 · R3.3/D19，函数名保留）。

    P4/D28：判定委托 stage.unresolved_attention（单一口径，含「invariant 类
    不算待人工」），本函数只做展示层包装。
    返回 {step, chat_id, verdict, since, attention_id, question, options} 或 None。
    """
    if not ticket:
        return None
    from domain.stage import unresolved_attention  # 局部 import：方向 store→stage
    earliest = unresolved_attention(ticket)
    if earliest is None:
        return None
    return {
        'step': earliest.get('step', ''),
        'chat_id': (earliest.get('asked_by') or '') if (earliest.get('asked_by') or '').startswith('cs') else '',
        'verdict': 'need_human',
        'since': earliest.get('asked_at') or '',
        'attention_id': earliest.get('id', ''),
        'question': earliest.get('question', ''),
        'options': earliest.get('options') or [],
    }


# ─── 旧卡（cards/TNNN.md，仅作迁移源，v1.3.0 → v1.4.0） ──

def card_path(card_id):
    """旧卡文件绝对路径（迁移用）。"""
    return os.path.join(_cards_dir(), card_id + '.md')


def load_card(card_id):
    """读取旧卡（v1.3.0 格式）。返回 dict 或 None。"""
    if not card_id or not _TICKET_ID_RE.match(card_id):
        return None
    path = card_path(card_id)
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


def list_cards():
    """列出旧卡（迁移用）。"""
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


def next_card_id():
    """旧卡路径：分配下一个 TNNN 编号（v1.3.0 兼容，P1 无执行变化）。"""
    os.makedirs(_cards_dir(), exist_ok=True)
    max_n = 0
    for entry in os.listdir(_cards_dir()):
        m = _CARD_RE.match(entry)
        if m:
            max_n = max(max_n, int(m.group(1)))
    return 'T%03d' % (max_n + 1)


def save_card(card):
    """旧卡路径：写 cards/TNNN.md（v1.3.0 兼容，P1 无执行变化）。"""
    os.makedirs(_cards_dir(), exist_ok=True)
    path = card_path(card['id'])
    meta = {
        'id': card['id'],
        'title': card.get('title', ''),
        'route': card.get('route', ''),
        'status': card.get('status', 'active'),
        'current_step': card.get('current_step', ''),
        'workspace': card.get('workspace', ''),
        'steps': card.get('steps', {}) or {},
    }
    fm = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, default_flow_style=False)
    content = '---\n' + fm + '---\n\n' + (card.get('body', '') or '').rstrip() + '\n'
    _atomic_write(path, content, _cards_dir())


# ─── 旧数据迁移（R1.5，幂等） ────────────────────────────

def migrate_legacy_cards():
    """把 v1.3.0 的 cards/TNNN.md 拆成「需求 + 工单」两级。

    - 跳过已有 migrated_to 标记的卡（幂等）。
    - 生成 demands/RQNNN.md（title/body 搬过去）+ tickets/TNNN.md（route/workspace/工序签搬过去）。
    - 旧卡追加 migrated_to 标记，文件保留不删。

    返回 {created, skipped, failed, errors}。
    """
    from datetime import datetime
    report = {'created': 0, 'skipped': 0, 'failed': 0, 'errors': []}
    if not os.path.isdir(_cards_dir()):
        return report

    for entry in sorted(os.listdir(_cards_dir())):
        if not _CARD_RE.match(entry):
            continue
        card_id = entry[:-3]
        card = load_card(card_id)
        if card is None:
            continue

        path = card_path(card_id)
        meta = _parse_front_matter_file(path)
        if meta.get('migrated_to'):
            report['skipped'] += 1
            continue

        try:
            # 需求（RQNNN）
            demand_id = next_demand_id()
            demand = {
                'id': demand_id,
                'project': '',
                'title': card.get('title', ''),
                'status': 'scheduled',
                'created_at': datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
                'source': 'manual',
                'body': card.get('body', ''),
            }
            save_demand(demand)

            # 工单（沿用旧 TNNN 编号）
            signatures = []
            route = load_route(card.get('route_name', ''))
            for step in (route or {}).get('steps', []):
                sid = step.get('id')
                old_sig = (card.get('steps') or {}).get(sid, {})
                if not isinstance(old_sig, dict):
                    old_sig = {}
                if old_sig.get('done'):
                    signatures.append({
                        'step': sid,
                        'role': _step_role(step),
                        'kind': 'sign',
                        'at': old_sig.get('at', ''),
                        'by': old_sig.get('by', ''),
                        'dur': None,
                        'chat': '',
                        'verdict': 'pass',
                        'evidence': old_sig.get('evidence', ''),
                        'note': '',
                    })

            ticket = {
                'id': card_id,
                'demand': demand_id,
                'route': card.get('route_name', ''),
                'route_version': (route or {}).get('version', card.get('route_version', 0)),
                'workspace': card.get('workspace', ''),
                'status': 'confirmed' if card.get('status') != 'verified' else 'verified',
                'current_step': card.get('current_step', ''),
                'root_chat': '',
                'created_at': datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
                'finished_at': '',
                'signatures': signatures,
                'transitions': [],
            }
            save_ticket(ticket)

            # 旧卡打 migrated_to 标记（幂等）
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    raw = f.read()
                m = re.match(r'^---\s*\n(.*?)\n---\s*\n?(.*)', raw, re.DOTALL)
                if m:
                    old_meta = _yaml_load(m.group(1)) or {}
                    if not isinstance(old_meta, dict):
                        old_meta = {}
                    old_meta['migrated_to'] = demand_id
                    fm = yaml.safe_dump(old_meta, allow_unicode=True, sort_keys=False, default_flow_style=False)
                    new_raw = '---\n' + fm + '---\n\n' + m.group(2)
                    _atomic_write(path, new_raw, _cards_dir())
            except Exception:
                pass  # 标记失败不阻断迁移（下次重跑仍幂等，因 demand/ticket 已按 card_id 存在会被 next_id 跳过）

            report['created'] += 1
        except Exception as e:
            report['failed'] += 1
            report['errors'].append(f'{card_id}: {e}')

    return report
