"""DSH CLI 桥接（traveler-svc 精简版，v1.5.0 P1 / R1.1）。

由 PLW 的 common/dsh_bridge.py 精简而来，只保留会话执行所需的三个原语：
- spawn(prompt, cwd)：首跑（不带 --session-id，会话 id 由 DSH 产出）
- resume(prompt, session_id, cwd)：续接（--session-id 只续不建，v1.4.0 D8/C10）
- consume(stdout)：解析 `--json` 逐行事件流，提取 sessionId

不带 PLW 的 web 拉起 / token URL / 更新检查 / iframe 认证等 UI 依赖。

配置：dsh 命令优先级 TRAVELER_DSH_CMD 环境变量 > ~/.traveler/dsh_config.json >
PATH 上的 dsh。配置文件是本服务自己的（不读写 ~/.personllmwiki/）。
"""
import json
import os
import re
import shutil
import subprocess
import urllib.request
import urllib.error

# 最低版本门禁（沿用 PLW v1.4.0 实测基线）
MIN_DSH_VERSION = '0.1.0-rc.6'

DEFAULT_DSH_URL = 'http://127.0.0.1:3080'
HEALTH_TIMEOUT = 2.0

STATUS_NOT_INSTALLED = 'not_installed'
STATUS_VERSION_LOW = 'version_low'
STATUS_NOT_RUNNING = 'not_running'
STATUS_RUNNING = 'running'

_VERSION_CACHE_TTL = 30.0
_version_cache = {'ts': 0.0, 'value': None}


# ─── 配置（自有 ~/.traveler/dsh_config.json） ──────────────

def _config_path():
    from settings import Config
    return os.path.join(Config.INSTANCE_PATH, 'dsh_config.json')


def _read_config():
    path = _config_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, IOError):
        return {}


def _write_config(config):
    import tempfile
    path = _config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.dsh_config-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def set_config(dsh_cmd=None, dsh_url=None):
    """更新 DSH 配置（仅更新传入的非 None 字段）。"""
    import time
    cfg = _read_config()
    if dsh_cmd is not None:
        cfg['dsh_cmd'] = dsh_cmd.strip()
    if dsh_url is not None:
        cfg['dsh_url'] = (dsh_url or '').strip() or DEFAULT_DSH_URL
    _write_config(cfg)
    _version_cache['ts'] = 0.0
    _version_cache['value'] = None
    return get_config()


def get_config():
    cfg = _read_config()
    cfg['dsh_cmd'] = os.environ.get('TRAVELER_DSH_CMD', '') or cfg.get('dsh_cmd', '')
    cfg.setdefault('dsh_url', DEFAULT_DSH_URL)
    return cfg


# ─── 命令探测 ──────────────────────────────────────────────

def _resolve_dsh_cmd():
    """解析 DSH 命令路径：优先配置，回退 PATH。None 表示未安装。"""
    cfg = get_config()
    configured = cfg.get('dsh_cmd', '')
    if configured and os.path.isfile(configured):
        return configured
    if configured:
        for candidate in ('dsh.cmd', 'dsh.exe', 'dsh'):
            p = os.path.join(configured, candidate)
            if os.path.isfile(p):
                return p
        for candidate in ('dsh.cmd', 'dsh.exe', 'dsh'):
            p = os.path.join(configured, 'node_modules', '.bin', candidate)
            if os.path.isfile(p):
                return p
    return shutil.which('dsh')


def is_installed():
    return _resolve_dsh_cmd() is not None


# ─── 版本与健康检查 ────────────────────────────────────────

