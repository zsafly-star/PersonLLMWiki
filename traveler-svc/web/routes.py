"""随工单路由（v1.3.0 P3）。

- /traveler：三栏工作台（泳道 / 卡详情 / 内嵌会话）
- 建卡（A14 建卡时校验路线不变量）
- 跑工序（D14 异步：POST 返回 run_id，GET 轮询）
- 挂定时（A15：只读工序才允许挂 cron）
- 打印视图（R3.9 独立模板，不 extends base.html）
- /api/ops/status（R2.6 顶栏徽章）/ /api/ops/attention（A16 待处理）
"""
import json
from datetime import datetime

from flask import Blueprint, render_template, request, redirect

from extensions import db
from domain import plan, projects, store
from domain.stage import stage as calc_stage, STAGE_LABELS
from runtime import dispatch
from runtime import session_driver
from web.response import success_response, error_response
from domain.models import TravelerRun  # noqa: F401  # 确保 model 注册（db.create_all 建表）

traveler_bp = Blueprint('traveler', __name__, template_folder='templates')


# v1.4.1 四选项卡（D1/D2/D3）：tab 白名单 + 工单状态白名单
TAB_KEYS = ('pool', 'run', 'routes', 'roles', 'chats')
VALID_TICKET_STATUS = ('all', 'running', 'confirmed', 'paused', 'verified', 'cancelled')
# P3（R3.6/D24）：列表页过滤切 stage；status 过滤保留给 API 一版（下一版删）
VALID_STAGES = ('all',) + tuple(STAGE_LABELS)


def _norm_stage(raw, default='all'):
    """P4（R4.2 原则4）：页面 URL 的 stage 参数接受中文标签或码（领域词优先）。

    标签反查 STAGE_LABELS；非法值回落 default（与 P3 行为一致）。
    API /api/traveler/tickets 仍只认码（机器接口，见 list_tickets 校验）。
    """
    if not raw:
        return default
    if raw in VALID_STAGES:
        return raw
    if raw == '全部':
        return 'all'
    for code, label in STAGE_LABELS.items():
        if raw == label:
            return code
    return default


def _stage_counts(tickets):
    """各 stage 工单计数（单一来源，供 tab 徽标与列表 chips/泳道列头同源，D6/R5）。"""
    counts = {s: 0 for s in STAGE_LABELS}
    total = 0
    for t in tickets:
        code = calc_stage(t)[0]
        counts[code] = counts.get(code, 0) + 1
        total += 1
    counts['all'] = total
    return counts


def _traveler_context(tab):
    """四 tab 共用的渲染上下文（tab 选中态 + 徽标数，D6）。

    P3：徽标口径换 stage（变量名保留）——「运行中」=working、
    「待人工」=person_answer。P4：stage_counts 只算一次，徽标与列表同源（R5 留项②）。
    """
    tickets = store.list_tickets()
    stage_counts = _stage_counts(tickets)
    return {
        'active_view': 'traveler',
        'tab': tab,
        'pool_pending': len(store.list_demands(status='pool')),
        'running_count': stage_counts.get('working', 0),
        'need_human_count': stage_counts.get('person_answer', 0),
        'stage_counts': stage_counts,
    }


def _ticket_rows(status=None, stage=None, limit=200):
    """工单列表行（含需求标题 + stage 推导），供列表页与 API 共用（R2.1/R2.2）。

    过滤参数二选一：stage（页面主口径）优先；status 保留给旧 API（D24 并存）。
    """
    rows = []
    for t in store.list_tickets(status=None if stage else status, limit=limit):
        code, label, since = calc_stage(t)
        if stage and stage != 'all' and code != stage:
            continue
        d = store.load_demand(t.get('demand'))
        rows.append({
            'id': t['id'], 'demand': t['demand'],
            'title': (d or {}).get('title', ''),
            'project': (d or {}).get('project', ''),  # P4：project 从所属需求继承
            'route': t['route'], 'route_version': t['route_version'],
            'status': t['status'], 'current_step': t['current_step'],
            'workspace': t['workspace'], 'created_at': t['created_at'],
            'finished_at': t['finished_at'],
            # D24：stage* 与 status 并存一版
            'stage': code, 'stage_label': label, 'stage_since': since,
            'need_human': code == 'person_answer',
        })
    return rows


def _ticket_conclusion(row):
    """工单卡「结论一句话」（P4 · R13/§14.5）。

    取最后一个带 final 的会话结论首句；无则按 stage 兜底（不空白）。
    """
    best = ''
    for c in session_driver.list_ticket_chats(row['id']):
        if not c.get('step'):
            continue
        evs = session_driver.list_events(c['id'], limit=10000)
        final_ev = next((e for e in reversed(evs)
                         if e.get('type') == 'final'
                         and isinstance(e.get('payload'), dict)), None)
        if final_ev:
            best = _first_sentence(final_ev['payload'].get('text') or '', 80)
    if best:
        return best
    return {
        'working': '执行中', 'queued': '排队中', 'person_answer': '待人工判断',
        'person_review': '待验收', 'closed': '已收口',
        'person_blocked': '阻塞 · 失败', 'person_delivery': '投递失败',
        'idle': '等待触发',
    }.get(row.get('stage'), '—')


# P4（R4.2 原则4）：stage 码 → 语义桶类名（内部码只进映射，不进响应标签）
_STAGE_BUCKET = {
    'working': 'run', 'queued': 'wait', 'idle': 'idle', 'closed': 'done',
    'person_review': 'review', 'person_answer': 'attention',
    'person_delivery': 'alert', 'person_blocked': 'alert',
}


def _ticket_cards(stage=None):
    """列表页工单卡（含 project 继承 + 结论一句话 + 状态徽标桶）。"""
    rows = _ticket_rows(stage=stage)
    for r in rows:
        r['conclusion'] = _ticket_conclusion(r)
        r['bucket'] = _STAGE_BUCKET.get(r.get('stage'), 'wait')
    return rows


