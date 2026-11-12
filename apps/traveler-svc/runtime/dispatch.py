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
import uuid
from datetime import datetime, timedelta

from settings import Config
from domain import store
from domain import jobs
from runtime import session_driver
from domain import transition
from domain import verdicts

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
    from domain.models import TravelerRun
    from extensions import db
    run = TravelerRun(card_id=card_id, step=step, trigger=trigger, status='running')
    db.session.add(run)
    db.session.commit()
    return run.id


def _update_run(run_id, status, result=None):
    from domain.models import TravelerRun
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
    from domain.models import TravelerRun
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

            from runtime import dsh
            hr = dsh.run_headless(prompt, cwd=card.get('workspace') or None)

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
    from runtime import dsh
    hr = dsh.run_headless(prompt, cwd=cwd)
    return {
        'ok': hr.get('success', False),
        'code': '' if hr.get('success') else 'STEP_FAILED',
        'detail': (hr.get('output') if hr.get('success') else hr.get('error')) or '',
        'artifacts': [],
        'exit_code': hr.get('exit_code'),
    }


# ─── 手工会话（P2 D12，线程统一） ──────────────────────────

def _manual_executable(cwd):
    """手工会话可执行性检查（Q12 裁决）：is_installed + version_ok + cwd 存在。"""
    from runtime import dsh
    if not dsh.is_installed():
        return False, 'DSH_NOT_FOUND', 'DSH 未安装'
    if not dsh.version_ok(dsh.get_version()):
        return False, 'DSH_VERSION', 'DSH 版本过低'
    if cwd and not os.path.isdir(cwd):
        return False, 'CWD_NOT_FOUND', '项目目录不存在：%s' % cwd
    return True, '', ''


def _manual_thread(app, chat_id, prompt, cwd, session_id):
    """后台线程：手工会话运行。终态保证（A28）：成功收 done，异常兜底 interrupted。"""
    with app.app_context():
        try:
            res = session_driver.run_sub_session(chat_id, prompt, cwd,
                                                 session_id=session_id)
            if res.get('ok'):
                # 手工会话无 gate/verdict（D12）：成功即收口 done
                session_driver.mark_chat(chat_id, 'done',
                                         finished_at=session_driver.now_iso())
        except Exception:
            # run_sub_session 内部已 mark interrupted/lost；异常逃逸则兜底收口，
            # 绝不停 running（A28）
            session_driver.mark_chat(chat_id, 'interrupted', code='EXEC_ERROR',
                                     finished_at=session_driver.now_iso())


def _spawn_manual(chat_id, prompt, cwd, session_id):
    from flask import current_app
    app = current_app._get_current_object()
    threading.Thread(
        target=_manual_thread, args=(app, chat_id, prompt, cwd, session_id),
        daemon=True,
    ).start()


def run_manual(prompt, project):
    """手工会话首跑（P2 D12）：建行(ticket_id NULL, project) + 起线程；dsh 不可用当场报错。

    不进 traveler_job（空 ticket_id 会撞幂等键）；cwd 从 projects.yaml 反查（A18）。
    """
    from domain import projects as projects_domain
    cwd = None
    if project:
        p = projects_domain.load_project(project)
        if p is None:
            return {'ok': False, 'code': 'PROJECT_NOT_FOUND',
                    'detail': '项目不存在：%s' % project}
        cwd = p.get('path')
    ok, code, detail = _manual_executable(cwd)
    if not ok:
        return {'ok': False, 'code': code, 'detail': detail}

    chat = session_driver.create_chat(ticket_id=None, project=project, status='running')
    _spawn_manual(chat['id'], prompt, cwd, session_id=None)
    return {'ok': True, 'chat_id': chat['id'], 'code': '', 'detail': ''}


