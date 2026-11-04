"""traveler-svc 生命周期（v1.5.0 P1 R1.7，D13 按需拉起）。

PLW 在页面路由探活失败时拉起 traveler-svc（lazy spawn，一次）：
- TRAVELER_SVC_AUTOSTART=0 可关闭（默认开）；
- 防重复：pid 文件 + 端口探活，复用不重复 spawn；
- TRAVELER_SVC_AUTOSTOP=1 时 PLW 退出收掉**自己拉起的** pid（默认不收，
  独立系统定位，避免误杀用户手工起的实例）；
- 打包形态（sys.frozen）不 spawn；超时不 kill（进程可能还在起）。
"""
import atexit
import ctypes
import datetime
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request

from config import Config

# 模块级引用，便于测试 monkeypatch（伪码 §11.8.1 的 subprocess.Popen）
Popen = subprocess.Popen

# 本仓 traveler-svc/ 目录（固定路径，不从请求参数取）。
# __file__ = <repo>/src/modules/traveler/svc.py → 上溯 4 级到仓库根
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
SVC_DIR = os.path.normpath(os.path.join(_REPO_ROOT, 'traveler-svc'))

POLL = 0.2  # 秒；探活轮询间隔

_SPAWN_LOCK = threading.Lock()  # 模块级，防并发双启

_CREATE_NO_WINDOW = 0x08000000 if os.name == 'nt' else 0

# ─── 版本核对（v1.5.3 · P1）：复用前问一句"你是什么版本" ─────────

_VERSION_TIMEOUT = 1.5       # GET /api 探版本超时（秒）
_PORT_RELEASE_TIMEOUT = 5.0  # 重启等端口释放上限（秒）

# 模块级状态（D5：同一 PLW 进程内只判断/提示一次）
_version_checked = False
_pending_hint = None
_version_check_lock = threading.Lock()


def _svc_home():
    return os.environ.get(
        'TRAVELER_SVC_HOME', os.path.expanduser(os.path.join('~', '.traveler')))


def pid_file():
    return os.path.join(_svc_home(), 'svc.pid')


def log_file():
    return os.path.join(_svc_home(), 'logs', 'svc.log')


def svc_out_log():
    """traveler-svc 子进程的 stdout/stderr 落点（与 PLW 结构化日志分离）。

    v1.5.3 R1.1：子进程 CRT 会按自身偏移写 fd，若与 svc.log 共用同一 fd，
    会把父进程追加的结构化行覆盖。故子进程 stdout 独立到一个文件。
    """
    return os.path.join(_svc_home(), 'logs', 'svc.out.log')


def spawn_wait():
    try:
        return float(os.environ.get('TRAVELER_SVC_SPAWN_TIMEOUT_S', '8'))
    except ValueError:
        return 8.0


def _svc_port():
    """拉起用的端口：TRAVELER_SVC_PORT 优先，其次从 TRAVELER_SVC_URL 解析。"""
    if os.environ.get('TRAVELER_SVC_PORT'):
        return int(os.environ['TRAVELER_SVC_PORT'])
    from urllib.parse import urlparse
    return urlparse(Config.TRAVELER_SVC_URL).port or 8091


def svc_alive(timeout=0.5):
    """探活 traveler-svc（任何 HTTP 响应即存活；仅页面路由使用）。"""
    try:
        with urllib.request.urlopen(
                Config.TRAVELER_SVC_URL.rstrip('/') + '/traveler', timeout=timeout):
            return True
    except Exception:
        return False


def read_pid():
    """读 pid 文件；不存在/解析失败 → None。"""
    try:
        with open(pid_file(), 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def pid_running(pid):
    """进程存活探测。Windows 上 os.kill(pid, 0) 会真杀进程，必须走 ctypes。"""
    if not pid or pid <= 0:
        return False
    if os.name == 'nt':
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)  # POSIX：信号 0 只探测不发送
        return True
    except OSError:
        return False


def port_reachable(port, timeout=0.3):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=timeout):
            return True
    except OSError:
        return False


def _terminate(pid):
    if os.name == 'nt':
        # sig=9 → TerminateProcess(9)；对孤儿 svc 是可接受的硬收口
        os.kill(pid, 9)
    else:
        import signal
        os.kill(pid, signal.SIGTERM)