def _ticket_tree(tickets):
    """工单页左树：全部项目 → 项目 → 需求（含计数，P4/R13）。"""
    by_project = {}
    project_order = []
    uncat = {}
    for t in tickets:
        p = (t['project'] or '').strip()
        did = t['demand'] or ''
        if p:
            if p not in by_project:
                by_project[p] = {}
                project_order.append(p)
            by_project[p].setdefault(did, []).append(t)
        else:
            uncat.setdefault(did, []).append(t)

    def dem_nodes(dmap):
        out = []
        for did, ts in dmap.items():
            out.append({'demand': did, 'title': ts[0]['title'] or did,
                        'tickets': ts, 'count': len(ts)})
        return out

    nodes = []
    for p in project_order:
        dm = dem_nodes(by_project[p])
        nodes.append({'project': p, 'demands': dm,
                      'count': sum(d['count'] for d in dm)})
    if uncat:
        dm = dem_nodes(uncat)
        nodes.append({'project': '', 'demands': dm,
                      'count': sum(d['count'] for d in dm)})
    return nodes


def _render_tab(tab):
    """按 tab 分派渲染（R1.2）。"""
    ctx = _traveler_context(tab)
    if tab == 'pool':
        return render_template('pool.html', **ctx)
    if tab == 'run':
        ticket_id = request.args.get('ticket')
        if ticket_id:
            if store.load_ticket(ticket_id) is None:
                return '工单不存在', 404
            # P4/R4.2：返回链接带领域词（标签），页面 URL 不出现 stage 码
            raw = request.args.get('stage', '')
            return render_template('traveler.html', ticket_id=ticket_id,
                                   stage=STAGE_LABELS.get(raw, raw), **ctx)
        # P4 卡片墙（14）：看板 6 泳道默认展示全部工单，分类交给左树、状态交给泳道；
        # 不再以「执行中」为默认筛选，避免「已收口」等泳道首屏为空。
        stage = _norm_stage(request.args.get('stage', 'all'))
        tickets = _ticket_cards(stage=stage)
        # P4/R4.2：工单卡详情链接保留当前筛选（领域词标签），返回列表不丢泳道
        stage_label = '全部' if stage == 'all' else STAGE_LABELS.get(stage, '')
        chips = [{'code': c, 'label': l, 'count': ctx['stage_counts'].get(c, 0)}
                 for c, l in STAGE_LABELS.items()]
        chips.append({'code': 'all', 'label': '全部',
                      'count': ctx['stage_counts'].get('all', 0)})
        return render_template('tickets_list.html',
                               stage=stage,
                               stage_label=stage_label,
                               tickets=tickets,
                               ticket_tree=_ticket_tree(tickets),
                               chips=chips,
                               projects=projects.list_projects(),
                               **ctx)
    if tab == 'routes':
        role_names = {r['id']: r['name'] for r in store.list_roles()}
        return render_template('routes.html', routes=store.list_routes(),
                               role_names=role_names, **ctx)
    if tab == 'roles':
        return render_template('roles.html', roles=store.list_roles(), **ctx)
    if tab == 'chats':
        return _render_chats_list(ctx)
    return render_template('pool.html', **ctx)  # 不可达（白名单已过滤）


@traveler_bp.route('/traveler')
def traveler_page():
    tab = request.args.get('tab', 'pool')
    if tab not in TAB_KEYS:
        resp = _render_tab('pool')  # D8：非法 tab 回落 pool
        resp.headers['X-Tab-Fallback'] = '1'
        return resp
    return _render_tab(tab)


@traveler_bp.route('/traveler/ticket/<ticket_id>')
def ticket_page(ticket_id):
    if store.load_ticket(ticket_id) is None:
        return '工单不存在', 404
    ctx = _traveler_context('run')
    ctx['ticket_id'] = ticket_id
    # P4/R4.2：直达详情也保留筛选（领域词标签），返回列表不丢泳道
    raw = request.args.get('stage', '')
    ctx['stage'] = STAGE_LABELS.get(raw, raw)
    return render_template('traveler.html', **ctx)


@traveler_bp.route('/traveler/chat/<chat_id>')
def chat_page(chat_id):
    chat = session_driver.get_chat(chat_id)
    if chat is None:
        return '会话不存在', 404
    if chat.get('ticket_id') is None:
        # 手工会话（P2 D12）：无工单详情页，不含执行轨/闸口（A20）
        return render_template('chat_manual.html', active_view='traveler', chat=chat)
    role_name = ''
    if chat.get('role_id'):
        role = store.load_role(chat.get('role_id'))
        role_name = role['name'] if role else chat.get('role_id')
    # P3（§13.2 回跳参数）：详情页面包屑「会话」读 from/status/offset 还原筛选
    # 来源只有会话总览行链接会带 from=chats；缺参数兜底到不带筛选的列表。
    chats_back_url = '/traveler?tab=chats'
    if request.args.get('from') == 'chats':
        parts = []
        for key in ('status', 'offset'):
            val = request.args.get(key)
            if val not in (None, ''):
                parts.append('%s=%s' % (key, val))
        if parts:
            chats_back_url = '/traveler?tab=chats&' + '&'.join(parts)
    return render_template('chat_log.html', active_view='traveler', chat=chat,
                           role_name=role_name, chats_back_url=chats_back_url)


@traveler_bp.route('/traveler/routes')
def routes_page():
    return redirect('/traveler?tab=routes', code=302)


@traveler_bp.route('/traveler/roles')
def roles_page():
    return redirect('/traveler?tab=roles', code=302)


# ─── 路线 / 卡 ────────────────────────────────────────

@traveler_bp.route('/api/traveler/routes')
def list_routes():
    return success_response(store.list_routes())


@traveler_bp.route('/api/traveler/cards')
def list_cards():
    return success_response(store.list_cards())


