"""DeepSeek Harness (DSH) 桥接层。

PersonLLMWiki 与 DSH 的唯一交互入口，收敛 DSH 的进程管理与 CLI 语法变化。

职责：
- 发现：DSH_URL 健康检查；已在跑 → 复用；未在跑 → 按 DSH_CMD 拉起
- 版本门禁：dsh --version ≥ 最低版本才启用 DSH 模式
- headless：控制台定时任务调用封装（dsh --profile headless "prompt"）

铁律：
- 只管理进程，不碰 DSH 文件；$DSH_HOME 与 ~/.personllmwiki 数据永不相交
- 优雅降级：DSH 缺失/版本过低 → 状态返回 not_installed / version_low，其余功能照常

状态机：
    not_installed  未配置 DSH_CMD 或命令不存在
    version_low    已安装但版本低于门禁（>=0.1.0-rc.6）
    starting       已拉起、进程存活但 web 未就绪（首次初始化可能耗时较长）
    not_running    已安装但 DSH web 未在运行（3080 无响应）
    running        已安装且 DSH web 健康
"""

import http.client
import json
import os
import shutil
import subprocess
import threading
import urllib.request
import urllib.error

# 最低版本门禁
MIN_DSH_VERSION = '0.1.0-rc.6'

# 默认 DSH web 地址
DEFAULT_DSH_URL = 'http://127.0.0.1:3080'

# 健康检查超时（秒）
HEALTH_TIMEOUT = 2.0

# 拉起后等待就绪的最大时长（秒）——DSH 首次启动需初始化 web profile（下载依赖），可能较慢
START_TIMEOUT = 300.0

# 状态枚举
STATUS_NOT_INSTALLED = 'not_installed'
STATUS_VERSION_LOW = 'version_low'
STATUS_NOT_RUNNING = 'not_running'
STATUS_STARTING = 'starting'
STATUS_RUNNING = 'running'

# 由本进程拉起的 DSH 句柄（用于 stop 时回收）
_managed_proc = None

# 本进程拉起的 DSH 打印的带认证 token 的 URL（DSH 0.1.5 起 web 需 token 认证）
_launch_url = None

# 版本探测结果缓存（避免每次状态查询都跑子进程）
_VERSION_CACHE_TTL = 30.0
_version_cache = {'ts': 0.0, 'value': None}

# 并发保护：start/stop/status 可能被 auto_start 后台线程与前端请求并发调用
_proc_lock = threading.Lock()
_version_lock = threading.Lock()


def _valid_http_url(url):
    """仅允许 http/https，防止 file:// 等 scheme 被当作健康检查目标或注入 iframe。"""
    import re
    return bool(re.match(r'^https?://', (url or '').strip()))


def _is_loopback_url(url):
    """校验 URL host 为回环地址（127.x / localhost / ::1），防止 SSRF。"""
    import ipaddress
    from urllib.parse import urlparse
    try:
        parsed = urlparse((url or '').strip())
    except ValueError:
        return False
    if parsed.scheme not in ('http', 'https'):
        return False
    host = (parsed.hostname or '').lower()
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_local_origin(origin):
    """校验请求 Origin 是否为本机（回环/localhost），用于 DSH 写操作防 CSRF/Drive-by。"""
    if not origin:
        return True
    import ipaddress
    from urllib.parse import urlparse
    try:
        host = (urlparse(origin).hostname or '').lower()
    except ValueError:
        return False
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# ─── 配置读写 ──────────────────────────────────────────────

def _config_path():
    """DSH 配置存储路径：~/.personllmwiki/instance/dsh_config.json"""
    from config import Config
    return os.path.join(Config.INSTANCE_PATH, 'dsh_config.json')


def _read_config():
    """读取 DSH 配置，不存在返回空 dict。"""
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
    """原子写入 DSH 配置。"""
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


