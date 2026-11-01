"""随工单派工引擎（v1.3.0 P3）。

单一执行入口（D9/A10）：全仓唯二 run_headless 封装
- run_step(card_id, step, trigger)：resolve → claim → execute
- run_adhoc(prompt, cwd, role)：无卡场景（如 wiki 概念分析）

领卡租约（R3.5）：锁文件 O_CREAT|O_EXCL，内容 pid + 时间；超时或进程不存在
则回收；领不到直接返回 CLAIM_CONFLICT，不重试。
异步（D14）：run_step 只做「resolve + claim + 起线程」，立即返回 run_id。
僵死收口（R3.5/A17）：reap_interrupted 把所有 running 置 interrupted + 释放租约。
结构化回执（R3.6）：{ok, code, detail, artifacts, exit_code}，另开字段，不复用
automation 的 TaskRun.result。
卡读写纪律（C7）：卡的读/改状态/写回在租约内完成；写入走 store.save_card 的
临时文件 + os.replace。
"""
import json
import os
import threading
from datetime import datetime, timedelta

from config import Config
from common import traveler_store as store
from common import session_driver
from common import transition

# 租约超时（须 > run_headless 的 600s 超时）
LOCK_TIMEOUT = timedelta(seconds=900)

# 单工单最大派发次数（含退回重做，防跑飞，PRD §14）
MAX_STEPS_PER_TICKET = 20


def _locks_dir():
    return os.path.join(Config.TRAVELER_PATH, 'locks')


def _lock_path(card_id, step):
    return os.path.join(_locks_dir(), card_id + '.' + step + '.lock')


def _pid_alive(pid):
    """判断进程是否存活（跨平台；Windows 用 OpenProcess，其余回退 os.kill）。"""
    if pid is None or pid <= 0:
        return False
    try:
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        exit_code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        kernel32.CloseHandle(handle)
        return bool(ok) and exit_code.value == STILL_ACTIVE
    except Exception:
        try:
            os.kill(pid, 0)
            return True
        except (OSError, AttributeError):
            return False


def _read_lock(lock_path):
    """读锁文件，返回 (pid, iso_time)；解析失败返回 (None, None)。"""
    try:
        with open(lock_path, 'r', encoding='utf-8') as f:
            content = f.read()
    except IOError:
        return None, None
    pid = None
    ts = None
    for line in content.splitlines():
        if line.startswith('pid:'):
            try:
                pid = int(line.split(':', 1)[1].strip())
            except ValueError:
                pid = None
        elif line.startswith('time:'):
            ts = line.split(':', 1)[1].strip()
    return pid, ts


def _try_reap_lock(lock_path):
    """回收超时/僵尸锁（R3.5）。返回 True 表示已回收。"""
    if not os.path.isfile(lock_path):
        return False
    pid, ts = _read_lock(lock_path)
    if ts:
        try:
            lock_time = datetime.fromisoformat(ts)
            if datetime.now() - lock_time > LOCK_TIMEOUT:
                os.remove(lock_path)
                return True
        except ValueError:
            pass
    if pid is not None and not _pid_alive(pid):
        try:
            os.remove(lock_path)
        except OSError:
            pass
        return True
    return False


def _claim(card_id, step):
    """领卡租约：O_CREAT|O_EXCL 原子创建锁文件。返回 lock_path 或 None。"""
    os.makedirs(_locks_dir(), exist_ok=True)
    lock_path = _lock_path(card_id, step)
    _try_reap_lock(lock_path)
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return None
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write('pid: %d\ntime: %s\n' % (os.getpid(), datetime.now().isoformat()))
    return lock_path


def _release(lock_path):
    try:
        if lock_path and os.path.isfile(lock_path):
            os.remove(lock_path)
    except OSError:
        pass


def _next_step(route, steps):
    for s in route.get('steps', []):
        sig = steps.get(s.get('id'))
        if not sig or not sig.get('done'):
            return s.get('id')
    return ''


def _all_done(route, steps):
    for s in route.get('steps', []):
        if s.get('optional'):
            continue
        sig = steps.get(s.get('id'))
        if not sig or not sig.get('done'):
            return False
    return True