@traveler_bp.route('/api/traveler/cards', methods=['POST'])
def create_card():
    data = request.get_json(silent=True) or {}
    route_key = (data.get('route') or '').strip()
    title = (data.get('title') or '').strip()
    if not route_key:
        return error_response('路线不能为空')
    if not title:
        return error_response('标题不能为空')

    route = store.load_route(route_key)
    if route is None:
        return error_response('路线 %s 不存在' % route_key, 404)

    # A14：建卡时校验路线不变量（独立成函数，D9）
    ok, code, detail = store.validate_route(route['route'], route['steps'])
    if not ok:
        return error_response('路线校验失败: %s - %s' % (code, detail), 400)

    card_id = store.next_card_id()
    steps = {}
    for s in route['steps']:
        steps[s['id']] = {'done': False, 'by': '', 'at': '', 'evidence': ''}

    card = {
        'id': card_id,
        'title': title,
        'route': '%s@%s' % (route['route'], route['version']),
        'route_name': route['route'],
        'route_version': route['version'],
        'status': 'active',
        'current_step': route['steps'][0]['id'] if route['steps'] else '',
        'workspace': (data.get('workspace') or '').strip(),
        'steps': steps,
        'body': (data.get('body') or '').strip(),
    }
    store.save_card(card)
    return success_response(card, '建卡成功')


@traveler_bp.route('/api/traveler/card/<card_id>')
def card_detail(card_id):
    card = store.load_card(card_id)
    if card is None:
        return error_response('卡不存在', 404)
    route = store.load_route(card['route'])
    return success_response({'card': card, 'route': route})


# ─── 角色（R1.1，一等对象） ──────────────────────────

@traveler_bp.route('/api/traveler/roles')
def list_roles():
    return success_response(store.list_roles())


@traveler_bp.route('/api/traveler/roles/<role_id>', methods=['PUT'])
def save_role(role_id):
    data = request.get_json(silent=True) or {}
    ok, err = store.save_role(role_id, data)
    if not ok:
        return error_response(err, 400)
    return success_response(store.load_role(role_id), '角色已保存')


# ─── 需求池（R1.2） ────────────────────────────────

@traveler_bp.route('/api/traveler/demands')
def list_demands():
    status = request.args.get('status')
    q = request.args.get('q')
    return success_response(store.list_demands(status=status, q=q))


@traveler_bp.route('/api/traveler/demands', methods=['POST'])
def create_demand():
    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    if not title:
        return error_response('[DEMAND_TITLE_REQUIRED] 请填写需求标题', 400)

    demand = {
        'id': store.next_demand_id(),
        'project': (data.get('project') or '').strip(),
        'title': title,
        'status': 'pool',
        'created_at': datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
        'source': (data.get('source') or 'manual').strip(),
        'body': (data.get('body') or '').strip(),
    }
    store.save_demand(demand)
    return success_response(store.load_demand(demand['id']), '需求已创建')


@traveler_bp.route('/api/traveler/demands/<demand_id>', methods=['PATCH'])
def update_demand(demand_id):
    demand = store.load_demand(demand_id)
    if demand is None:
        return error_response('[DEMAND_NOT_FOUND] 需求 %s 不存在' % demand_id, 404)
    data = request.get_json(silent=True) or {}
    for field in ('title', 'project', 'body', 'status', 'source'):
        if field in data:
            val = data[field]
            demand[field] = val.strip() if isinstance(val, str) else val
    store.save_demand(demand)
    return success_response(store.load_demand(demand_id), '需求已更新')


# ─── 项目 → 本地文件夹映射（P4 · D22 / §14.4.3） ──

@traveler_bp.route('/api/traveler/projects')
def list_projects():
    return success_response(projects.list_projects())


@traveler_bp.route('/api/traveler/projects', methods=['POST'])
def upsert_project():
    data = request.get_json(silent=True) or {}
    ok, result, code = projects.save_project(data.get('name'), data.get('path'))
    if not ok:
        return error_response('[%s] %s' % (code, result), 400)
    return success_response(result, '项目映射已保存')


@traveler_bp.route('/api/traveler/projects/check', methods=['POST'])
def check_project():
    data = request.get_json(silent=True) or {}
    return success_response(projects.check_path(data.get('path')))


@traveler_bp.route('/api/traveler/projects/<name>', methods=['DELETE'])
def delete_project(name):
    if projects.delete_project(name):
        return success_response(None, '项目映射已解除')
    return error_response('[PROJECT_NOT_FOUND] 项目 %s 无映射' % name, 404)


# ─── 确认执行 / 工单（R1.4，demand × route → ticket） ──

def _resolve_ticket_input(data):
    """校验确认执行输入，返回 (ok, code, message, route, demand)。"""
    demand_id = (data.get('demand_id') or '').strip()
    route_key = (data.get('route') or '').strip()
    workspace = (data.get('workspace') or '').strip()

    demand = store.load_demand(demand_id)
    if demand is None:
        return False, 'DEMAND_NOT_FOUND', '需求 %s 不存在' % demand_id, None, None
    if demand.get('status') != 'pool':
        # 已排程但无活跃工单（历史取消/收口遗留）→ 自动回退待排，允许重新排程
        if demand.get('status') == 'scheduled' and not store.has_active_ticket(demand_id):
            demand['status'] = 'pool'
            store.save_demand(demand)
        else:
            return False, 'DEMAND_NOT_POOL', '该需求已排程，请先关闭旧工单', None, None

    route = store.load_route(route_key)
    if route is None:
        return False, 'ROUTE_NOT_FOUND', '路线 %s 不存在' % route_key, None, None

    ok, code, detail = store.validate_route(route['route'], route['steps'], store.role_ids())
    if not ok:
        return False, code, detail or '路线校验失败', None, None

    # v1.5.1 P1（R1.1）：v5 路线加验 plan/allowed（v3/v4 归一化结果天然满足）
    if isinstance(route.get('version'), int) and route['version'] >= 5:
        ok, code, detail = store.validate_route_plan(
            route['route'], route.get('plan'), route.get('allowed'), route['steps'])
        if not ok:
            return False, code, detail or '路线校验失败', None, None

    if route.get('workspace_required') and not workspace:
        return False, 'WORKSPACE_REQUIRED', '该路线要求填写目标仓库', None, None

    return True, '', '', route, demand


def _steps_with_role_name(route):
    """给路线工序补 role_name，供确认执行页展示「提出(提出方)」。"""
    steps = []
    for s in (route or {}).get('steps', []):
        item = dict(s)
        role_id = (s.get('role') or s.get('actor') or '').strip()
        role = store.load_role(role_id) if role_id else None
        item['role_name'] = role['name'] if role else role_id
        steps.append(item)
    return steps