def get_config():
    """获取 DSH 配置（带默认值）。"""
    cfg = _read_config()
    return {
        'dsh_cmd': cfg.get('dsh_cmd', ''),
        'dsh_url': cfg.get('dsh_url', DEFAULT_DSH_URL),
        'auto_start': bool(cfg.get('auto_start', False)),
        'dsh_mirror_url': cfg.get('dsh_mirror_url', ''),
        'dsh_registry': cfg.get('dsh_registry', ''),
    }


def set_config(dsh_cmd=None, dsh_url=None, auto_start=None, dsh_mirror_url=None, dsh_registry=None):
    """更新 DSH 配置（仅更新传入的非 None 字段）。返回完整配置。"""
    cfg = _read_config()
    if dsh_cmd is not None:
        if not isinstance(dsh_cmd, str):
            raise ValueError('DSH 命令必须是字符串')
        cmd = dsh_cmd.strip()
        # 仅允许文件名以 dsh 命名的可执行文件；目录路径由 _resolve_dsh_cmd 收敛到候选文件名
        if cmd and os.path.isfile(cmd) and os.path.basename(cmd).lower() not in ('dsh', 'dsh.exe', 'dsh.cmd'):
            raise ValueError('DSH 命令文件必须是 dsh / dsh.exe / dsh.cmd')
        cfg['dsh_cmd'] = cmd
    if dsh_url is not None:
        if not isinstance(dsh_url, str):
            raise ValueError('DSH 地址必须是字符串')
        url = (dsh_url or '').strip() or DEFAULT_DSH_URL
        if not _valid_http_url(url) or not _is_loopback_url(url):
            raise ValueError('DSH URL 仅支持 http/https 且 host 必须为回环地址（127.0.0.1/localhost）')
        cfg['dsh_url'] = url
    if auto_start is not None:
        cfg['auto_start'] = bool(auto_start)
    if dsh_mirror_url is not None:
        if not isinstance(dsh_mirror_url, str):
            raise ValueError('DSH 下载源必须是字符串')
        mirror = dsh_mirror_url.strip()
        if mirror and not _valid_http_url(mirror):
            raise ValueError('DSH 下载源仅支持 http/https')
        cfg['dsh_mirror_url'] = mirror
    if dsh_registry is not None:
        if not isinstance(dsh_registry, str):
            raise ValueError('DSH npm registry 必须是字符串')
        registry = dsh_registry.strip()
        if registry and not _valid_http_url(registry):
            raise ValueError('DSH npm registry 仅支持 http/https')
        cfg['dsh_registry'] = registry
    _write_config(cfg)
    # 命令变更后，版本缓存失效
    with _version_lock:
        _version_cache['ts'] = 0.0
        _version_cache['value'] = None
    return get_config()


# ─── 命令探测 ──────────────────────────────────────────────

def _resolve_dsh_cmd():
    """解析 DSH 命令路径：优先配置，回退 PATH。

    Returns:
        str | None: 可执行的 dsh 命令路径；None 表示未安装。
    """
    cfg = get_config()
    configured = cfg.get('dsh_cmd', '')
    if configured and os.path.isfile(configured):
        return configured
    if configured:
        # 配置的是目录（如安装目录），尝试定位 dsh 可执行文件
        for candidate in ('dsh.cmd', 'dsh.exe', 'dsh'):
            p = os.path.join(configured, candidate)
            if os.path.isfile(p):
                return p
        # npm 安装：可执行文件位于 node_modules/.bin/ 下（如 D:\DeepSeek Harness）
        for candidate in ('dsh.cmd', 'dsh.exe', 'dsh'):
            p = os.path.join(configured, 'node_modules', '.bin', candidate)
            if os.path.isfile(p):
                return p
    # 回退 PATH
    found = shutil.which('dsh')
    return found


def is_installed():
    """DSH 是否已安装（命令可解析）。"""
    return _resolve_dsh_cmd() is not None


# ─── 版本 ──────────────────────────────────────────────────

def get_version():
    """执行 dsh --version 并解析版本号。

    Returns:
        str | None: 版本号字符串；None 表示无法获取。
    """
    import time
    with _version_lock:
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

    # 仅缓存成功的探测结果；失败(None)不落缓存，避免放大"版本过低"误判
    with _version_lock:
        _version_cache['ts'] = time.time() if version else 0.0
        _version_cache['value'] = version
    return version