def _spawn():
    """真正拉起子进程并写 pid 文件；返回 Popen 对象（探活由调用方负责）。"""
    port = _svc_port()
    home = _svc_home()
    os.makedirs(os.path.dirname(log_file()), exist_ok=True)
    with open(log_file(), 'a', encoding='utf-8') as fp:
        fp.write('[%s] spawn by PLW, port=%s\n' % (
            datetime.datetime.now().isoformat(timespec='seconds'), port))
        fp.flush()
        # v1.5.3 R1.1：子进程 stdout/stderr 走独立文件，避免其 CRT 按自身
        # 偏移覆盖 svc.log 里父进程追加的结构化行
        with open(svc_out_log(), 'a', encoding='utf-8') as out_fp:
            proc = Popen(
                [sys.executable, '-m', 'app'], cwd=SVC_DIR,
                env={**os.environ,
                     'TRAVELER_SVC_PORT': str(port),
                     'TRAVELER_SVC_HOME': home,
                     'PYTHONIOENCODING': 'utf-8'},
                stdout=out_fp, stderr=out_fp,
                creationflags=_CREATE_NO_WINDOW)
    with open(pid_file(), 'w', encoding='utf-8') as f:
        json.dump({'pid': proc.pid, 'port': port,
                   'started_at': datetime.datetime.now().isoformat(timespec='seconds'),
                   'started_by': 'plw'}, f, ensure_ascii=False)
    return proc


def _log(msg):
    """写 svc.log；写失败静默（不阻断主流程）。"""
    try:
        os.makedirs(os.path.dirname(log_file()), exist_ok=True)
        with open(log_file(), 'a', encoding='utf-8') as fp:
            fp.write('[%s] %s\n' % (
                datetime.datetime.now().isoformat(timespec='seconds'), msg))
    except OSError:
        pass


def _local_version():
    """spawn 目标目录的 traveler-svc/VERSION（去 BOM/空白）；缺失 → None。"""
    try:
        with open(os.path.join(SVC_DIR, 'VERSION'), 'r', encoding='utf-8') as f:
            return f.read().lstrip('\ufeff').strip()
    except OSError:
        return None


def _svc_version():
    """GET /api 拿运行进程自报的 version；404/超时/无 version → None。"""
    try:
        url = Config.TRAVELER_SVC_URL.rstrip('/') + '/api'
        with urllib.request.urlopen(url, timeout=_VERSION_TIMEOUT) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        if isinstance(data, dict):
            v = (data.get('version') or '').strip()
            return v or None
    except Exception:
        return None
    return None


def _svc_running_count():
    """/api/ops/status 的 running；接口不可用（旧服务）→ None（视为非零）。"""
    try:
        url = Config.TRAVELER_SVC_URL.rstrip('/') + '/api/ops/status'
        with urllib.request.urlopen(url, timeout=_VERSION_TIMEOUT) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        if isinstance(data, dict):
            inner = data.get('data') if isinstance(data.get('data'), dict) else data
            running = inner.get('running')
            if isinstance(running, int):
                return running
    except Exception:
        return None
    return None


def _classify_version():
    """按运行版本 vs 本地 VERSION 分类，返回
    (classify, version, local, started_by, pid)。"""
    p = read_pid()
    started_by = p.get('started_by') if isinstance(p, dict) else None
    local = _local_version()
    version = _svc_version()
    if version is None:
        classify = 'unknown'
    elif local is not None and version == local:
        classify = 'same'
    elif started_by == 'plw':
        classify = 'stale_plw'
    else:
        classify = 'stale_manual'
    return classify, version, local, started_by, (p or {}).get('pid')


def _restart(version, local, pid):
    """stale_plw + running==0：terminate → 等端口释放 → _spawn → 再探活并确认版本。

    返回 None 表示重启成功（无需提示），否则返回提示文案。
    """
    port = _svc_port()
    if pid and pid_running(pid):
        _terminate(pid)
    deadline = time.monotonic() + _PORT_RELEASE_TIMEOUT
    while time.monotonic() < deadline and port_reachable(port):
        time.sleep(POLL)
    _spawn()
    deadline = time.monotonic() + spawn_wait()
    while time.monotonic() < deadline:
        if svc_alive(0.5):
            break
        time.sleep(POLL)
    else:
        return 'traveler-svc 重启失败，见 %s' % log_file()
    # D4：重启后再确认版本；仍不一致 → 放弃（防重启风暴，最多 1 次）
    new_version = _svc_version()
    if new_version is not None and local is not None and new_version == local:
        _log('[svc] restarted %s→%s' % (version or 'unknown', local))
        return None
    _log('[svc] restart did not converge: version=%s local=%s'
         % (new_version, local))
    return 'traveler-svc 重启后版本仍不一致，需手动处理'


