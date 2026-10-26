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

# 租约超时（须 > run_headless 的 600s 超时）
LOCK_TIMEOUT = timedelta(seconds=900)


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