@traveler_bp.route('/api/traveler/tickets/preview', methods=['POST'])
def preview_ticket():
    data = request.get_json(silent=True) or {}
    ok, code, message, route, demand = _resolve_ticket_input(data)
    if not ok:
        return error_response('[%s] %s' % (code, message), 400)
    steps = _steps_with_role_name(route)
    return success_response({
        'demand': {'id': demand['id'], 'title': demand['title'],
                   'project': demand.get('project', '')},
        'route': {'route': route['route'], 'version': route['version'],
                  'title': route['title']},
        'steps': steps,
        'workspace': (data.get('workspace') or '').strip(),
        'sub_session_count': len(steps),
        'root_session_count': 1,
    })


@traveler_bp.route('/api/traveler/tickets')
def list_tickets():
    """工单列表接口（R2.1；P3 新增可选 stage 过滤，status 保留一版 D24）。"""
    status = request.args.get('status', 'all')
    if status not in VALID_TICKET_STATUS:
        return error_response('[BAD_STATUS] 非法的状态值: %s' % status, 400)
    stage = request.args.get('stage')
    if stage and stage not in VALID_STAGES:
        return error_response('[BAD_STAGE] 非法的 stage 值: %s' % stage, 400)
    try:
        limit = request.args.get('limit', default=50, type=int)
    except (TypeError, ValueError):
        limit = 50
    limit = max(1, min(limit, 200))
    items = _ticket_rows(status=None if stage else status, stage=stage, limit=limit)
    return success_response({'items': items})


@traveler_bp.route('/api/traveler/tickets', methods=['POST'])
def create_ticket():
    data = request.get_json(silent=True) or {}
    ok, code, message, route, demand = _resolve_ticket_input(data)
    if not ok:
        return error_response('[%s] %s' % (code, message), 400)

    # v1.5.1 P1（D6/C3）：route_mode 建单时定死、不可中途切换（缺省 fixed）
    route_mode = (data.get('route_mode') or 'fixed').strip()
    if route_mode not in plan.ROUTE_MODES:
        return error_response('[BAD_ROUTE_MODE] route_mode 只能是 %s（建单后不可改）'
                              % '/'.join(plan.ROUTE_MODES), 400)

    ticket = {
        'id': store.next_ticket_id(),
        'demand': demand['id'],
        'route': route['route'],
        'route_version': route['version'],
        'workspace': (data.get('workspace') or '').strip(),
        'status': 'confirmed',
        'current_step': route['steps'][0]['id'] if route['steps'] else '',
        'root_chat': '',
        'created_at': datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
        'finished_at': '',
        'signatures': [],
        'transitions': [],
        'route_mode': route_mode,
        'deviations': [],
    }
    store.save_ticket(ticket)

    demand['status'] = 'scheduled'
    store.save_demand(demand)

    return success_response(store.load_ticket(ticket['id']), '工单已生成')


@traveler_bp.route('/api/traveler/tickets/<ticket_id>')
def ticket_detail(ticket_id):
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return error_response('[TICKET_NOT_FOUND] 工单 %s 不存在' % ticket_id, 404)
    route = store.load_route(ticket['route'])
    demand = store.load_demand(ticket['demand'])
    chats = session_driver.list_ticket_chats(ticket_id)
    code, label, since = calc_stage(ticket, chats=chats)
    return success_response({
        'ticket': ticket, 'route': route, 'demand': demand, 'chats': chats,
        'awaiting_human': store.awaiting_human(ticket),
        # D24：stage* 新增，status 保留在 ticket 里
        'stage': code, 'stage_label': label, 'stage_since': since,
        # v1.5.1 P1（D12）：路径在后端算好，模板/回放脚本只渲染不重算
        'plan_path': plan.plan_path(route or {}),
        'actual_path': plan.actual_path(ticket, route or {}),
        'deviations': ticket.get('deviations', []) or [],
    })


def _first_sentence(text, limit=120):
    """结论首句（工单总览卡片用，§11.2：≤120 字）。"""
    if not text:
        return ''
    for sep in ('。', '！', '？', '\n'):
        if sep in text:
            text = text.split(sep)[0]
            break
    text = text.strip()
    return text[:limit] + ('…' if len(text) > limit else '')


def _chat_rows_for_summary(chats):
    """工单总览 / 打印会话泳道共用取数（v1.5.2 R1.4 · §11.2 数据契约）。

    只读聚合：不落任何写路径；round 按工序内先后 1 起；conclusion 取
    final 首句；evidence 取 final.payload.evidence（缺省回落 verdict_raw）。
    """
    step_chats = [c for c in chats if c.get('step')]
    rows = []
    rounds = {}
    for c in step_chats:
        step = c.get('step') or ''
        rounds[step] = rounds.get(step, 0) + 1
        evs = session_driver.list_events(c['id'], limit=10000)
        final_ev = next((e for e in reversed(evs)
                         if e.get('type') == 'final'
                         and isinstance(e.get('payload'), dict)), None)
        conclusion, evidence = '', []
        if final_ev:
            conclusion = _first_sentence(final_ev['payload'].get('text') or '')
            ev = final_ev['payload'].get('evidence')
            if isinstance(ev, list):
                evidence = [str(x) for x in ev][:2]
        if not evidence and c.get('verdict_raw'):
            try:
                parsed = json.loads(c['verdict_raw'])
                ev = parsed.get('evidence')
                if isinstance(ev, list):
                    evidence = [str(x) for x in ev][:2]
            except (ValueError, TypeError):
                pass
        started, finished = c.get('started_at') or '', c.get('finished_at') or ''
        duration_ms = None
        try:
            if started and finished:
                duration_ms = int((datetime.fromisoformat(finished)
                                   - datetime.fromisoformat(started))
                                  .total_seconds() * 1000)
        except ValueError:
            duration_ms = None
        rows.append({
            'id': c['id'], 'step': step, 'round': rounds[step],
            'status': c.get('status'), 'verdict': c.get('verdict'),
            'role': c.get('role_id') or '',
            'started_at': started, 'finished_at': finished,
            'duration_ms': duration_ms,
            'tokens_in': c.get('tokens_in') or 0,
            'tokens_out': c.get('tokens_out') or 0,
            'tokens_total': (c.get('tokens_in') or 0) + (c.get('tokens_out') or 0),
            'tools_count': sum(1 for e in evs if e.get('type') == 'tool_call'),
            'conclusion': conclusion, 'evidence': evidence,
        })
    return rows, sum(r['tools_count'] for r in rows)