def resume_manual(chat_id, text):
    """手工会话续话（P2 D12/A21）：复用 dsh_session_id，不新增行；dsh 不可用当场报错。"""
    from domain import projects as projects_domain
    chat = session_driver.get_chat(chat_id)
    if chat is None:
        return {'ok': False, 'code': 'CHAT_NOT_FOUND', 'detail': '会话不存在'}
    cwd = None
    if chat.get('project'):
        p = projects_domain.load_project(chat['project'])
        cwd = p.get('path') if p else None
    ok, code, detail = _manual_executable(cwd)
    if not ok:
        return {'ok': False, 'code': code, 'detail': detail}
    _spawn_manual(chat_id, text, cwd, session_id=chat.get('dsh_session_id'))
    return {'ok': True, 'chat_id': chat_id, 'code': '', 'detail': ''}


# ─── 僵死收口 / 状态 ──────────────────────────────────

def reap_interrupted():
    """僵死收口（R3.5/A17）：把所有 running 置 interrupted + 释放租约。

    P3（R3.2/A8）：同时把涉及工单的 assignment 收成 ended(interrupted)、
    report 置 blocked（stage 落 idle/person_*，不再依赖 status）。
    在启动序列（bootstrap）调用，须 app context 内。
    """
    from domain.models import TravelerRun
    from extensions import db
    runs = TravelerRun.query.filter_by(status='running').all()
    tickets_touched = set()
    for run in runs:
        run.status = 'interrupted'
        run.finished_at = datetime.utcnow()
        if not run.result:
            run.result = json.dumps({
                'ok': False, 'code': 'INTERRUPTED',
                'detail': '进程重启，运行被中断', 'artifacts': [], 'exit_code': None},
                ensure_ascii=False)
        _release(_lock_path(run.card_id, run.step))
        tickets_touched.add(run.card_id)
    db.session.commit()
    for tid in tickets_touched:
        t = store.load_ticket(tid)
        if t is not None and t.get('status') not in ('verified', 'cancelled'):
            _end_assignment(t, 'interrupted')
            _set_report(t, 'blocked')
            store.save_ticket(t)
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
    from domain.models import TravelerRun
    runs = TravelerRun.query.filter_by(status='running').all()
    return [run for run in runs if _is_stuck(run)]


def ops_status():
    """作业状态（R2.6）：running / stuck 计数。

    stuck = status=running 但租约丢失/进程不存活（未被收口）。
    """
    from domain.models import TravelerRun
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


# D11（§12.0）：写工单原语移至 domain/verdicts.py（单一写入函数，run 收尾与
# MCP traveler_verdict 共用）；保留旧名供既有调用方与测试引用。
_append_signature = verdicts.append_signature
_append_transition = verdicts.append_transition
_append_manual_signature = verdicts.append_manual_signature
_apply_transition = verdicts.apply_transition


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


