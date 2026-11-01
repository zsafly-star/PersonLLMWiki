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


def _svc_home():
    return os.environ.get(
        'TRAVELER_SVC_HOME', os.path.expanduser(os.path.join('~', '.traveler')))


def pid_file():
    return os.path.join(_svc_home(), 'svc.pid')


def log_file():
    return os.path.join(_svc_home(), 'logs', 'svc.log')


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
        proc = Popen(
            [sys.executable, '-m', 'app'], cwd=SVC_DIR,
            env={**os.environ,
                 'TRAVELER_SVC_PORT': str(port),
                 'TRAVELER_SVC_HOME': home,
                 'PYTHONIOENCODING': 'utf-8'},
            stdout=fp, stderr=fp,
            creationflags=_CREATE_NO_WINDOW)
    with open(pid_file(), 'w', encoding='utf-8') as f:
        json.dump({'pid': proc.pid, 'port': port,
                   'started_at': datetime.datetime.now().isoformat(timespec='seconds'),
                   'started_by': 'plw'}, f, ensure_ascii=False)
    return proc


def ensure_svc():
    """幂等入口：确保 traveler-svc 在跑。返回 (alive, started, detail)。"""
    if os.environ.get('TRAVELER_SVC_AUTOSTART', '') == '0':
        return svc_alive(), False, 'autostart disabled'
    if svc_alive():
        return True, False, 'already running'
    with _SPAWN_LOCK:
        if svc_alive():  # 二次检查，防并发双启
            return True, False, 'already running'
        p = read_pid()
        if p and pid_running(p.get('pid')) and port_reachable(p.get('port')):
            return True, False, 'reused existing pid'  # 复用，不覆盖 pid 文件
        if getattr(sys, 'frozen', False):
            return False, False, 'frozen build: cannot spawn'
        if not os.path.isdir(SVC_DIR):
            return False, False, 'svc dir missing: %s' % SVC_DIR
        import time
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
