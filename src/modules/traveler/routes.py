"""随工单路由（v1.3.0 P3）。

- /traveler：三栏工作台（泳道 / 卡详情 / 内嵌会话）
- 建卡（A14 建卡时校验路线不变量）
- 跑工序（D14 异步：POST 返回 run_id，GET 轮询）
- 挂定时（A15：只读工序才允许挂 cron）
- 打印视图（R3.9 独立模板，不 extends base.html）
- /api/ops/status（R2.6 顶栏徽章）/ /api/ops/attention（A16 待处理）
"""
import json

from flask import Blueprint, render_template, request

from extensions import db
from common import traveler_store as store
from common import dispatch
from common.response import success_response, error_response
from .models import TravelerRun  # noqa: F401  # 确保 model 注册（db.create_all 建表）

traveler_bp = Blueprint('traveler', __name__, template_folder='templates')


@traveler_bp.route('/traveler')
def traveler_page():
    return render_template('traveler.html', active_view='traveler')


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