@traveler_bp.route('/api/traveler/tickets/<ticket_id>/summary')
def ticket_summary(ticket_id):
    """工单总览只读聚合（v1.5.2 · §11.2）。零写入，任何失败不产生副作用。"""
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return error_response('[TICKET_NOT_FOUND] 工单 %s 不存在' % ticket_id, 404)
    route = store.load_route(ticket['route']) or {}
    chats = session_driver.list_ticket_chats(ticket_id)
    rows, tools_total = _chat_rows_for_summary(chats)
    role_names = {r['id']: r['name'] for r in store.list_roles()}
    verifier = ''
    for s in (route.get('steps') or []):
        if s.get('type') == '检验':
            verifier = role_names.get(s.get('role') or '', s.get('role') or '')
            break
    code, label, since = calc_stage(ticket, chats=chats)
    total_ms = None
    if rows and all(r['duration_ms'] is not None for r in rows):
        total_ms = sum(r['duration_ms'] for r in rows)
    # 泳道列序 = 计划工序（v5 取 plan；v3/v4 归一化后 plan=全部 steps）。
    # 可选工艺（allowed，steps 里 optional:true）不算计划列——跑到了才是计划外泳道。
    step_types = {s['id']: (s.get('type') or '') for s in (route.get('steps') or [])}
    plan_ids = route.get('plan') or list(step_types.keys())
    return success_response({
        'ticket': {
            'id': ticket['id'], 'status': ticket.get('status'),
            'stage': code, 'stage_label': label, 'stage_since': since,
            'current_step': ticket.get('current_step'),
            'route': ticket.get('route'), 'route_version': route.get('version'),
            'workspace': ticket.get('workspace'),
        },
        'steps': [{'id': sid, 'type': step_types.get(sid, '')} for sid in plan_ids],
        'chats': rows,
        'summary': {
            'total_ms': total_ms,
            'tokens_total': sum(r['tokens_total'] for r in rows),
            'tools_total': tools_total,
            'deviations_count': len(ticket.get('deviations') or []),
            'rework_count': sum(1 for r in rows
                                if r['verdict'] in ('fail', 'rework')),
            'verifier': verifier,
        },
    })


@traveler_bp.route('/api/traveler/tickets/<ticket_id>/propose', methods=['POST'])
def propose_ticket(ticket_id):
    """计划漂移提议的 HTTP 镜像（v1.5.1 P1 · R1.2；与 MCP 同一实现）。

    body {action: follow|jump|insert, target?, reason?}；拒绝零写入，
    体码口径与 v1.5.0 一致（错误走 envelope code）。
    """
    data = request.get_json(silent=True) or {}
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return error_response('[TICKET_NOT_FOUND] 工单 %s 不存在' % ticket_id, 404)
    route = store.load_route(ticket.get('route'))
    if route is None:
        return error_response('[ROUTE_NOT_FOUND] 路线 %s 不存在' % ticket.get('route'), 400)
    try:
        result = plan.propose(ticket, route,
                              (data.get('action') or '').strip(),
                              (data.get('target') or '').strip(),
                              (data.get('reason') or '').strip())
    except plan.ProposeRejected as e:
        msg = '[%s] %s' % (e.code, e.message)
        if e.detail:
            msg = '%s：%s' % (msg, e.detail)
        # 复核观察项①：领域码进 data.code（机器可读），message 文本口径不变
        return error_response(msg, 400, {'code': e.code, 'detail': e.detail or ''})
    return success_response(result, '偏离已接受' if result.get('deviation_id')
                            else '下一道计划工序')


# ─── 会话调度（R2.x，v1.4.0 P2） ──────────────────────

@traveler_bp.route('/api/traveler/tickets/<ticket_id>/start', methods=['POST'])
def start_ticket(ticket_id):
    result = dispatch.start_ticket(ticket_id)
    if not result.get('ok'):
        code = result.get('code') or 'START_FAILED'
        return error_response('[%s] %s' % (code, result.get('detail') or code), 400)
    return success_response(result.get('ticket'), '已开始执行')


@traveler_bp.route('/api/traveler/tickets/<ticket_id>/resume', methods=['POST'])
def resume_ticket(ticket_id):
    result = dispatch.resume_ticket(ticket_id)
    if not result.get('ok'):
        code = result.get('code') or 'RESUME_FAILED'
        return error_response('[%s] %s' % (code, result.get('detail') or code), 400)
    return success_response(result.get('ticket'), '已继续')


@traveler_bp.route('/api/traveler/tickets/<ticket_id>/cancel', methods=['POST'])
def cancel_ticket(ticket_id):
    result = dispatch.cancel_ticket(ticket_id)
    if not result.get('ok'):
        code = result.get('code') or 'CANCEL_FAILED'
        return error_response('[%s] %s' % (code, result.get('detail') or code), 400)
    return success_response(result.get('ticket'), '已取消')


@traveler_bp.route('/api/traveler/tickets/<ticket_id>/step/<step>/run', methods=['POST'])
def run_ticket_step(ticket_id, step):
    result = dispatch.run_ticket_step(ticket_id, step, trigger='manual')
    if not result.get('ok'):
        code = 409 if result.get('code') == 'CLAIM_CONFLICT' else 400
        return error_response('[%s] %s' % (result.get('code'), result.get('detail') or result.get('code')), code)
    return success_response({'chat_id': result['chat_id']}, '已受理')


@traveler_bp.route('/api/traveler/tickets/<ticket_id>/step/<step>/skip', methods=['POST'])
def skip_ticket_step(ticket_id, step):
    data = request.get_json(silent=True) or {}
    reason = data.get('reason') or ''
    result = dispatch.skip_ticket_step(ticket_id, step, reason)
    if not result.get('ok'):
        return error_response('[%s] %s' % (result.get('code'), result.get('detail') or result.get('code')), 400)
    return success_response(result.get('ticket'), '已免除')