def _execute_sub_session(app, ticket_id, step, chat_id, lock_path, extra_note=None):
    """后台线程：运行一个已建 chat 的子会话，判 verdict、写签与跳转。

    extra_note：人工「补充要求继续」注入的备注，拼进 prompt（v1.4.2 D2）。
    P3（D18/D22/R3.7③）：不再写 status=paused；收口不变量违例不落签；
    agent 已用 traveler_verdict 落签时走 recorded_via_tool 不双写。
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
                if ticket is not None and ticket.get('status') not in ('verified', 'cancelled'):
                    # 子会话失败（EXEC_ERROR/会话丢失）：阻塞待触发，assignment 收口
                    _set_report(ticket, 'blocked')
                    _end_assignment(ticket, 'interrupted', chat_id=chat_id)
                    store.save_ticket(ticket)
                return {'action': 'pause', 'target': step}

            verdict = transition.resolve_verdict(res.get('events'), step_def.get('gate'), cwd)

            ticket = store.load_ticket(ticket_id)
            if ticket is None:
                session_driver.mark_chat(chat_id, 'interrupted', code='TICKET_NOT_FOUND')
                return None
            # R2.4/R3.7③：agent 已用 traveler_verdict 工具落盘（该 chat 在本工序已有
            # sign/fail/rework 签）→ 解析兜底不再写，避免二次跳转覆盖工具结论
            tool_signed = any(
                s.get('chat') == chat_id and s.get('step') == step
                and s.get('kind') in ('sign', 'fail', 'rework')
                for s in (ticket or {}).get('signatures', []))
            if tool_signed:
                tool_sig = [s for s in ticket.get('signatures', [])
                            if s.get('chat') == chat_id and s.get('step') == step][-1]
                session_driver.mark_chat(chat_id, 'done',
                                         verdict=tool_sig.get('verdict'),
                                         finished_at=session_driver.now_iso())
                return _action_from_tool_write(ticket, chat_id, step)

            session_driver.mark_chat(
                chat_id, 'done', verdict=verdict['verdict'],
                verdict_raw=verdict.get('verdict_raw'), code=verdict.get('code'),
                finished_at=session_driver.now_iso())

            # D11：签名+跳转+迁移走单一写入函数，与 MCP traveler_verdict 共用
            try:
                applied = verdicts.apply_verdict(
                    ticket, step, verdict['verdict'], verdict.get('evidence'),
                    verdict.get('summary'), chat_id, route, role_id)
            except verdicts.InvariantViolated as iv:
                # D22：不写 verified；attention/last_report 已写入内存工单
                _end_assignment(ticket, 'paused', chat_id=chat_id)
                store.save_ticket(ticket)
                session_driver.mark_chat(chat_id, 'done', verdict='fail',
                                         code='INVARIANT_VIOLATED:%s' % iv.code,
                                         finished_at=session_driver.now_iso())
                return {'action': 'blocked', 'code': iv.code, 'detail': iv.detail}
            _append_root_dispatch(ticket, step, verdict['verdict'],
                                  applied['action'], applied['target'])
            store.save_ticket(ticket)
            return {'action': applied['action'], 'target': applied['target']}
        except Exception:
            try:
                session_driver.mark_chat(chat_id, 'interrupted', code='EXEC_ERROR')
            except Exception:
                pass
            return None
        finally:
            _release(lock_path)


def _action_from_tool_write(ticket, chat_id, step):
    """recorded_via_tool 后按工具已写的 transition 推导续跑动作（不二次写签）。

    - 工单已 verified → done（report ready 已由 apply_verdict 写入）
    - transition.to_step 有值 → step（派发循环继续下一道）
    - 其余（pause/违例）→ 派发侧收口为 paused + report failed
    """
    if ticket.get('status') == 'verified':
        _end_assignment(ticket, 'done', chat_id=chat_id)
        store.save_ticket(ticket)
        return {'action': 'done'}
    last_t = None
    for t in ticket.get('transitions', []):
        if t.get('chat') == chat_id and t.get('from_step') == step:
            last_t = t
    if last_t is not None and last_t.get('to_step'):
        return {'action': 'step', 'target': last_t['to_step']}
    if last_t is None:
        # 工具只写了签名、没有对应 transition（理论不可达）：保守停链
        return {'action': 'pause', 'target': step}
    _set_report(ticket, 'failed')
    _end_assignment(ticket, 'paused', chat_id=chat_id)
    store.save_ticket(ticket)
    return {'action': 'pause', 'target': step}


def _now_ts():
    return datetime.now().strftime('%Y-%m-%dT%H:%M:%S')


def _set_assignment(ticket, chat_id='', state='running'):
    """R3.2：写/续 assignment（同刻最多一个）。running 保留原 id 与 started_at。"""
    a = dict(ticket.get('assignment') or {})
    if state == 'running' and a.get('state') == 'running':
        a['chat_id'] = chat_id
        ticket['assignment'] = a
        return a
    ticket['assignment'] = {
        'id': a.get('id') or 'as_%s' % uuid.uuid4().hex[:8],
        'chat_id': chat_id,
        'state': state,
        'started_at': _now_ts() if state == 'running' else '',
        'ended_at': '',
        'end_reason': '',
    }
    return ticket['assignment']


def _end_assignment(ticket, reason, chat_id=None):
    """R3.2：结束 assignment（幂等：已 ended 不改）。返回是否发生写。"""
    a = ticket.get('assignment') or {}
    if not a or a.get('state') == 'ended':
        return False
    a = dict(a)
    a['state'] = 'ended'
    a['ended_at'] = _now_ts()
    a['end_reason'] = reason
    if chat_id:
        a['chat_id'] = chat_id
    ticket['assignment'] = a
    return True


def _set_report(ticket, report):
    """R3.1：写最新 report（ready/blocked/failed/waiting），stage 据此判 person_*。"""
    ticket['last_report'] = {'report': report, 'at': _now_ts()}


def _stop_chain(ticket_id, reason, report):
    """派发链停止的统一收口：结束 assignment + 写 report + 落盘。"""
    ticket = store.load_ticket(ticket_id)
    if ticket is None or ticket.get('status') in ('verified', 'cancelled'):
        return
    _end_assignment(ticket, reason)
    _set_report(ticket, report)
    store.save_ticket(ticket)


def _dispatch_loop(app, ticket_id, first_note=None):
    """主对话调度循环：串行派发 current_step，直到停链（D10 + R3.2/D18）。

    first_note：人工「补充要求继续」的备注，仅注入重跑的第一道工序（v1.4.2 D2）。
    停止条件：终态/待人工（attention）/空工序/锁冲突/异常/blocked/pause/done/
    达到防跑飞上限；停止时统一结束 assignment 并写 last_report。
    """
    with app.app_context():
        guard = 0
        while guard < MAX_STEPS_PER_TICKET:
            guard += 1
            ticket = store.load_ticket(ticket_id)
            if ticket is None or ticket.get('status') != 'confirmed':
                return
            if store.awaiting_human(ticket) is not None:
                _stop_chain(ticket_id, 'paused', 'failed')
                return
            step = ticket.get('current_step')
            if not step:
                _stop_chain(ticket_id, 'paused', 'blocked')
                return
            route = store.load_route(ticket['route'])
            step_def = store.find_step(route, step) if route else None
            if step_def is None:
                _stop_chain(ticket_id, 'paused', 'blocked')
                return
            lock_path = _claim(ticket_id, step)
            if lock_path is None:
                _stop_chain(ticket_id, 'paused', 'blocked')
                return
            chat = session_driver.create_chat(
                ticket_id, parent_id=ticket.get('root_chat') or None,
                step=step, role_id=_step_role_id(step_def))
            ticket = store.load_ticket(ticket_id)
            if ticket is None or ticket.get('status') != 'confirmed':
                _release(lock_path)
                return
            _set_assignment(ticket, chat['id'], 'running')
            ticket['last_report'] = None
            store.save_ticket(ticket)
            result = _execute_sub_session(app, ticket_id, step, chat['id'], lock_path, first_note)
            first_note = None  # 仅首道注入，后续工序不再携带
            if result is None:
                # 子会话异常（EXEC_ERROR）：_execute_sub_session 已标记 chat，
                # 这里只负责 assignment 收口
                _stop_chain(ticket_id, 'interrupted', 'blocked')
                return
            if result['action'] == 'blocked':
                # D22 收口拦截：attention/report/assignment 已写入
                return
            if result['action'] == 'done':
                _stop_chain(ticket_id, 'done', 'ready')
                return
            if result['action'] != 'step':
                # pause：跳转表判定停链（等人工触发），report=failed → person_blocked
                ticket = store.load_ticket(ticket_id)
                if ticket is not None and not ticket.get('last_report'):
                    _set_report(ticket, 'failed')
                    _end_assignment(ticket, 'paused')
                    store.save_ticket(ticket)
                else:
                    _stop_chain(ticket_id, 'paused', 'failed')
                return
        # 达到单工单最大派发次数（防跑飞，PRD §14）：停链待人工
        _stop_chain(ticket_id, 'paused', 'blocked')


def start_ticket(ticket_id):
    """开始执行（建主对话 + 起 assignment + 异步派发首道，D11/D14/R3.2）。

    P3（D18）：不写 status='running'，由 stage 从 assignment 推导「执行中」。
    """
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return {'ok': False, 'code': 'TICKET_NOT_FOUND', 'detail': '工单 %s 不存在' % ticket_id}
    if ticket.get('status') != 'confirmed':
        return {'ok': False, 'code': 'TICKET_DONE',
                'detail': '工单状态不允许开始（%s）' % ticket.get('status')}
    if (ticket.get('assignment') or {}).get('state') == 'running':
        return {'ok': False, 'code': 'TICKET_BUSY', 'detail': '工单已有执行中的派发'}
    if store.awaiting_human(ticket) is not None:
        return {'ok': False, 'code': 'NOT_AWAITING_RUN',
                'detail': '存在待人工判断的提问，请先完成人工判定'}
    ws = ticket.get('workspace')
    if ws and not os.path.isdir(ws):
        return {'ok': False, 'code': 'WORKSPACE_NOT_EXIST', 'detail': '目标仓库不存在：%s' % ws}

    from runtime import dsh
    if dsh.get_status()['status'] in ('not_installed', 'version_low'):
        return {'ok': False, 'code': 'DSH_NOT_AVAILABLE', 'detail': '请先启动 DeepSeek Harness'}

    root_chat = session_driver.create_chat(ticket_id, parent_id=None, step='', role_id='')
    session_driver.append_events(
        root_chat['id'],
        [{'type': 'text', 'payload': {'role': 'dispatch', 'text': '工单开始执行'},
          'ts': session_driver.now_iso(), 'raw': ''}])
    ticket['root_chat'] = root_chat['id']
    ticket['last_report'] = None
    _end_assignment(ticket, 'reassigned')
    _set_assignment(ticket, root_chat['id'], 'running')
    store.save_ticket(ticket)

    # R3.4（D21）：先落库再执行——dispatch job 由 JobRunner 单线程消费
    jobs.enqueue('dispatch', ticket_id, '', {'mode': 'start'})
    return {'ok': True, 'ticket': store.load_ticket(ticket_id)}


def resume_ticket(ticket_id, note=None):
    """从停链处继续（起新 chat，不续旧会话，Q2；R3.2：重开 assignment）。

    note：人工「补充要求继续」的备注，注入重跑首道工序的 prompt（v1.4.2 D2）；
    None 表示普通「继续」（中断后重跑，不注入）。
    """
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return {'ok': False, 'code': 'TICKET_NOT_FOUND', 'detail': '工单 %s 不存在' % ticket_id}
    if ticket.get('status') != 'confirmed':
        return {'ok': False, 'code': 'TICKET_NOT_PAUSED',
                'detail': '工单当前非活跃态（%s）' % ticket.get('status')}
    if store.awaiting_human(ticket) is not None:
        return {'ok': False, 'code': 'NOT_AWAITING_RUN',
                'detail': '存在待人工判断的提问，请先在判定横幅完成 decide'}
    if (ticket.get('assignment') or {}).get('state') == 'running':
        return {'ok': False, 'code': 'TICKET_BUSY', 'detail': '工单已有执行中的派发'}
    from runtime import dsh
    if dsh.get_status()['status'] in ('not_installed', 'version_low'):
        return {'ok': False, 'code': 'DSH_NOT_AVAILABLE', 'detail': '请先启动 DeepSeek Harness'}
    ticket['last_report'] = None
    _end_assignment(ticket, 'reassigned')
    _set_assignment(ticket, '', 'running')
    store.save_ticket(ticket)

    # R3.4（D21）：先落库再执行（resume 模式带 note，仅注入重跑首道工序）
    jobs.enqueue('dispatch', ticket_id, '', {'mode': 'resume', 'note': note or ''})
    return {'ok': True, 'ticket': store.load_ticket(ticket_id)}


def append_user_message(ticket_id, text, client_msg_id=''):
    """续话扇出（P4 · R4.1/D25/D26）：消息落 running chat 的 user 事件。

    - 目标 chat 必须存在且 status=running，否则 NO_RUNNING_CHAT（零写入）；
    - 消息只追加事件，chat.status 与 dsh_session_id 都不动（D25：不新建 chat）；
    - 入队 reply(mode=message) 作业：幂等键 (reply, ticket, step)——
      已有 pending 作业时仅追加事件，由那条作业一次 flush 全部未消费消息（D26）；
    - payload.flushed_seq = 本条消息之前的事件水位（消费者取水位之后的 user 事件）。
    """
    ticket = store.load_ticket(ticket_id)
    if ticket is None:
        return {'ok': False, 'code': 'TICKET_NOT_FOUND',
                'detail': '工单 %s 不存在' % ticket_id}
    chats = session_driver.list_ticket_chats(ticket_id)
    chat = None
    for c in chats:
        if c.get('status') == 'running':
            chat = c
            break
    if chat is None:
        return {'ok': False, 'code': 'NO_RUNNING_CHAT',
                'detail': '工单 %s 没有执行中的会话' % ticket_id}
    payload = {'role': 'user', 'text': text}
    if client_msg_id:
        payload['client_msg_id'] = client_msg_id
    seq = session_driver.append_events(chat['id'], [{
        'type': 'text', 'payload': payload, 'ts': session_driver.now_iso(),
    }])
    flushed = seq - 1  # 本条消息之前的水位
    job = jobs.enqueue('reply', ticket_id, chat.get('step') or '', {
        'mode': 'message', 'chat_id': chat['id'], 'flushed_seq': flushed,
    })
    return {'ok': True, 'chat_id': chat['id'], 'seq': seq,
            'job_id': job['id'], 'queued': True}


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
    _end_assignment(ticket, 'cancelled')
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
    # R3.4：单步同样先落库；锁与 chat 由入队方同步建好，消费者只执行
    # （payload 带引用，A9 强杀后 requeue 重跑同一 chat/锁）
    jobs.enqueue('dispatch', ticket_id, step,
                 {'mode': 'step', 'chat_id': chat['id'], 'lock_path': lock_path})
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
    action, target = transition.resolve_jump(step, 'pass', route)
    if action == 'done':
        # D22：免除直达收口同样过不变量
        from domain import invariants
        violations = invariants.all_invariants(ticket, route)
        if violations:
            v = violations[0]
            verdicts.append_invariant_attention(ticket, v['code'], v['detail'], step)
            _set_report(ticket, 'failed')
            store.save_ticket(ticket)
            return {'ok': False, 'code': 'INVARIANT_VIOLATED',
                    'detail': '%s: %s' % (v['code'], v['detail'])}
    _append_signature(ticket, step, role_id, 'skip', 'skip', [], reason, '')
    _append_transition(ticket, step, target if action == 'step' else None,
                       'skip', [], role_id, '')
    _apply_transition(ticket, action, target)
    if action == 'done':
        _set_report(ticket, 'ready')
    store.save_ticket(ticket)
    return {'ok': True, 'ticket': store.load_ticket(ticket_id)}


def _resolve_attentions(ticket, step, by='manual'):
    """D16：人工判定后解决该工序未决 attention（顺带写 resolved_at，为 P3 预埋）。"""
    for att in ticket.get('attention', []):
        if att.get('step') == step and not att.get('resolved_at'):
            att['resolved_by'] = by
            att['resolved_at'] = verdicts.now_ts()


def decide_ticket_step(ticket_id, step, action, reason='', target='', note=''):
    """人工判定闭环（v1.4.2 D1/D2 + P3 · D19/D22）。

    action ∈ {pass, fail, rework, resume}；四支统一先解决该工序未决 attention
    （resolved_by/resolved_at，D19——P2 漏了 resume）；pass 直达收口前过
    不变量，违例返回 INVARIANT_VIOLATED{code, detail}（与 MCP 同码）。
    复用 transition.resolve_jump + save_ticket，不新增写工单文件的逻辑（C2）。
    人工 pass 不经门禁复核（C4）。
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

    # D19：四支统一解决未决 attention（先解决，判定即人的回答）
    _resolve_attentions(ticket, step)

    if action == 'pass':
        act, tgt = transition.resolve_jump(step, 'pass', route)
        if act == 'done':
            from domain import invariants
            violations = invariants.all_invariants(ticket, route)
            if violations:
                v = violations[0]
                verdicts.append_invariant_attention(ticket, v['code'], v['detail'], step)
                _set_report(ticket, 'failed')
                store.save_ticket(ticket)
                return {'ok': False, 'code': 'INVARIANT_VIOLATED',
                        'detail': '%s: %s' % (v['code'], v['detail'])}
        _append_manual_signature(ticket, step, 'sign', 'pass', '', awaiting['chat_id'])
        _append_transition(ticket, step, tgt if act == 'step' else None,
                           'pass', [], 'manual', awaiting['chat_id'])
        _apply_transition(ticket, act, tgt)
        if act == 'done':
            _set_report(ticket, 'ready')
            _resolve_invariants(ticket)
        store.save_ticket(ticket)
        # R3.4：判定结果先落库再投递到主对话调度流水（deliver job）
        jobs.enqueue('deliver', ticket_id, step,
                     {'step': step, 'verdict': 'pass', 'action': act,
                      'target': tgt if act == 'step' else ''})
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
        if act == 'done':  # fail/rework 的 on 指到 done（罕见）同样过收口
            _set_report(ticket, 'ready')
        store.save_ticket(ticket)
        # R3.4：退回/重做结果同样走 deliver job 投递调度流水
        jobs.enqueue('deliver', ticket_id, step,
                     {'step': step, 'verdict': action, 'action': act,
                      'target': tgt if act == 'step' else ''})
        return {'ok': True, 'ticket': store.load_ticket(ticket_id)}

    if action == 'resume':
        note = (note or '').strip()
        if not note:
            return {'ok': False, 'code': 'NOTE_REQUIRED', 'detail': '补充要求必须填写备注'}
        store.save_ticket(ticket)  # 先落 resolved_*（D19），再续跑
        # R3.4：续跑也先落库（reply job；resume_ticket 内部再 enqueue dispatch）
        jobs.enqueue('reply', ticket_id, step, {'note': note})
        return {'ok': True, 'ticket': store.load_ticket(ticket_id)}

    return {'ok': False, 'code': 'BAD_ACTION', 'detail': '未知判定动作: %s' % action}