def _parse_version(text):
    """从 dsh --version 输出中提取版本号（如 "0.1.0-rc.6"）。

    匹配不到标准的 x.y.z[-prerelease] 时返回 None，绝不把命令报错/非版本文本
    当作版本号返回（否则会把 "node 不是内部或外部命令" 等误判为版本）。
    """
    import re
    if not text:
        return None
    # 匹配 x.y.z[-rc.N] 或 @deepseek-ai/dsh 后的版本
    m = re.search(r'(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)', text)
    return m.group(1) if m else None


def _find_node():
    """定位 node.exe：优先 DSH 运行时内置，其次 PATH/where，再常见安装目录。

    Returns:
        str | None: node 可执行文件路径。
    """
    for p in (os.path.join(get_dsh_home(), 'app', 'node', 'node.exe'),
              os.path.join(get_dsh_home(), 'app', 'node.exe'),
              os.path.join(get_dsh_home(), 'node', 'node.exe')):
        if os.path.isfile(p):
            return p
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
    """返回子进程环境，默认把 node 目录注入 PATH。

    脚本 shim（dsh.cmd / dsh.ps1）依赖 PATH 里的 node 才能运行；直接从桌面进程
    继承的 PATH 常不含 Node 安装目录（尤其 GUI 启动场景），这里显式补上，
    否则 dsh.cmd --version 会报 "node 不是内部或外部命令"。
    """
    env = os.environ.copy()
    node = _find_node()
    if node:
        node_dir = os.path.dirname(node)
        env['PATH'] = node_dir + os.pathsep + env.get('PATH', '')
    return env


def _resolve_node_argv(dsh_cmd):
    """若 dsh 命令是 npm 的 cmd/bat shim，返回 (node_exe, bin_js) 以绕过 cmd.exe。

    Windows 下通过 .cmd shim 传多行/含特殊字符（< > & | 换行）的 prompt 会被
    cmd.exe 二次解析：换行被当作命令分隔符、< 被当作重定向，导致 prompt 被截断
    （实测只收到第一行）。这里提取 shim 里指向的 bin.js，改用 `node bin.js`
    直执行——参数经 CreateProcess 直传 node，不再经 cmd.exe，多行/特殊字符完整。
    """
    import re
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
    js_path = m.group(1)
    # npm shim 用 %dp0% 指代 shim 所在目录（node_modules\.bin）
    js_path = js_path.replace('%dp0%', os.path.dirname(dsh_cmd) + os.sep)
    bin_js = os.path.normpath(js_path)
    node = _find_node()
    if not node or not os.path.isfile(bin_js):
        return dsh_cmd, None
    return node, bin_js


def _version_tuple(version):
    """把版本号拆为可比较元组，pre-release 视为低于正式版。

    例如 "0.1.0-rc.6" -> (0, 1, 0, 'rc', 6)
    """
    import re
    m = re.match(r'^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z]+)\.?(\d+))?$', version or '')
    if not m:
        return None
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    pre_label = m.group(4)
    pre_num = int(m.group(5)) if m.group(5) else 0
    # 正式版 > 任意 pre-release：正式版第 4 位为 1，pre-release 为 0
    return (major, minor, patch, 1 if pre_label is None else 0, pre_label or '', pre_num)


def version_ok(version):
    """版本是否满足门禁（>= MIN_DSH_VERSION）。

    Args:
        version: str | None

    Returns:
        bool: None（未知版本）或无法解析时按不满足处理（fail-closed）。
    """
    if not version:
        return False
    vt = _version_tuple(version)
    mt = _version_tuple(MIN_DSH_VERSION)
    if vt is None or mt is None:
        # 无法解析 → 门禁不通过（fail-closed），避免放行未知版本
        return False
    return vt >= mt


# ─── 认证 URL 提取 ────────────────────────────────────────