@traveler_bp.route('/api/traveler/tickets/<ticket_id>/step/<step>/decide', methods=['POST'])
def decide_ticket_step(ticket_id, step):
    """人工判定（v1.4.2 R1.2）：pass / fail / rework / resume。"""
    data = request.get_json(silent=True) or {}
    action = (data.get('action') or '').strip()
    result = dispatch.decide_ticket_step(
        ticket_id, step, action,
        reason=data.get('reason') or '',
        target=data.get('target') or '',
        note=data.get('note') or '')
    if not result.get('ok'):
        return error_response('[%s] %s' % (result.get('code'), result.get('detail') or result.get('code')), 400)
    return success_response(result.get('ticket'), '已判定')


@traveler_bp.route('/api/traveler/tickets/<ticket_id>/message', methods=['POST'])
def send_ticket_message(ticket_id):
    """续话扇出（P4 · R4.1/D25/D26）：消息落 running chat 的 user 事件。

    text 空 → 400 TEXT_REQUIRED（零写入）；无 running chat → 409
    NO_RUNNING_CHAT（零写入）；成功 → {chat_id, seq, job_id, queued}。
    """
    data = request.get_json(silent=True) or {}
    text = (data.get('text') or '').strip()
    if not text:
        return error_response('[TEXT_REQUIRED] 消息不能为空', 400)
    result = dispatch.append_user_message(
        ticket_id, text, client_msg_id=(data.get('client_msg_id') or '').strip())
    if not result.get('ok'):
        status = 404 if result.get('code') == 'TICKET_NOT_FOUND' else 409
        return error_response('[%s] %s' % (result.get('code'),
                                           result.get('detail') or result.get('code')), status)
    return success_response({
        'chat_id': result['chat_id'], 'seq': result['seq'],
        'job_id': result['job_id'], 'queued': True,
    }, '已入队')


@traveler_bp.route('/api/traveler/chats/<chat_id>/events')
def chat_events(chat_id):
    before_seq = request.args.get('before_seq', type=int)
    after_seq = request.args.get('after_seq', type=int)
    limit = request.args.get('limit', default=50, type=int)
    events = dispatch.ticket_events(chat_id, before_seq=before_seq, after_seq=after_seq, limit=limit)
    if events is None:
        return error_response('[CHAT_NOT_FOUND] 会话 %s 不存在' % chat_id, 404)
    return success_response(events)


# ─── 会话总览（P3 · 只读；§13.2） ─────────────────────

CHAT_STATUS_FILTERS = ('all', 'attention', 'running', 'failed', 'done')

_VERDICT_LABELS = {'pass': '通过', 'fail': '失败', 'rework': '退回', 'need_human': '待人工'}
_VERDICT_CLS = {'pass': 'pass', 'fail': 'fail', 'rework': 'rework', 'need_human': 'need_human'}