def _resolve_invariants(ticket):
    """人工判定使工单脱离阻塞时，顺带解决未决 invariant attention。"""
    for att in ticket.get('attention', []):
        if att.get('kind') == 'invariant' and not att.get('resolved_at'):
            att['resolved_by'] = 'manual'
            att['resolved_at'] = verdicts.now_ts()


def ticket_events(chat_id, before_seq=None, after_seq=None, limit=50):
    """分页/增量读取会话事件（R2.5）；chat 不存在返回 None。"""
    if session_driver.get_chat(chat_id) is None:
        return None
    return session_driver.list_events(chat_id, before_seq=before_seq, after_seq=after_seq, limit=limit)


def reap_chats():
    """僵死收口（A16 + P3 · A8）：running chat 置 interrupted + assignment 收口。"""
    from domain.models import TravelerChat
    from extensions import db
    chats = TravelerChat.query.filter_by(status='running').all()
    tickets_touched = set()
    for chat in chats:
        chat.status = 'interrupted'
        chat.finished_at = session_driver.now_iso()
        if not chat.code:
            chat.code = 'INTERRUPTED'
        # 手工会话（P2 D12）ticket_id 为空、无租约/工单文件，跳过锁释放与工单收口（A28）
        if chat.ticket_id is not None:
            tickets_touched.add(chat.ticket_id)
            _release(_lock_path(chat.ticket_id, chat.step))
    db.session.commit()
    for tid in tickets_touched:
        ticket = store.load_ticket(tid)
        if ticket is not None and ticket.get('status') not in ('verified', 'cancelled'):
            _end_assignment(ticket, 'interrupted')
            _set_report(ticket, 'blocked')
            store.save_ticket(ticket)
    return len(chats)