def _stale_owned_action(version, local, pid, note=''):
    """stale_plw（或 unknown+自属）的处置：有活/状态不可知 → 提示；无活 → 重启。"""
    running = _svc_running_count()
    if running is None:
        return ('hint', 'traveler-svc 状态无法确认，暂停后重启才能用上新版本%s' % note)
    if running > 0:
        return ('hint', 'traveler-svc 有 %d 个正在执行的会话，'
                        '暂停后重启才能用上新版本%s' % (running, note))
    hint = _restart(version, local, pid)
    if hint is None:
        return ('restart', None)
    return ('restart_failed', hint)


def _check_version_once():
    """首次复用前核对版本 + 处置（D5：只跑一次）。返回提示文案或 None。"""
    global _version_checked, _pending_hint
    with _version_check_lock:
        if _version_checked:
            return _pending_hint
        _version_checked = True
        classify, version, local, started_by, pid = _classify_version()
        action, hint = 'keep', None
        if classify == 'same':
            action = 'keep'
        elif classify == 'stale_manual':
            action, hint = 'hint', ('traveler-svc 是 %s 版本（当前 %s），需手动重启'
                                    % (version or '未知', local or '未知'))
        elif classify == 'stale_plw':
            action, hint = _stale_owned_action(version, local, pid)
        else:  # unknown：按归属决定，提示说明没有版本接口
            note = '；服务没有版本接口，可能是旧版本'
            if started_by == 'plw':
                action, hint = _stale_owned_action(version, local, pid, note)
            else:
                action, hint = 'hint', ('traveler-svc 是 %s 版本（当前 %s），需手动重启%s'
                                        % (version or '未知', local or '未知', note))
        _log('[svc] classify=%s version=%s local=%s action=%s'
             % (classify, version or '-', local or '-', action))
        _pending_hint = hint
        return hint


def pending_hint():
    """取当前版本提示（幂等读；只出一次的语义由 _version_checked 保证）。"""
    return _pending_hint


def ensure_svc():
    """幂等入口：确保 traveler-svc 在跑。返回 (alive, started, detail)。"""
    if os.environ.get('TRAVELER_SVC_AUTOSTART', '') == '0':
        return svc_alive(), False, 'autostart disabled'
    if svc_alive():
        _check_version_once()
        return True, False, 'already running'
    with _SPAWN_LOCK:
        if svc_alive():  # 二次检查，防并发双启
            _check_version_once()
            return True, False, 'already running'
        p = read_pid()
        if p and pid_running(p.get('pid')) and port_reachable(p.get('port')):
            _check_version_once()
            return True, False, 'reused existing pid'  # 复用，不覆盖 pid 文件
        if getattr(sys, 'frozen', False):
            return False, False, 'frozen build: cannot spawn'
        if not os.path.isdir(SVC_DIR):
            return False, False, 'svc dir missing: %s' % SVC_DIR
        started_at = time.monotonic()
        _spawn()
        deadline = started_at + spawn_wait()
        while time.monotonic() < deadline:
            if svc_alive(0.5):
                return True, True, 'spawned in %.1fs' % (time.monotonic() - started_at)
            time.sleep(POLL)
        # 进程可能还在起，不 kill
        return False, True, 'spawn timeout; see %s' % log_file()


def _autostop():
    """AUTOSTOP=1 时由 atexit 调：只收 started_by='plw' 的 pid，手工实例不动。"""
    p = read_pid()
    if not p or p.get('started_by') != 'plw':
        return
    pid = p.get('pid')
    if pid and pid_running(pid):
        _terminate(pid)
    try:
        os.remove(pid_file())
    except OSError:
        pass


if os.environ.get('TRAVELER_SVC_AUTOSTOP', '') == '1':
    atexit.register(_autostop)