def _fmt_chat_dur(ms):
    if ms is None:
        return '—'
    s = max(0, int(ms) // 1000)
    if s < 60:
        return '%ds' % s
    m, s = divmod(s, 60)
    if m < 60:
        return '%dm%02ds' % (m, s)
    h, m = divmod(m, 60)
    return '%dh%02dm' % (h, m)


def _fmt_chat_tokens(n):
    n = n or 0
    if n >= 1000:
        return '%.1fk' % (n / 1000.0)
    return str(n)


def _fmt_chat_ts(ts):
    if not ts:
        return '—'
    return ts[5:16].replace('T', ' ')


def _chat_status_label(row):
    s, v = row['status'], row['verdict']
    if s == 'running':
        return '运行中'
    if s == 'pending':
        return '排队中'
    if s == 'interrupted':
        return '中断'
    if s == 'lost':
        return '失败'
    if s == 'done':
        return _VERDICT_LABELS.get(v, '完成')
    return s or '—'


def _chat_status_cls(row):
    s, v = row['status'], row['verdict']
    if s == 'running':
        return 'run'
    if s == 'pending':
        return 'wait'
    if s in ('interrupted', 'lost'):
        return 'alert'
    if s == 'done':
        return {'pass': 'done', 'fail': 'alert', 'rework': 'alert',
                'need_human': 'attention'}.get(v, 'done')
    return 'wait'


def _chat_status_desc(row):
    """无 final 时的结论列兜底（§13.3：进行中：<工序> / 排队中 / —）。"""
    s = row['status']
    if s == 'running':
        return '进行中：%s' % row['step'] if row['step'] else '进行中'
    if s == 'pending':
        return '排队中'
    return '—'


def _chat_status_matches(row, status):
    """§13.2 状态筛选语义（attention/failed 用 verdict 或 status 合成）。"""
    if not status or status == 'all':
        return True
    s, v = row['status'], row['verdict']
    if status == 'attention':
        return v == 'need_human'
    if status == 'running':
        # R3.1 修复：排队中（pending）也是"没结束"，并入"进行中"，
        # 保证四个筛选互斥且全覆盖（sum(四类) == 全部，09 原则 2）。
        return s in ('running', 'pending')
    if status == 'failed':
        return s in ('interrupted', 'lost') or v == 'fail'
    if status == 'done':
        return s == 'done' and v not in ('fail', 'need_human')
    return True


def _all_chat_rows():
    """只读聚合全部会话行（P3 会话总览 + P2 手工会话）。round：工单按 (工单, 工序)
    内先后 1 起、手工会话恒 1（A27 不串号）；project：手工读列、工单读时反查（D11）；
    conclusion 取最后一条 final 的 text 首句（≤80 字，无则 None）。"""
    from domain.models import TravelerChat
    chats = TravelerChat.query.order_by(TravelerChat.id.asc()).all()
    role_names = {r['id']: r['name'] for r in store.list_roles()}
    # 工单 project 反查（D11）：ticket_id -> ticket -> demand -> project（读时不写回）
    demand_project = {}
    for t in store.list_tickets(limit=None):
        d = store.load_demand(t.get('demand'))
        demand_project[t['id']] = (d or {}).get('project') or ''
    rounds = {}
    rows = []
    for c in chats:
        cd = c.to_dict()
        is_manual = cd.get('ticket_id') is None
        # round：手工恒 1；工单按 (ticket_id, step) 内先后 1 起（A27）
        if is_manual:
            round_n = 1
        else:
            key = (cd['ticket_id'], cd.get('step') or '')
            rounds[key] = rounds.get(key, 0) + 1
            round_n = rounds[key]
        # project：手工读 project 列；工单读时反查（D11 不写回）
        project = (cd.get('project') or '') if is_manual else demand_project.get(cd['ticket_id'], '')
        evs = session_driver.list_events(cd['id'], limit=10000)
        final_ev = next((e for e in reversed(evs)
                         if e.get('type') == 'final'
                         and isinstance(e.get('payload'), dict)), None)
        conclusion = None
        if final_ev:
            conclusion = _first_sentence(final_ev['payload'].get('text') or '', 80) or None
        started, finished = cd.get('started_at') or '', cd.get('finished_at') or ''
        duration_ms = None
        if started and finished:
            try:
                duration_ms = int((datetime.fromisoformat(finished)
                                   - datetime.fromisoformat(started)).total_seconds() * 1000)
            except ValueError:
                duration_ms = None
        role_id = cd.get('role_id') or ''
        row = {
            'id': cd['id'], 'ticket_id': cd['ticket_id'],
            'project': project or None,
            'step': cd.get('step') or '', 'round': round_n,
            'role_id': role_id, 'role_name': role_names.get(role_id, role_id),
            'status': cd.get('status'), 'verdict': cd.get('verdict'),
            'conclusion': conclusion,
            'tokens_total': (cd.get('tokens_in') or 0) + (cd.get('tokens_out') or 0),
            'duration_ms': duration_ms,
            'started_at': started, 'finished_at': finished,
            'attention': cd.get('verdict') == 'need_human',
        }
        row['status_label'] = _chat_status_label(row)
        row['status_cls'] = _chat_status_cls(row)
        row['status_desc'] = _chat_status_desc(row)
        row['verdict_label'] = _VERDICT_LABELS.get(row['verdict'], '')
        row['verdict_cls'] = _VERDICT_CLS.get(row['verdict'], 'none')
        row['duration_label'] = _fmt_chat_dur(duration_ms)
        row['tokens_label'] = _fmt_chat_tokens(row['tokens_total'])
        row['finished_label'] = _fmt_chat_ts(finished)
        rows.append(row)
    # 排序：finished_at desc（null 排最后，started_at 兜底）
    finished_rows = [r for r in rows if r['finished_at']]
    open_rows = [r for r in rows if not r['finished_at']]
    finished_rows.sort(key=lambda r: r['finished_at'], reverse=True)
    open_rows.sort(key=lambda r: r['started_at'] or '', reverse=True)
    return finished_rows + open_rows


def _chat_status_counts(rows):
    """各状态筛选的计数（供 chips 徽标；与行同源，09 原则 5）。"""
    counts = {'all': len(rows)}
    for key in ('attention', 'running', 'failed', 'done'):
        counts[key] = sum(1 for r in rows if _chat_status_matches(r, key))
    return counts


def _chat_row_contract(r):
    """收敛到 §13.2 数据契约字段（不泄漏展示专用字段）。"""
    return {
        'id': r['id'], 'ticket_id': r['ticket_id'], 'project': r.get('project'),
        'step': r['step'],
        'round': r['round'], 'role_id': r['role_id'], 'role_name': r['role_name'],
        'status': r['status'], 'verdict': r['verdict'],
        'conclusion': r['conclusion'], 'tokens_total': r['tokens_total'],
        'duration_ms': r['duration_ms'], 'started_at': r['started_at'],
        'finished_at': r['finished_at'], 'attention': r['attention'],
    }


@traveler_bp.route('/api/traveler/chats')
def list_chats():
    """只读会话列表（P3 · §13.2）。DELETE/POST/PUT 由蓝图 405 兜底。"""
    status = request.args.get('status', 'all')
    if status not in CHAT_STATUS_FILTERS:
        status = 'all'
    step = (request.args.get('step') or '').strip()
    role = (request.args.get('role') or '').strip()
    limit = min(max(request.args.get('limit', default=50, type=int) or 50, 1), 100)
    offset = max(request.args.get('offset', default=0, type=int) or 0, 0)

    all_rows = _all_chat_rows()
    counts = _chat_status_counts(all_rows)
    rows = all_rows
    if step:
        rows = [r for r in rows if r['step'] == step]
    if role:
        rows = [r for r in rows if r['role_id'] == role]
    filtered = [r for r in rows if _chat_status_matches(r, status)]
    total = len(filtered)
    page = filtered[offset:offset + limit]
    return success_response({
        'total': total,
        'counts': counts,
        'rows': [_chat_row_contract(r) for r in page],
    })


@traveler_bp.route('/api/traveler/chats', methods=['POST'])
def create_manual_chat():
    """建手工会话（P2 D12/A18）：{project, prompt} → run_manual；dsh 不可用当场报错。"""
    data = request.get_json(silent=True) or {}
    prompt = (data.get('prompt') or '').strip()
    project = (data.get('project') or '').strip() or None
    if not prompt:
        return error_response('[PROMPT_REQUIRED] prompt 不能为空', 400)
    res = dispatch.run_manual(prompt, project)
    if not res.get('ok'):
        return error_response('[%s] %s' % (res.get('code'), res.get('detail')), 400)
    return success_response({'chat_id': res['chat_id']})


@traveler_bp.route('/api/traveler/chat/<chat_id>')
def get_chat_api(chat_id):
    """会话详情数据（P2 §14.1 GET /api/traveler/chat/<id>；手工/工单同源）。"""
    chat = session_driver.get_chat(chat_id)
    if chat is None:
        return error_response('[CHAT_NOT_FOUND] 会话 %s 不存在' % chat_id, 404)
    return success_response(chat)


@traveler_bp.route('/api/traveler/chat/<chat_id>/message', methods=['POST'])
def manual_chat_message(chat_id):
    """手工会话续话（P2 D12/A21）：{text} → resume_manual 复用 dsh_session_id。"""
    chat = session_driver.get_chat(chat_id)
    if chat is None:
        return error_response('[CHAT_NOT_FOUND] 会话 %s 不存在' % chat_id, 404)
    if chat.get('ticket_id') is not None:
        return error_response('[NOT_MANUAL] 非手工会话，续话走工单消息端点', 400)
    data = request.get_json(silent=True) or {}
    text = (data.get('text') or data.get('message') or '').strip()
    if not text:
        return error_response('[PROMPT_REQUIRED] 消息不能为空', 400)
    res = dispatch.resume_manual(chat_id, text)
    if not res.get('ok'):
        return error_response('[%s] %s' % (res.get('code'), res.get('detail')), 400)
    return success_response({'chat_id': chat_id})


def _render_chats_list(ctx):
    """?tab=chats 渲染分支：chips 计数 / 首屏行 / 分页都由只读聚合同源给出。"""
    status = request.args.get('status', 'all')
    if status not in CHAT_STATUS_FILTERS:
        status = 'all'
    offset = max(request.args.get('offset', default=0, type=int) or 0, 0)
    limit = 50
    all_rows = _all_chat_rows()
    counts = _chat_status_counts(all_rows)
    filtered = [r for r in all_rows if _chat_status_matches(r, status)]
    total = len(filtered)
    page = filtered[offset:offset + limit]
    today = datetime.now().strftime('%Y-%m-%d')
    today_count = sum(1 for r in filtered
                      if (r['finished_at'] or r['started_at'] or '').startswith(today))
    ctx.update(chats=page, total=total, counts=counts, status=status,
               offset=offset, has_more=(offset + len(page) < total),
               today_count=today_count)
    return render_template('chats_list.html', **ctx)


# ─── 执行（D14 异步） ────────────────────────────────

@traveler_bp.route('/api/traveler/card/<card_id>/run', methods=['POST'])
def run_card_step(card_id):
    data = request.get_json(silent=True) or {}
    step = (data.get('step') or '').strip()
    if not step:
        return error_response('缺少 step 参数')

    result = dispatch.run_step(card_id, step, trigger='manual')
    if not result.get('ok'):
        code = 409 if result.get('code') == 'CLAIM_CONFLICT' else 400
        return error_response(result.get('detail') or result.get('code'), code)
    return success_response({'run_id': result['run_id']}, '已受理')


@traveler_bp.route('/api/traveler/run/<int:run_id>')
def run_status(run_id):
    run = dispatch.get_run(run_id)
    if run is None:
        return error_response('运行记录不存在', 404)
    return success_response(run)


# ─── 挂定时（A15：只读工序才允许） ────────────────────

@traveler_bp.route('/api/traveler/card/<card_id>/schedule', methods=['POST'])
def schedule_step(card_id):
    data = request.get_json(silent=True) or {}
    step = (data.get('step') or '').strip()
    cron = (data.get('cron_expression') or '0 9 * * *').strip()

    card = store.load_card(card_id)
    if card is None:
        return error_response('卡不存在', 404)
    route = store.load_route(card['route'])
    step_def = store.find_step(route, step)
    if step_def is None:
        return error_response('工序不存在', 404)

    # A15：定时只跑只读，写操作工序挂 cron 在挂任务时拒绝，不落库
    if step_def.get('type') not in store.READ_ONLY_STEPS:
        return error_response('工序「%s」是写操作工序，禁止挂定时任务（A15）' % step, 400)

    from domain.models import AutomationTask
    task = AutomationTask(
        name='巡检 %s·%s' % (card_id, step),
        prompt='执行随工单 %s 的「%s」工序（定时巡检）' % (card_id, step),
        cron_expression=cron,
        schedule_config=json.dumps(
            {'traveler': {'card_id': card_id, 'step': step}}, ensure_ascii=False),
        is_active=True,
    )
    db.session.add(task)
    db.session.commit()
    return success_response(task.to_dict(), '已挂定时任务')


# ─── 打印（R3.9 独立模板） ───────────────────────────

@traveler_bp.route('/traveler/card/<card_id>/print')
def print_card(card_id):
    card = store.load_card(card_id)
    if card is None:
        return '卡不存在', 404
    route = store.load_route(card['route'])
    return render_template('card_print.html', card=card, route=route)


@traveler_bp.route('/traveler/ticket/<ticket_id>/print')
def print_ticket(ticket_id):
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return '工单不存在', 404
    route = store.load_route(ticket['route'])
    demand = store.load_demand(ticket['demand'])
    chats = session_driver.list_ticket_chats(ticket_id)
    role_names = {r['id']: r['name'] for r in store.list_roles()}
    # R3.6（A7）：打印状态行取 stage_label（C2：打印不带按钮）
    _code, stage_label, _since = calc_stage(ticket, chats=chats)
    # v1.5.2 P1（R1.5）：会话泳道节共用 summary 取数（轮次/结论首句/证据）
    chat_rows, _tools_total = _chat_rows_for_summary(chats)
    return render_template('ticket_print.html', ticket=ticket, route=route,
                           demand=demand, chats=chats, chat_rows=chat_rows,
                           role_names=role_names,
                           stage_label=stage_label,
                           now=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))


# ─── 作业状态（R2.6 / A16） ──────────────────────────

@traveler_bp.route('/api/ops/status')
def ops_status():
    return success_response(dispatch.ops_status())


@traveler_bp.route('/api/ops/attention')
def ops_attention():
    """作业段「待处理」（A16）。

    traveler-svc 独立化（v1.5.0 P1）后只保留工单自身的待处理项（卡死工单）；
    wiki 审批 / 公共库同步 / 编译失败三类属于 PLW 的域，不在本服务。
    """
    items = []
    try:
        # 卡死工单（R2.5 待处理队列三要素之一，A16）：口径与 ops_status 的 stuck 一致
        stuck = dispatch.stuck_runs()
        if stuck:
            first = stuck[0]
            if len(stuck) == 1:
                items.append({
                    'type': 'stuck_run',
                    'text': '工单 %s 卡死，待回收' % first.card_id,
                    'link': '/traveler?card=%s' % first.card_id,
                    'action_label': '查看',
                })
            else:
                items.append({
                    'type': 'stuck_run',
                    'text': '%d 张工单卡死，待回收' % len(stuck),
                    'link': '/traveler',
                    'action_label': '查看',
                })
    except Exception:
        pass

    return success_response({'items': items})