def _build_prompt(card, route, step_def, role_spec):
    card_abs = store.card_path(card['id'])
    lines = [
        '你是随工单「%s」角色，执行卡 %s 的「%s」工序。' % (
            step_def.get('actor', ''), card['id'], step_def.get('id', '')),
        '卡文件（绝对路径）：%s' % card_abs,
        '路线：%s（%s）' % (card.get('route', ''), route.get('title', '')),
        '出口判据：%s' % step_def.get('exit', ''),
    ]
    if step_def.get('gate'):
        lines.append('门槛：%s' % step_def.get('gate'))
    if role_spec:
        lines.append('\n【角色规范】\n' + role_spec)
    lines.append('\n完成后把证据路径与结论写回卡文件对应工序签（steps.<工序>.done/by/evidence）。')
    return '\n'.join(lines)


def _finalize_card(card, step, step_def, route, result):
    """在租约内写回卡：签工序 + 推进当前工序（C7）。"""
    steps = card.get('steps', {})
    sig = steps.get(step, {})
    if not isinstance(sig, dict):
        sig = {}
    sig['at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    if result.get('ok'):
        sig['done'] = True
        sig['by'] = step_def.get('actor', '')
        sig['evidence'] = result.get('detail', '')
        steps[step] = sig
        card['steps'] = steps
        card['current_step'] = _next_step(route, steps)
        if _all_done(route, steps):
            card['status'] = 'verified'
    else:
        sig['done'] = False
        sig['by'] = ''
        sig['evidence'] = result.get('detail', '')
        steps[step] = sig
        card['steps'] = steps
        on_fail = step_def.get('on_fail')
        if on_fail:
            card['current_step'] = on_fail
            if on_fail in steps and isinstance(steps[on_fail], dict):
                steps[on_fail]['done'] = False
                steps[on_fail]['by'] = ''
    store.save_card(card)


# ─── run 记录（traveler_run 表，SQLAlchemy model）───

def _create_run(card_id, step, trigger):
    from modules.traveler.models import TravelerRun
    from extensions import db
    run = TravelerRun(card_id=card_id, step=step, trigger=trigger, status='running')
    db.session.add(run)
    db.session.commit()
    return run.id


def _update_run(run_id, status, result=None):
    from modules.traveler.models import TravelerRun
    from extensions import db
    run = TravelerRun.query.get(run_id)
    if run is None:
        return
    run.status = status
    run.finished_at = datetime.utcnow()
    if result is not None:
        run.result = json.dumps(result, ensure_ascii=False)
    db.session.commit()


def get_run(run_id):
    from modules.traveler.models import TravelerRun
    run = TravelerRun.query.get(run_id)
    return run.to_dict() if run is not None else None


# ─── 执行 ──────────────────────────────────────────────

def _execute(app, run_id, card_id, step, trigger, lock_path):
    """后台线程：租约内执行一道工序（D14 异步）。"""
    with app.app_context():
        try:
            card = store.load_card(card_id)
            if card is None:
                _update_run(run_id, 'error', {
                    'ok': False, 'code': 'CARD_NOT_FOUND',
                    'detail': '卡不存在', 'artifacts': [], 'exit_code': None})
                return
            route = store.load_route(card['route'])
            step_def = store.find_step(route, step)
            role_key = store.ACTOR_TO_ROLE_KEY.get(step_def.get('actor', ''), '')
            role_spec = store.load_role_spec(role_key) if role_key else None
            prompt = _build_prompt(card, route, step_def, role_spec)

            from common import dsh_bridge
            hr = dsh_bridge.run_headless(prompt, cwd=card.get('workspace') or None)

            result = {
                'ok': hr.get('success', False),
                'code': '' if hr.get('success') else 'STEP_FAILED',
                'detail': (hr.get('output') if hr.get('success') else hr.get('error')) or '',
                'artifacts': [],
                'exit_code': hr.get('exit_code'),
            }
            _finalize_card(card, step, step_def, route, result)
            _update_run(run_id, 'ok' if result['ok'] else 'error', result)
        except Exception as e:
            _update_run(run_id, 'error', {
                'ok': False, 'code': 'EXEC_ERROR',
                'detail': str(e), 'artifacts': [], 'exit_code': None})
        finally:
            _release(lock_path)


def run_step(card_id, step, trigger='manual'):
    """执行一道工序（D9：resolve → claim → execute）。

    返回 {ok, run_id} 或 {ok: False, code, detail}（CLAIM_CONFLICT 等）。
    须在 app context 内调用（HTTP 请求 / scheduler 的 app_context）。
    """
    card = store.load_card(card_id)
    if card is None:
        return {'ok': False, 'code': 'CARD_NOT_FOUND', 'detail': '卡 %s 不存在' % card_id}
    route = store.load_route(card['route'])
    if route is None:
        return {'ok': False, 'code': 'ROUTE_NOT_FOUND',
                'detail': '路线 %s 不存在' % card['route']}
    step_def = store.find_step(route, step)
    if step_def is None:
        return {'ok': False, 'code': 'STEP_NOT_FOUND',
                'detail': '工序 %s 不在路线 %s 中' % (step, card['route'])}

    lock_path = _claim(card_id, step)
    if lock_path is None:
        return {'ok': False, 'code': 'CLAIM_CONFLICT',
                'detail': '卡 %s 工序 %s 已被领取' % (card_id, step)}

    from flask import current_app
    app = current_app._get_current_object()
    run_id = _create_run(card_id, step, trigger)
    threading.Thread(
        target=_execute, args=(app, run_id, card_id, step, trigger, lock_path),
        daemon=True,
    ).start()
    return {'ok': True, 'run_id': run_id}


def run_adhoc(prompt, cwd=None, role=''):
    """无卡场景（如 wiki 概念「用智能体分析」）。同步调用，返回结构化回执。"""
    from common import dsh_bridge
    hr = dsh_bridge.run_headless(prompt, cwd=cwd)
    return {
        'ok': hr.get('success', False),
        'code': '' if hr.get('success') else 'STEP_FAILED',
        'detail': (hr.get('output') if hr.get('success') else hr.get('error')) or '',
        'artifacts': [],
        'exit_code': hr.get('exit_code'),
    }


# ─── 僵死收口 / 状态 ──────────────────────────────────

def reap_interrupted():
    """僵死收口（R3.5/A17）：把所有 running 置 interrupted + 释放租约。

    在启动序列（bootstrap）调用，须 app context 内。
    """
    from modules.traveler.models import TravelerRun
    from extensions import db
    runs = TravelerRun.query.filter_by(status='running').all()
    for run in runs:
        run.status = 'interrupted'
        run.finished_at = datetime.utcnow()
        if not run.result:
            run.result = json.dumps({
                'ok': False, 'code': 'INTERRUPTED',
                'detail': '进程重启，运行被中断', 'artifacts': [], 'exit_code': None},
                ensure_ascii=False)
        _release(_lock_path(run.card_id, run.step))
    db.session.commit()
    return len(runs)


def _is_stuck(run):
    """判断单个 running run 是否卡死（A16 与 ops_status 共用的 stuck 口径）。"""
    lock_path = _lock_path(run.card_id, run.step)
    if not os.path.isfile(lock_path):
        return True
    pid, _ts = _read_lock(lock_path)
    return not (pid is not None and _pid_alive(pid))


def stuck_runs():
    """卡死工单列表（A16 待处理队列「卡死工单」项）。

    口径与 ops_status 的 stuck 完全一致：status=running 且（租约丢失/进程不存活）。
    """
    from modules.traveler.models import TravelerRun
    runs = TravelerRun.query.filter_by(status='running').all()
    return [run for run in runs if _is_stuck(run)]


def ops_status():
    """作业状态（R2.6）：running / stuck 计数。

    stuck = status=running 但租约丢失/进程不存活（未被收口）。
    """
    from modules.traveler.models import TravelerRun
    runs = TravelerRun.query.filter_by(status='running').all()
    running = 0
    stuck = 0
    for run in runs:
        if _is_stuck(run):
            stuck += 1
        else:
            running += 1
    return {'running': running, 'stuck': stuck}


# ─── 会话调度（v1.4.0 P2） ──────────────────────────────

def _step_role_id(step_def):
    """取工序角色 id：v3 用 role，旧路线回退 actor 映射。"""
    if not step_def:
        return ''
    return ((step_def.get('role') or '').strip()
            or store.ACTOR_TO_ROLE_KEY.get(step_def.get('actor', ''), ''))


def _append_signature(ticket, step, role_id, kind, verdict, evidence, summary, chat_id):
    """向工单追加一条工序签（只追加，不擦除，A7）。"""
    sig = {
        'step': step,
        'role': role_id,
        'kind': kind,  # sign / fail / rework / need_human / skip / cancel
        'at': datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
        'by': role_id,
        'dur': None,
        'chat': chat_id,
        'verdict': verdict,
        'evidence': evidence or [],
        'note': summary or '',
    }
    ticket.setdefault('signatures', []).append(sig)


def _append_transition(ticket, from_step, to_step, verdict, evidence, by, chat_id):
    """追加跳转记录（R2.4）。"""
    t = {
        'from_step': from_step,
        'to_step': to_step,
        'verdict': verdict,
        'evidence': evidence or [],
        'by': by,
        'chat': chat_id,
        'at': datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
    }
    ticket.setdefault('transitions', []).append(t)


def _append_manual_signature(ticket, step, kind, verdict, reason, chat_id):
    """追加一条人工签名（v1.4.2 R1.2）：by=manual、role=human，只追加不擦除。"""
    sig = {
        'step': step,
        'role': 'human',
        'kind': kind,  # sign / fail / rework
        'at': datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
        'by': 'manual',
        'dur': None,
        'chat': chat_id or '',
        'verdict': verdict,  # pass / fail / rework
        'evidence': [],
        'note': reason or '',
        'reason': reason or '',
    }
    ticket.setdefault('signatures', []).append(sig)


def _append_root_dispatch(ticket, step, verdict, action, target):
    """主对话补「收回」记录（v1.4.2 R4.4）。

    每道工序结束（成功解析 verdict）后往 root_chat 追加一条 role=dispatch 调度流水，
    让「主对话（调度）」全文能看到调度轨迹。root_chat 为空（老工单/未走 start）则跳过。
    """
    root_chat = ticket.get('root_chat')
    if not root_chat:
        return
    if action == 'step':
        dest = target
    elif action == 'done':
        dest = '收口'
    else:
        dest = '暂停'
    session_driver.append_events(
        root_chat,
        [{'type': 'text',
          'payload': {'role': 'dispatch',
                      'text': '%s %s → %s' % (step, verdict, dest)},
          'ts': session_driver.now_iso(), 'raw': ''}])


def _apply_transition(ticket, action, target):
    """按跳转结论改写工单状态与当前工序（PRD §6.1）。"""
    if action == 'done':
        ticket['status'] = 'verified'
        ticket['current_step'] = ''
        ticket['finished_at'] = datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
    elif action == 'pause':
        ticket['status'] = 'paused'
        ticket['current_step'] = target or ticket.get('current_step', '')
    elif action == 'step':
        ticket['status'] = 'running'
        ticket['current_step'] = target
    else:
        ticket['status'] = 'paused'


def _execute_sub_session(app, ticket_id, step, chat_id, lock_path, extra_note=None):
    """后台线程：运行一个已建 chat 的子会话，判 verdict、写签与跳转。

    extra_note：人工「补充要求继续」注入的备注，拼进 prompt（v1.4.2 D2）。
    """
    with app.app_context():
        try:
            ticket = store.load_ticket(ticket_id)
            if ticket is None:
                session_driver.mark_chat(chat_id, 'interrupted', code='TICKET_NOT_FOUND')
                return None
            route = store.load_route(ticket['route'])
            step_def = store.find_step(route, step)
            if step_def is None:
                session_driver.mark_chat(chat_id, 'interrupted', code='STEP_NOT_FOUND')
                return None
            role_id = _step_role_id(step_def)
            role = store.load_role(role_id) or {}
            demand = store.load_demand(ticket.get('demand'))
            prompt = session_driver.build_prompt(ticket, route, step_def, role, demand)
            if extra_note:
                prompt += '\n\n【补充要求】\n' + extra_note
            cwd = ticket.get('workspace') or None

            res = session_driver.run_sub_session(chat_id, prompt, cwd)
            if not res.get('ok'):
                ticket = store.load_ticket(ticket_id)
                if ticket is not None:
                    ticket['status'] = 'paused'
                    store.save_ticket(ticket)
                return {'action': 'pause', 'target': step}

            verdict = transition.resolve_verdict(res.get('events'), step_def.get('gate'), cwd)
            session_driver.mark_chat(
                chat_id, 'done', verdict=verdict['verdict'],
                verdict_raw=verdict.get('verdict_raw'), code=verdict.get('code'),
                finished_at=session_driver.now_iso())

            ticket = store.load_ticket(ticket_id)
            kind = 'sign' if verdict['verdict'] == 'pass' else verdict['verdict']
            _append_signature(ticket, step, role_id, kind, verdict['verdict'],
                              verdict.get('evidence'), verdict.get('summary'), chat_id)
            action, target = transition.resolve_jump(step, verdict['verdict'], route)
            _append_transition(ticket, step, target if action == 'step' else None,
                               verdict['verdict'], verdict.get('evidence'), role_id, chat_id)
            _apply_transition(ticket, action, target)
            _append_root_dispatch(ticket, step, verdict['verdict'], action, target)
            store.save_ticket(ticket)
            return {'action': action, 'target': target}
        except Exception:
            try:
                session_driver.mark_chat(chat_id, 'interrupted', code='EXEC_ERROR')
            except Exception:
                pass
            return None
        finally:
            _release(lock_path)


def _pause_ticket(ticket_id):
    """把 running 工单置 paused（只在仍是 running 时写回，避免覆盖已收口/取消）。"""
    ticket = store.load_ticket(ticket_id)
    if ticket is not None and ticket.get('status') == 'running':
        ticket['status'] = 'paused'
        store.save_ticket(ticket)


def _dispatch_loop(app, ticket_id, first_note=None):
    """主对话调度循环：串行派发 current_step，直到 pause / done（D10）。

    first_note：人工「补充要求继续」的备注，仅注入重跑的第一道工序（v1.4.2 D2）。
    """
    with app.app_context():
        guard = 0
        while guard < MAX_STEPS_PER_TICKET:
            guard += 1
            ticket = store.load_ticket(ticket_id)
            if ticket is None or ticket.get('status') != 'running':
                return
            step = ticket.get('current_step')
            if not step:
                _pause_ticket(ticket_id)
                return
            route = store.load_route(ticket['route'])
            step_def = store.find_step(route, step) if route else None
            if step_def is None:
                _pause_ticket(ticket_id)
                return
            lock_path = _claim(ticket_id, step)
            if lock_path is None:
                _pause_ticket(ticket_id)
                return
            chat = session_driver.create_chat(
                ticket_id, parent_id=ticket.get('root_chat') or None,
                step=step, role_id=_step_role_id(step_def))
            result = _execute_sub_session(app, ticket_id, step, chat['id'], lock_path, first_note)
            first_note = None  # 仅首道注入，后续工序不再携带
            if result is None:
                # 子会话异常（EXEC_ERROR）：工单停止，避免卡 running
                _pause_ticket(ticket_id)
                return
            if result['action'] != 'step':
                # pause / done 已由 _apply_transition 改写状态
                return
        # 达到单工单最大派发次数（防跑飞，PRD §14）：暂停工单，避免卡在 running 永久轮询
        _pause_ticket(ticket_id)


def start_ticket(ticket_id):
    """开始执行（建主对话 + 异步派发首道，D11/D14）。"""
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return {'ok': False, 'code': 'TICKET_NOT_FOUND', 'detail': '工单 %s 不存在' % ticket_id}
    if ticket.get('status') != 'confirmed':
        return {'ok': False, 'code': 'TICKET_DONE',
                'detail': '工单状态不允许开始（%s）' % ticket.get('status')}
    ws = ticket.get('workspace')
    if ws and not os.path.isdir(ws):
        return {'ok': False, 'code': 'WORKSPACE_NOT_EXIST', 'detail': '目标仓库不存在：%s' % ws}

    from common import dsh_bridge
    if dsh_bridge.get_status()['status'] in ('not_installed', 'version_low'):
        return {'ok': False, 'code': 'DSH_NOT_AVAILABLE', 'detail': '请先启动 DeepSeek Harness'}

    root_chat = session_driver.create_chat(ticket_id, parent_id=None, step='', role_id='')
    session_driver.append_events(
        root_chat['id'],
        [{'type': 'text', 'payload': {'role': 'dispatch', 'text': '工单开始执行'},
          'ts': session_driver.now_iso(), 'raw': ''}])
    ticket['root_chat'] = root_chat['id']
    ticket['status'] = 'running'
    store.save_ticket(ticket)

    from flask import current_app
    app = current_app._get_current_object()
    threading.Thread(target=_dispatch_loop, args=(app, ticket_id), daemon=True).start()
    return {'ok': True, 'ticket': store.load_ticket(ticket_id)}


def resume_ticket(ticket_id, note=None):
    """从 paused 继续（起新 chat，不续旧会话，Q2）。

    note：人工「补充要求继续」的备注，注入重跑首道工序的 prompt（v1.4.2 D2）；
    None 表示普通「继续」（中断后重跑，不注入）。
    """
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return {'ok': False, 'code': 'TICKET_NOT_FOUND', 'detail': '工单 %s 不存在' % ticket_id}
    if ticket.get('status') != 'paused':
        return {'ok': False, 'code': 'TICKET_NOT_PAUSED',
                'detail': '工单当前非暂停态（%s）' % ticket.get('status')}
    ticket['status'] = 'running'
    store.save_ticket(ticket)

    from flask import current_app
    app = current_app._get_current_object()
    threading.Thread(target=_dispatch_loop, args=(app, ticket_id, note), daemon=True).start()
    return {'ok': True, 'ticket': store.load_ticket(ticket_id)}


def _release_demand_if_idle(demand_id):
    """工单取消后，若该需求已无活跃工单，则回退为待排（pool），可重新排程。"""
    if not demand_id:
        return
    if store.has_active_ticket(demand_id):
        return
    demand = store.load_demand(demand_id)
    if demand is not None and demand.get('status') == 'scheduled':
        demand['status'] = 'pool'
        store.save_demand(demand)


def cancel_ticket(ticket_id):
    """取消工单：状态 cancelled，chat 置 interrupted，保留可查（Q5）。"""
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return {'ok': False, 'code': 'TICKET_NOT_FOUND', 'detail': '工单 %s 不存在' % ticket_id}
    if ticket.get('status') in ('verified', 'cancelled'):
        return {'ok': False, 'code': 'TICKET_DONE', 'detail': '工单已结束'}
    ticket['status'] = 'cancelled'
    ticket['finished_at'] = datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
    store.save_ticket(ticket)
    for c in session_driver.list_ticket_chats(ticket_id):
        if c.get('status') in ('pending', 'running'):
            session_driver.mark_chat(c['id'], 'interrupted')
    _release_demand_if_idle(ticket.get('demand'))
    return {'ok': True, 'ticket': store.load_ticket(ticket_id)}


def run_ticket_step(ticket_id, step, trigger='manual'):
    """手动跑某道工序（含重做），返回 {ok, chat_id} 或 {ok: False, code, detail}。"""
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return {'ok': False, 'code': 'TICKET_NOT_FOUND', 'detail': '工单 %s 不存在' % ticket_id}
    route = store.load_route(ticket['route'])
    step_def = store.find_step(route, step) if route else None
    if step_def is None:
        return {'ok': False, 'code': 'STEP_NOT_FOUND',
                'detail': '工序 %s 不在路线 %s 中' % (step, ticket.get('route'))}

    existing = session_driver.find_running_chat(ticket_id, step)
    if existing:
        return {'ok': True, 'chat_id': existing['id']}

    lock_path = _claim(ticket_id, step)
    if lock_path is None:
        return {'ok': False, 'code': 'CLAIM_CONFLICT',
                'detail': '工序 %s 正在执行中' % step}

    chat = session_driver.create_chat(
        ticket_id, parent_id=ticket.get('root_chat') or None,
        step=step, role_id=_step_role_id(step_def))
    from flask import current_app
    app = current_app._get_current_object()
    threading.Thread(
        target=_execute_sub_session,
        args=(app, ticket_id, step, chat['id'], lock_path), daemon=True).start()
    return {'ok': True, 'chat_id': chat['id']}


def skip_ticket_step(ticket_id, step, reason):
    """免除某道工序（D15/Q6）：必须带 reason，已签署不可免除。"""
    reason = (reason or '').strip()
    if not reason:
        return {'ok': False, 'code': 'SKIP_REASON_REQUIRED', 'detail': '免除工序必须填写理由'}
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return {'ok': False, 'code': 'TICKET_NOT_FOUND', 'detail': '工单 %s 不存在' % ticket_id}
    route = store.load_route(ticket['route'])
    step_def = store.find_step(route, step) if route else None
    if step_def is None:
        return {'ok': False, 'code': 'STEP_NOT_FOUND',
                'detail': '工序 %s 不在路线中' % step}
    if any(s.get('step') == step and s.get('kind') == 'sign'
           for s in ticket.get('signatures', [])):
        return {'ok': False, 'code': 'STEP_ALREADY_SIGNED', 'detail': '该工序已签署，不能免除'}

    role_id = _step_role_id(step_def)
    _append_signature(ticket, step, role_id, 'skip', 'skip', [], reason, '')
    action, target = transition.resolve_jump(step, 'pass', route)
    _append_transition(ticket, step, target if action == 'step' else None,
                       'skip', [], role_id, '')
    _apply_transition(ticket, action, target)
    store.save_ticket(ticket)
    return {'ok': True, 'ticket': store.load_ticket(ticket_id)}


def decide_ticket_step(ticket_id, step, action, reason='', target='', note=''):
    """人工判定闭环（v1.4.2 D1/D2）：把人的结论写成 by=manual 签名并驱动跳转。

    action ∈ {pass, fail, rework, resume}；复用 transition.resolve_jump + save_ticket，
    不新增写工单文件的逻辑（C2）。人工 pass 不经门禁复核（C4）。
    """
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return {'ok': False, 'code': 'TICKET_NOT_FOUND', 'detail': '工单 %s 不存在' % ticket_id}

    awaiting = store.awaiting_human(ticket)
    if awaiting is None or awaiting['step'] != step:
        return {'ok': False, 'code': 'NOT_AWAITING_HUMAN',
                'detail': '工单当前不处于待人工判定状态'}
    route = store.load_route(ticket['route'])
    step_def = store.find_step(route, step) if route else None
    if step_def is None:
        return {'ok': False, 'code': 'STEP_NOT_FOUND', 'detail': '工序 %s 不在路线中' % step}

    # 该步已签署则不可再判（防御，与 skip 的 STEP_ALREADY_SIGNED 一致）
    if any(s.get('step') == step and s.get('kind') == 'sign'
           for s in ticket.get('signatures', [])):
        return {'ok': False, 'code': 'STEP_ALREADY_SIGNED', 'detail': '该工序已签署'}

    if action == 'pass':
        _append_manual_signature(ticket, step, 'sign', 'pass', '', awaiting['chat_id'])
        act, tgt = transition.resolve_jump(step, 'pass', route)
        _append_transition(ticket, step, tgt if act == 'step' else None,
                           'pass', [], 'manual', awaiting['chat_id'])
        _apply_transition(ticket, act, tgt)
        store.save_ticket(ticket)
        return {'ok': True, 'ticket': store.load_ticket(ticket_id)}

    if action in ('fail', 'rework'):
        reason = (reason or '').strip()
        if not reason:
            return {'ok': False, 'code': 'REASON_REQUIRED', 'detail': '退回/重做必须填写理由'}
        target = (target or '').strip()
        if target:
            if store.find_step(route, target) is None:
                return {'ok': False, 'code': 'BAD_TARGET', 'detail': '目标工序 %s 不在本路线' % target}
            act, tgt = 'step', target
        else:
            act, tgt = transition.resolve_jump(step, action, route)
        kind = 'fail' if action == 'fail' else 'rework'
        _append_manual_signature(ticket, step, kind, action, reason, awaiting['chat_id'])
        _append_transition(ticket, step, tgt if act == 'step' else None,
                           action, [], 'manual', awaiting['chat_id'])
        _apply_transition(ticket, act, tgt)
        store.save_ticket(ticket)
        return {'ok': True, 'ticket': store.load_ticket(ticket_id)}

    if action == 'resume':
        note = (note or '').strip()
        if not note:
            return {'ok': False, 'code': 'NOTE_REQUIRED', 'detail': '补充要求必须填写备注'}
        return resume_ticket(ticket_id, note=note)

    return {'ok': False, 'code': 'BAD_ACTION', 'detail': '未知判定动作: %s' % action}


def ticket_events(chat_id, before_seq=None, after_seq=None, limit=50):
    """分页/增量读取会话事件（R2.5）；chat 不存在返回 None。"""
    if session_driver.get_chat(chat_id) is None:
        return None
    return session_driver.list_events(chat_id, before_seq=before_seq, after_seq=after_seq, limit=limit)


def reap_chats():
    """僵死收口（A16）：把所有 running 的 chat 置 interrupted + 工单 paused + 释放租约。"""
    from modules.traveler.models import TravelerChat
    from extensions import db
    chats = TravelerChat.query.filter_by(status='running').all()
    tickets_touched = set()
    for chat in chats:
        chat.status = 'interrupted'
        chat.finished_at = session_driver.now_iso()
        if not chat.code:
            chat.code = 'INTERRUPTED'
        tickets_touched.add(chat.ticket_id)
        _release(_lock_path(chat.ticket_id, chat.step))
    db.session.commit()
    for tid in tickets_touched:
        ticket = store.load_ticket(tid)
        if ticket is not None and ticket.get('status') == 'running':
            ticket['status'] = 'paused'
            store.save_ticket(ticket)
    return len(chats)