def _extract_authenticated_url(text):
    """从 DSH stdout 行中提取带 token 的认证 URL。

    DSH 0.1.5 起 `dsh web` 启动时打印形如
    ``dsh web: http://127.0.0.1:3080/?token=xxx`` 的认证地址；iframe 需用
    带 token 的 URL 才能通过认证看到页面（裸地址会 401 空白）。
    """
    import re
    if not text:
        return None
    # 仅匹配回环地址的带 token URL，避免误采 LAN 非回环地址
    m = re.search(
        r'https?://(?:127\.\d+\.\d+\.\d+|localhost|\[::1\])(?::\d+)?/\?token=[A-Za-z0-9_-]+',
        text,
    )
    return m.group(0) if m else None


# ─── token URL 持久化 ─────────────────────────────────────
# DSH 0.1.5 起 web 需 token 认证，而 token 只在 `dsh web` 启动时打印到 stdout。
# 若 DSH 由「前一个 PLW 进程」或「用户手动」启动，本进程拿不到 stdout token，iframe
# 只能加载裸地址 → 401。故把捕获到的 token URL 落盘，跨 PLW 重启仍可复用（只要 DSH
# 进程未重启、token 未失效）。

def _launch_url_path():
    """token URL 持久化路径：~/.personllmwiki/instance/dsh_launch_url.txt"""
    from config import Config
    return os.path.join(Config.INSTANCE_PATH, 'dsh_launch_url.txt')


def _read_launch_url():
    """读取上次持久化的带 token 的 DSH URL；不存在/非法返回 None。"""
    path = _launch_url_path()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            url = f.read().strip()
    except (OSError, IOError):
        return None
    return url if (_valid_http_url(url) and _is_loopback_url(url)) else None


def _write_launch_url(url):
    """原子写入带 token 的 DSH URL。"""
    import tempfile
    path = _launch_url_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.dsh_launch_url-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(url)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def _clear_launch_url():
    """清除持久化的 token URL。"""
    path = _launch_url_path()
    if os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass


# ─── 健康检查 ──────────────────────────────────────────────

def check_health(url=None, timeout=HEALTH_TIMEOUT):
    """检查 DSH web 是否在运行（HTTP 可达即视为存活）。

    DSH 0.1.5 起根路径可能返回 401（需认证）；2xx/3xx/4xx/5xx 均说明服务在
    监听并响应 HTTP，视为存活。仅网络连接失败（URLError/OSError）才判未运行。

    Returns:
        bool: True 表示 DSH web 正在运行。
    """
    target = (url or get_config().get('dsh_url') or DEFAULT_DSH_URL).rstrip('/')
    if not _valid_http_url(target) or not _is_loopback_url(target):
        return False
    try:
        # 禁用重定向跟随，防止回环地址被 302 引导至内网/云元数据（盲 SSRF 加固）
        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        opener = urllib.request.build_opener(_NoRedirect)
        req = urllib.request.Request(target, headers={'User-Agent': 'PersonLLMWiki-DSHBridge'})
        with opener.open(req, timeout=timeout):
            return True
    except urllib.error.HTTPError as e:
        # 收到任何 HTTP 状态码（401/403/404/500 等）都说明服务在监听并响应，视为存活
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


# ─── 状态 ──────────────────────────────────────────────────