def _find_node():
    """定位 node.exe：优先 PATH 与常见安装目录（dsh.cmd shim 依赖 node）。"""
    found = shutil.which('node') or shutil.which('node.exe')
    if found:
        return found
    for cand in (r'C:\Program Files\nodejs', r'C:\Program Files (x86)\nodejs',
                 os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs', 'nodejs')):
        p = os.path.join(cand, 'node.exe')
        if os.path.isfile(p):
            return p
    return None


def _subprocess_env():
    """子进程环境：显式注入 node 目录，避免 GUI/无 PATH 场景下 shim 起不来。"""
    env = os.environ.copy()
    node = _find_node()
    if node:
        env['PATH'] = os.path.dirname(node) + os.pathsep + env.get('PATH', '')
    return env


def _resolve_node_argv(dsh_cmd):
    """npm .cmd shim → (node_exe, bin.js)，绕过 cmd.exe 对多行 prompt 的二次解析。"""
    if not dsh_cmd or os.path.splitext(dsh_cmd)[1].lower() not in ('.cmd', '.bat'):
        return dsh_cmd, None
    try:
        with open(dsh_cmd, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()
    except (OSError, IOError):
        return dsh_cmd, None
    m = re.search(r'["\']([^"\']+\.js)["\']', content)
    if not m:
        return dsh_cmd, None
    js_path = m.group(1).replace('%dp0%', os.path.dirname(dsh_cmd) + os.path.sep)
    bin_js = os.path.normpath(js_path)
    node = _find_node()
    if not node or not os.path.isfile(bin_js):
        return dsh_cmd, None
    return node, bin_js


def _parse_version(text):
    if not text:
        return None
    m = re.search(r'(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)', text)
    return m.group(1) if m else None


def _version_tuple(version):
    m = re.match(r'^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z]+)\.?(\d+))?$', version or '')
    if not m:
        return None
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    pre_label = m.group(4)
    pre_num = int(m.group(5)) if m.group(5) else 0
    return (major, minor, patch, 1 if pre_label is None else 0, pre_label or '', pre_num)


def version_ok(version):
    """版本是否满足门禁（>= MIN_DSH_VERSION）；未知版本按不满足处理（fail-closed）。"""
    if not version:
        return False
    vt = _version_tuple(version)
    mt = _version_tuple(MIN_DSH_VERSION)
    if vt is None or mt is None:
        return False
    return vt >= mt


def get_version():
    import time
    if time.time() - _version_cache['ts'] < _VERSION_CACHE_TTL:
        return _version_cache['value']
    cmd = _resolve_dsh_cmd()
    if not cmd:
        return None
    try:
        out = subprocess.run(
            [cmd, '--version'],
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=10,
            cwd=os.path.dirname(cmd),
            env=_subprocess_env(),
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        text = (out.stdout or '').strip() or (out.stderr or '').strip()
        version = _parse_version(text)
    except (subprocess.SubprocessError, OSError):
        version = None
    _version_cache['ts'] = time.time() if version else 0.0
    _version_cache['value'] = version
    return version


def check_health(url=None, timeout=HEALTH_TIMEOUT):
    """DSH web 是否在运行：任何 HTTP 响应（含 401）都算监听；仅连接失败算未运行。"""
    target = (url or get_config().get('dsh_url') or DEFAULT_DSH_URL).rstrip('/')
    if not re.match(r'^https?://', target):
        return False
    try:
        req = urllib.request.Request(target, headers={'User-Agent': 'traveler-svc-dsh'})
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def get_status():
    """DSH 可用性（dispatch.start_ticket 的 DSH_NOT_AVAILABLE 判定用）。"""
    cmd = _resolve_dsh_cmd()
    installed = cmd is not None
    version = get_version() if installed else None
    ok = version_ok(version)
    if not installed:
        status = STATUS_NOT_INSTALLED
        running = False
    elif not ok:
        status = STATUS_VERSION_LOW
        running = False
    else:
        running = check_health()
        status = STATUS_RUNNING if running else STATUS_NOT_RUNNING
    return {
        'status': status,
        'installed': installed,
        'version': version,
        'version_ok': ok,
        'running': running,
        'cmd': cmd or '',
        'min_version': MIN_DSH_VERSION,
    }


# ─── 三个原语：spawn / resume / consume ───────────────────

def _build_argv(json_mode):
    """拼 headless argv；npm shim 解析为 (node, bin.js) 绕过 cmd.exe。"""
    from settings import Config
    cmd = _resolve_dsh_cmd()
    if not cmd:
        return None
    exe, bin_js = _resolve_node_argv(cmd)
    if bin_js:
        args = [exe, bin_js, '--profile', Config.DSH_PROFILE]
    else:
        args = [cmd, '--profile', Config.DSH_PROFILE]
    if json_mode:
        args.append('--json')
    return args


def _parse_json_events(stdout):
    """把 `--json` 的 stdout 逐行解析为事件列表，提取 sessionId（容错 C7）。"""
    import datetime
    events = []
    dsh_session_id = None
    for line in (stdout or '').splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            events.append({'type': 'unknown', 'payload': {'_raw': line},
                           'ts': datetime.datetime.now().isoformat(), 'raw': line})
            continue
        if not isinstance(obj, dict):
            obj = {'_raw': line}
        etype = obj.get('type') or ('session' if ('sessionId' in obj or 'session_id' in obj) else 'unknown')
        if etype == 'session' and not dsh_session_id:
            sid = obj.get('sessionId') or obj.get('session_id') or obj.get('id')
            if sid:
                dsh_session_id = str(sid)
        events.append({'type': etype, 'payload': obj,
                       'ts': datetime.datetime.now().isoformat(), 'raw': line})
    return events, dsh_session_id


def consume(stdout):
    """消费 `--json` 的 stdout：返回 (events, dsh_session_id)。"""
    return _parse_json_events(stdout)


def _run(args, cwd, timeout):
    cmd = _resolve_dsh_cmd()
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=timeout, cwd=cwd if cwd is not None else os.path.dirname(cmd),
            env=_subprocess_env(),
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    except subprocess.TimeoutExpired:
        return {'ok': False, 'stdout': '', 'stderr': '',
                'error': f'执行超时（>{timeout}s）', 'exit_code': None}
    except (OSError, subprocess.SubprocessError) as e:
        return {'ok': False, 'stdout': '', 'stderr': '', 'error': str(e), 'exit_code': None}
    return {'ok': proc.returncode == 0,
            'stdout': proc.stdout or '', 'stderr': proc.stderr or '',
            'error': '' if proc.returncode == 0 else (proc.stderr or proc.stdout or '执行失败'),
            'exit_code': proc.returncode}


def spawn(prompt, cwd=None, timeout=900):
    """首跑：不带 --session-id（会话 id 由 DSH 首跑产出，自造即错，D8）。"""
    args = _build_argv(json_mode=True)
    if args is None:
        return _dsh_unavailable()
    args.append(prompt)
    return _run(args, cwd, timeout)


def resume(prompt, session_id, cwd=None, timeout=900):
    """续接：--session-id 只续不建（D8/C10）；会话不存在由调用方看 session_not_exist。"""
    args = _build_argv(json_mode=True)
    if args is None:
        return _dsh_unavailable()
    args += ['--session-id', session_id]
    args.append(prompt)
    return _run(args, cwd, timeout)


def _dsh_unavailable():
    return {'ok': False, 'stdout': '', 'stderr': '',
            'error': 'DSH 不可用（not_installed / version_low）', 'exit_code': None}


# ─── 兼容封装（dispatch / session_driver 的既有调用面） ────

def run_headless_json(prompt, session_id=None, cwd=None, timeout=900):
    """headless `--json` 事件流封装（= session_id ? resume : spawn + consume）。"""
    status = get_status()
    if status['status'] in (STATUS_NOT_INSTALLED, STATUS_VERSION_LOW):
        return {'success': False, 'dsh_session_id': None, 'events': [],
                'error': f'DSH 不可用（{status["status"]}）', 'exit_code': None,
                'session_not_exist': False}
    if session_id:
        res = resume(prompt, session_id, cwd=cwd, timeout=timeout)
    else:
        res = spawn(prompt, cwd=cwd, timeout=timeout)
    if not res['ok'] and not res['stdout'] and res['exit_code'] is None:
        return {'success': False, 'dsh_session_id': None, 'events': [],
                'error': res['error'], 'exit_code': None, 'session_not_exist': False}
    events, dsh_session_id = consume(res['stdout'])
    session_not_exist = bool(session_id) and 'does not exist' in (res['stdout'] + res['stderr'])
    return {
        'success': res['ok'],
        'dsh_session_id': dsh_session_id,
        'events': events,
        'error': res['error'],
        'exit_code': res['exit_code'],
        'session_not_exist': session_not_exist,
    }


def run_headless(prompt, timeout=600, cwd=None):
    """v1.3.0 卡片路径的 headless 调用（不带 --json）。"""
    status = get_status()
    if status['status'] in (STATUS_NOT_INSTALLED, STATUS_VERSION_LOW):
        return {'success': False, 'output': '', 'error': f'DSH 不可用（{status["status"]}）', 'exit_code': None}
    args = _build_argv(json_mode=False)
    if args is None:
        return {'success': False, 'output': '', 'error': 'DSH 不可用（not_installed）', 'exit_code': None}
    args.append(prompt)
    res = _run(args, cwd, timeout)
    return {
        'success': res['ok'],
        'output': res['stdout'] + res['stderr'],
        'error': res['error'],
        'exit_code': res['exit_code'],
    }
