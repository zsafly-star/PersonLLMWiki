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
from common import traveler_store as store
from common import dispatch
from common import session_driver
from common.response import success_response, error_response
from .models import TravelerRun  # noqa: F401  # 确保 model 注册（db.create_all 建表）

traveler_bp = Blueprint('traveler', __name__, template_folder='templates')


# v1.4.1 四选项卡（D1/D2/D3）：tab 白名单 + 工单状态白名单
TAB_KEYS = ('pool', 'run', 'routes', 'roles')
VALID_TICKET_STATUS = ('all', 'running', 'confirmed', 'paused', 'verified', 'cancelled')


def _traveler_context(tab):
    """四 tab 共用的渲染上下文（tab 选中态 + 徽标数，D6）。"""
    tickets = store.list_tickets()
    running_count = sum(1 for t in tickets if t.get('status') == 'running')
    need_human_count = sum(1 for t in tickets if store.awaiting_human(t) is not None)
    return {
        'active_view': 'traveler',
        'tab': tab,
        'pool_pending': len(store.list_demands(status='pool')),
        'running_count': running_count,
        'need_human_count': need_human_count,
    }


def _ticket_rows(status, limit=200):
    """工单列表行（含需求标题 + 待人工标记），供列表页与 API 共用（R2.1/R2.2）。"""
    rows = []
    for t in store.list_tickets(status=status, limit=limit):
        d = store.load_demand(t.get('demand'))
        rows.append({
            'id': t['id'], 'demand': t['demand'],
            'title': (d or {}).get('title', ''),
            'route': t['route'], 'route_version': t['route_version'],
            'status': t['status'], 'current_step': t['current_step'],
            'workspace': t['workspace'], 'created_at': t['created_at'],
            'finished_at': t['finished_at'],
            'need_human': store.awaiting_human(t) is not None,
        })
    return rows


def _ticket_status_counts():
    """各状态工单计数（供列表页 chips 徽标）。"""
    counts = {s: 0 for s in VALID_TICKET_STATUS if s != 'all'}
    for t in store.list_tickets():
        s = t.get('status')
        if s in counts:
            counts[s] += 1
    return counts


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
            return render_template('traveler.html', ticket_id=ticket_id,
                                   status=request.args.get('status', ''), **ctx)
        status = request.args.get('status', 'running')
        if status not in VALID_TICKET_STATUS:
            status = 'running'
        return render_template('tickets_list.html',
                               status=status,
                               status_counts=_ticket_status_counts(),
                               tickets=_ticket_rows(status),
                               **ctx)
    if tab == 'routes':
        role_names = {r['id']: r['name'] for r in store.list_roles()}
        return render_template('routes.html', routes=store.list_routes(),
                               role_names=role_names, **ctx)
    if tab == 'roles':
        return render_template('roles.html', roles=store.list_roles(), **ctx)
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
    ctx['status'] = ''
    return render_template('traveler.html', **ctx)


@traveler_bp.route('/traveler/chat/<chat_id>')
def chat_page(chat_id):
    chat = session_driver.get_chat(chat_id)
    if chat is None:
        return '会话不存在', 404
    role_name = ''
    if chat.get('role_id'):
        role = store.load_role(chat.get('role_id'))
        role_name = role['name'] if role else chat.get('role_id')
    return render_template('chat_log.html', active_view='traveler', chat=chat, role_name=role_name)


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
    """工单列表接口（R2.1）。status ∈ VALID_TICKET_STATUS，非法 → 400 BAD_STATUS。"""
    status = request.args.get('status', 'all')
    if status not in VALID_TICKET_STATUS:
        return error_response('[BAD_STATUS] 非法的状态值: %s' % status, 400)
    try:
        limit = request.args.get('limit', default=50, type=int)
    except (TypeError, ValueError):
        limit = 50
    limit = max(1, min(limit, 200))
    return success_response({'items': _ticket_rows(status, limit)})


@traveler_bp.route('/api/traveler/tickets', methods=['POST'])
def create_ticket():
    data = request.get_json(silent=True) or {}
    ok, code, message, route, demand = _resolve_ticket_input(data)
    if not ok:
        return error_response('[%s] %s' % (code, message), 400)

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
    return success_response({
        'ticket': ticket, 'route': route, 'demand': demand, 'chats': chats,
        'awaiting_human': store.awaiting_human(ticket),
    })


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


@traveler_bp.route('/api/traveler/chats/<chat_id>/events')
def chat_events(chat_id):
    before_seq = request.args.get('before_seq', type=int)
    after_seq = request.args.get('after_seq', type=int)
    limit = request.args.get('limit', default=50, type=int)
    events = dispatch.ticket_events(chat_id, before_seq=before_seq, after_seq=after_seq, limit=limit)
    if events is None:
        return error_response('[CHAT_NOT_FOUND] 会话 %s 不存在' % chat_id, 404)
    return success_response(events)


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

    from modules.automation.models import AutomationTask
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

    try:
        from common.scheduler import reload_automation_jobs
        reload_automation_jobs()
    except Exception:
        pass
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
    return render_template('ticket_print.html', ticket=ticket, route=route,
                           demand=demand, chats=chats, role_names=role_names,
                           now=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))


# ─── 作业状态（R2.6 / A16） ──────────────────────────

@traveler_bp.route('/api/ops/status')
def ops_status():
    return success_response(dispatch.ops_status())


@traveler_bp.route('/api/ops/attention')
def ops_attention():
    """作业段「待处理」（A16：自原工作台待处理队列迁入）。"""
    items = []
    try:
        from modules.wiki.models import WikiPage
        pending_count = WikiPage.query.filter_by(review_status='pending').count()
        if pending_count > 0:
            items.append({
                'type': 'pending',
                'text': '%d 条概念等待审批' % pending_count,
                'link': '/wiki',
                'action_label': '去审批',
            })
    except Exception:
        pass

    try:
        from common.sync_service import get_sync_status
        sync = get_sync_status()
        if sync.get('new_concepts_count', 0) > 0:
            items.append({
                'type': 'new_concepts',
                'text': '公共库新增 %d 个概念' % sync['new_concepts_count'],
                'link': '/wiki',
                'action_label': '浏览',
            })
    except Exception:
        pass

    try:
        from modules.automation.models import TaskRun
        failed = TaskRun.query.filter(
            TaskRun.status == 'error'
        ).order_by(TaskRun.id.desc()).limit(3).all()
        if failed:
            items.append({
                'type': 'build_error',
                'text': '最近编译有 %d 项失败' % len(failed),
                'link': '/automation',
                'action_label': '查看',
            })
    except Exception:
        pass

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