def get_status():
    """获取 DSH 完整状态，供桌面壳 DSH 模式与设置页使用。

    Returns:
        dict:
            status:  not_installed / version_low / starting / not_running / running
            installed / version / version_ok / running / url / cmd / min_version
    """
    global _managed_proc
    cfg = get_config()
    cmd = _resolve_dsh_cmd()
    installed = cmd is not None
    version = get_version() if installed else None
    ok = version_ok(version)

    if not installed:
        running = False
        status = STATUS_NOT_INSTALLED
    elif not ok:
        running = False
        status = STATUS_VERSION_LOW
    else:
        running = check_health(cfg.get('dsh_url'))
        if running:
            status = STATUS_RUNNING
        elif _managed_proc is not None:
            if _managed_proc.poll() is None:
                # 本进程拉起的 DSH 仍在启动（首次初始化 web profile 可能较慢）
                status = STATUS_STARTING
            else:
                # 进程已退出：清理句柄，避免误判为"仍在启动"
                with _proc_lock:
                    if _managed_proc is not None and _managed_proc.poll() is not None:
                        _managed_proc = None
                status = STATUS_NOT_RUNNING
        else:
            status = STATUS_NOT_RUNNING

    # DSH 0.1.5 起 web 需 token 认证。优先本进程捕获到的 token URL；其次持久化的
    # token URL（DSH 由前一个进程/用户自启时，本进程拿不到 stdout token）；最后回退裸地址。
    effective_url = _launch_url or _read_launch_url()

    return {
        'status': status,
        'installed': installed,
        'version': version,
        'version_ok': ok,
        'running': running,
        'url': (effective_url if (running and effective_url) else (cfg.get('dsh_url') or DEFAULT_DSH_URL)),
        'cmd': cmd or '',
        'auto_start': cfg.get('auto_start', False),
        'min_version': MIN_DSH_VERSION,
    }


# ─── 启停 ──────────────────────────────────────────────────

def start(timeout=30.0):
    """拉起 DSH web（若未在跑）。只管理进程，不碰 DSH 文件。

    非阻塞：拉起后立即返回 status=starting；后台线程等待健康检查
    （最长时间 START_TIMEOUT，DSH 首次启动需初始化 web profile 可能较慢），
    前端通过轮询 get_status() 观察 starting → running / not_running。

    Returns:
        dict: {started, status, error}
    """
    status = get_status()
    if status['status'] == STATUS_NOT_INSTALLED:
        return {'started': False, 'status': STATUS_NOT_INSTALLED, 'error': 'DSH 未安装'}
    if status['status'] == STATUS_VERSION_LOW:
        return {'started': False, 'status': STATUS_VERSION_LOW,
                'error': f'DSH 版本过低（{status["version"]} < {MIN_DSH_VERSION}）'}
    if status['status'] == STATUS_RUNNING:
        return {'started': True, 'status': STATUS_RUNNING, 'error': ''}
    if status['status'] == STATUS_STARTING:
        return {'started': True, 'status': STATUS_STARTING, 'error': ''}

    cmd = _resolve_dsh_cmd()
    global _managed_proc, _launch_url
    # 默认以 `dsh web` 启动（监听 3080）；DSH CLI 语法变化收敛于此。
    # 锁内双重检查，防止 auto_start 后台线程与前端点击并发重复拉起。
    with _proc_lock:
        if check_health():
            return {'started': True, 'status': STATUS_RUNNING, 'error': ''}
        if _managed_proc is not None and _managed_proc.poll() is None:
            return {'started': True, 'status': STATUS_STARTING, 'error': ''}
        try:
            # stdout 捕获：DSH 0.1.5 起启动打印带 token 的认证 URL（--no-open 仍打印），
            # 后台线程解析该 URL 供 iframe 加载；裸地址会 401 空白。
            _launch_url = None
            new_proc = subprocess.Popen(
                [cmd, 'web', '--no-open'],
                cwd=os.path.dirname(cmd),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding='utf-8',
                errors='replace',
                start_new_session=True,
                env=_subprocess_env(),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except (OSError, subprocess.SubprocessError) as e:
            return {'started': False, 'status': STATUS_NOT_RUNNING, 'error': f'启动 DSH 失败: {e}'}
        _managed_proc = new_proc

    def _read_stdout(proc):
        # 逐行读取 DSH 启动输出，捕获带 token 的认证 URL（进程退出后自然结束）。
        global _launch_url
        try:
            for line in proc.stdout:
                url = _extract_authenticated_url(line)
                if url:
                    _launch_url = url
                    _write_launch_url(url)
        except Exception:
            pass

    threading.Thread(target=_read_stdout, args=(new_proc,), daemon=True).start()

    # 后台等待健康检查（不阻塞调用方；首次初始化可能耗时较长）。
    # 超时或进程退出：清理句柄，状态经 get_status 回落到 not_running。
    def _wait_ready(proc):
        global _launch_url
        import time
        deadline = time.time() + START_TIMEOUT
        while time.time() < deadline:
            if check_health():
                return
            if proc.poll() is not None:
                break
            time.sleep(1)
        with _proc_lock:
            if _managed_proc is proc:
                _managed_proc = None
                _launch_url = None
                _clear_launch_url()

    threading.Thread(target=_wait_ready, args=(new_proc,), daemon=True).start()

    return {'started': True, 'status': STATUS_STARTING, 'error': ''}


def stop():
    """停止由本进程拉起的 DSH web（best-effort）。

    若 DSH 由用户自启（非本进程拉起），不强制 kill，仅做健康检查反馈。
    """
    global _managed_proc, _launch_url
    with _proc_lock:
        proc, _managed_proc = _managed_proc, None
        _launch_url = None
        _clear_launch_url()
    if proc is not None and proc.poll() is None:
        try:
            if os.name == 'nt':
                subprocess.run(
                    ['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=10,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
            else:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
        except (OSError, subprocess.SubprocessError):
            pass

    return {'stopped': not check_health()}


# ─── headless 调用 ─────────────────────────────────────────

def run_headless(prompt, timeout=600, cwd=None):
    """控制台定时任务 headless 调用封装。

    Args:
        prompt: 任务提示词
        timeout: 超时秒数
        cwd: 被干活的目标目录（作业卡的目标仓库等）；None 时保持
             原行为（在 DSH 命令所在目录执行）

    Returns:
        dict: {success, output, error, exit_code}
    """
    status = get_status()
    if status['status'] in (STATUS_NOT_INSTALLED, STATUS_VERSION_LOW):
        return {'success': False, 'output': '', 'error': f'DSH 不可用（{status["status"]}）', 'exit_code': None}

    cmd = _resolve_dsh_cmd()
    exe, bin_js = _resolve_node_argv(cmd)
    if bin_js:
        argv = [exe, bin_js, '--profile', 'headless', prompt]
    else:
        argv = [cmd, '--profile', 'headless', prompt]
    try:
        proc = subprocess.run(
            argv,
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout,
            cwd=cwd if cwd is not None else os.path.dirname(cmd),
            env=_subprocess_env(),
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        return {
            'success': proc.returncode == 0,
            'output': (proc.stdout or '') + (proc.stderr or ''),
            'error': '' if proc.returncode == 0 else (proc.stderr or proc.stdout or '执行失败'),
            'exit_code': proc.returncode,
        }
    except subprocess.TimeoutExpired:
        return {'success': False, 'output': '', 'error': f'执行超时（>{timeout}s）', 'exit_code': None}
    except (OSError, subprocess.SubprocessError) as e:
        return {'success': False, 'output': '', 'error': str(e), 'exit_code': None}


# ─── headless JSON 事件流（v1.4.0 会话调度） ─────────────

def run_headless_json(prompt, session_id=None, cwd=None, timeout=900):
    """headless `--json` 事件流封装（v1.4.0 会话调度，R2.1）。

    与 run_headless 的区别：追加 `--json` 逐行事件流，支持 `--session-id`
    续接（只续不建，D8/C10）；从 `session` 事件取 sessionId。

    Args:
        prompt: 任务提示词
        session_id: 续接的 DSH session id；None 表示首跑（新建会话）
        cwd: 目标目录（会话分区键，D9）
        timeout: 单步超时

    Returns:
        dict: {success, dsh_session_id, events, error, exit_code, session_not_exist}
        events 为 list[dict]，每项 {type, payload, ts, raw}。
    """
    status = get_status()
    if status['status'] in (STATUS_NOT_INSTALLED, STATUS_VERSION_LOW):
        return {'success': False, 'dsh_session_id': None, 'events': [],
                'error': f'DSH 不可用（{status["status"]}）', 'exit_code': None,
                'session_not_exist': False}

    cmd = _resolve_dsh_cmd()
    exe, bin_js = _resolve_node_argv(cmd)
    if bin_js:
        args = [exe, bin_js, '--profile', 'headless', '--json']
    else:
        args = [cmd, '--profile', 'headless', '--json']
    if session_id:
        args += ['--session-id', session_id]
    args.append(prompt)

    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=timeout, cwd=cwd if cwd is not None else os.path.dirname(cmd),
            env=_subprocess_env(),
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    except subprocess.TimeoutExpired:
        return {'success': False, 'dsh_session_id': None, 'events': [],
                'error': f'执行超时（>{timeout}s）', 'exit_code': None, 'session_not_exist': False}
    except (OSError, subprocess.SubprocessError) as e:
        return {'success': False, 'dsh_session_id': None, 'events': [],
                'error': str(e), 'exit_code': None, 'session_not_exist': False}

    stdout = proc.stdout or ''
    stderr = proc.stderr or ''
    events, dsh_session_id = _parse_json_events(stdout)
    session_not_exist = bool(session_id) and 'does not exist' in (stdout + stderr)
    return {
        'success': proc.returncode == 0,
        'dsh_session_id': dsh_session_id,
        'events': events,
        'error': '' if proc.returncode == 0 else (stderr or stdout or '执行失败'),
        'exit_code': proc.returncode,
        'session_not_exist': session_not_exist,
    }


def _parse_json_events(stdout):
    """把 `--json` 的 stdout 逐行解析为事件流，提取 sessionId。

    容错（C7）：非 JSON 行与未知 type 均保留 raw，不抛错。
    """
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
        etype = obj.get('type') or _infer_event_type(obj)
        if etype == 'session' and not dsh_session_id:
            sid = obj.get('sessionId') or obj.get('session_id') or obj.get('id')
            if sid:
                dsh_session_id = str(sid)
        events.append({'type': etype, 'payload': obj,
                       'ts': datetime.datetime.now().isoformat(), 'raw': line})
    return events, dsh_session_id


def _infer_event_type(obj):
    if 'sessionId' in obj or 'session_id' in obj:
        return 'session'
    return 'unknown'


# ─── 更新检查 ──────────────────────────────────────────────

def check_update():
    """检查 npm registry 上 @deepseek-ai/dsh 的最新版本。

    Returns:
        dict: {installed, latest, has_update, error}
        installed / latest 可能为 None（无法获取）。
    """
    installed = get_version()

    try:
        req = urllib.request.Request(
            'https://registry.npmjs.org/@deepseek-ai/dsh/latest',
            headers={'User-Agent': 'PersonLLMWiki-DSHBridge'}
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
        latest = data.get('version') if isinstance(data, dict) else None
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
        return {'installed': installed, 'latest': None, 'has_update': False,
                'error': f'获取最新版本失败: {e}', 'guidance': ''}

    iv = _version_tuple(installed) if installed else None
    lv = _version_tuple(latest) if latest else None
    has_update = bool(iv and lv and lv > iv)

    guidance = ''
    if has_update:
        guidance = (f'发现新版本 v{latest}（当前 {installed}）。请手动升级：'
                    f'在 DSH 安装目录执行 npm install @deepseek-ai/dsh@latest，然后重启 DSH。')

    return {'installed': installed, 'latest': latest, 'has_update': has_update,
            'error': '', 'guidance': guidance}


# ─── 运行时安装 / 更新 ────────────────────────────────────

# DSH 运行时安装目录（按用户隔离，升级=换 app、留 home）
DSH_HOME_BASE = os.path.join(
    os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'DeepSeekHarness')

def get_dsh_home():
    r"""DSH 运行时安装目录（%LOCALAPPDATA%\DeepSeekHarness）。"""
    return DSH_HOME_BASE


def get_dsh_data_home():
    """DSH 数据目录（profiles/skills/sessions 等）：优先 $DSH_HOME 环境变量，默认 ~/.dsh。"""
    env = os.environ.get('DSH_HOME', '').strip()
    if env:
        return env
    return os.path.join(os.path.expanduser('~'), '.dsh')
