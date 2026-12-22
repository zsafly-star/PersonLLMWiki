"""原生窗口壳管理（Win32 子类化 + 原生标题栏回归）。

从 desktop.pyw 抽出：用一个 WindowChrome 类承载窗口状态与消息/几何逻辑，
替换原先分散在 main() 里的 9 个单元素列表共享状态。模块级只声明 Win32
常量/结构/API（无副作用），pywebview 仅在 _set_webview_visible 内按需
import（无模块级硬依赖）。纯几何逻辑仍在 window_geometry.py。

v1.6.0 P5：回归原生标题栏——frameless=False 直接保留系统标题栏/系统菜单/
贴靠/最大化动画/边缘缩放，不再抹边框、不再自绘顶栏与 JS 拖动。
本模块收敛剩余的 Win32 职责：句柄查找、图标、圆角、几何恢复、托盘恢复、
最小化白屏防护（WM_SIZE 子类化），避免继续摊在 desktop.pyw 里牵一发动全身。
"""

import ctypes
import ctypes.wintypes
import os
import time

from common.window_geometry import validate_restore_bounds

# ── 诊断日志（与原 desktop.pyw 的 _dbg 同路径/同行为）─────────────────
_DEBUG_LOG = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'desktop_debug.log',
)
# 窗口壳调试开关：默认静默，设置 PERSONLLMWIKI_DEBUG_WINDOW=1 时输出
# 高频消息（WebView2 Visible 切换）与诊断信息。
_DEBUG = os.environ.get('PERSONLLMWIKI_DEBUG_WINDOW') == '1'


def _dbg(msg, force=False):
    """写诊断日志。默认静默；force=True（如切换失败）始终输出。"""
    if not (_DEBUG or force):
        return
    try:
        with open(_DEBUG_LOG, 'a', encoding='utf-8') as f:
            f.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg))
    except Exception:
        pass
    print(msg, flush=True)


# ── Win32 常量 ──────────────────────────────────────────────────────
WM_CLOSE = 0x0010
WM_SETICON = 0x0080
WM_SIZE = 0x0005
WM_APP_RESTORE = 0x8001  # WM_APP+1：托盘恢复（pystray 线程 → PostMessage → UI 线程处理）
WM_APP_HIDE = 0x8002     # WM_APP+2：关闭到托盘（closing 事件 → PostMessage → 关闭流程结束后隐藏）
GWL_WNDPROC = -4
SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_MAXIMIZE = 3
SW_SHOWMAXIMIZED = 3  # SetWindowPlacement.showCmd 用名（值同 SW_MAXIMIZE）
SW_RESTORE = 9
ICON_SMALL = 0
ICON_BIG = 1
SPI_GETWORKAREA = 0x0030
MONITOR_DEFAULTTONEAREST = 2
MONITOR_DEFAULTTOPRIMARY = 1
SM_XVIRTUALSCREEN = 76   # 虚拟屏幕（所有显示器包围盒）左上角 X
SM_YVIRTUALSCREEN = 77   # 虚拟屏幕左上角 Y
SM_CXVIRTUALSCREEN = 78  # 虚拟屏幕宽度
SM_CYVIRTUALSCREEN = 79  # 虚拟屏幕高度
WINDOW_TITLE = 'PersonLLMWiki'  # 原生窗口标题：desktop.pyw 创建窗口 / FindWindow 查找句柄共用


# ── ctypes 结构 ─────────────────────────────────────────────────────
class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ('cbSize', ctypes.wintypes.DWORD),
        ('rcMonitor', ctypes.wintypes.RECT),
        ('rcWork', ctypes.wintypes.RECT),
        ('dwFlags', ctypes.wintypes.DWORD),
    ]


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ('length', ctypes.wintypes.UINT),
        ('flags', ctypes.wintypes.UINT),
        ('showCmd', ctypes.wintypes.UINT),
        ('ptMinPosition', ctypes.wintypes.POINT),
        ('ptMaxPosition', ctypes.wintypes.POINT),
        ('rcNormalPosition', ctypes.wintypes.RECT),
    ]


# ── Win32 API ───────────────────────────────────────────────────────
user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi

WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_longlong,          # LRESULT
    ctypes.c_void_p,            # HWND
    ctypes.c_uint,              # UINT msg
    ctypes.c_ulonglong,         # WPARAM (UINT_PTR on 64-bit)
    ctypes.c_longlong,          # LPARAM (LONG_PTR on 64-bit)
)

# 确保 64 位兼容：显式声明常用 Win32 API 的参数/返回类型
user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
user32.FindWindowW.restype = ctypes.c_void_p
user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                               ctypes.c_int, ctypes.c_int, ctypes.c_uint]
user32.LoadImageW.restype = ctypes.c_void_p
user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_ulonglong, ctypes.c_void_p]
user32.SendMessageW.restype = ctypes.c_longlong
user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.ShowWindow.restype = ctypes.c_bool
user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
user32.SetForegroundWindow.restype = ctypes.c_bool
user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_ulonglong, ctypes.c_longlong]
user32.PostMessageW.restype = ctypes.c_bool
user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.wintypes.RECT)]
user32.GetWindowRect.restype = ctypes.c_bool
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, WNDPROC]
user32.SetWindowLongPtrW.restype = ctypes.c_void_p
user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_void_p
user32.CallWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_ulonglong, ctypes.c_longlong]
user32.CallWindowProcW.restype = ctypes.c_longlong
user32.IsZoomed.argtypes = [ctypes.c_void_p]
user32.IsZoomed.restype = ctypes.c_bool
user32.GetWindowPlacement.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
user32.GetWindowPlacement.restype = ctypes.c_bool
user32.SetWindowPlacement.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
user32.SetWindowPlacement.restype = ctypes.c_bool
user32.MonitorFromPoint.argtypes = [ctypes.wintypes.POINT, ctypes.c_uint]
user32.MonitorFromPoint.restype = ctypes.c_void_p
user32.SystemParametersInfoW.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
user32.SystemParametersInfoW.restype = ctypes.c_bool
user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = ctypes.c_bool
user32.MonitorFromRect.argtypes = [ctypes.POINTER(ctypes.wintypes.RECT), ctypes.c_uint]
user32.MonitorFromRect.restype = ctypes.c_void_p

dwmapi.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long


# ── 应用主窗口查找 ────────────────────────────────────────────────
def _is_app_window(hwnd):
    """是否为 pywebview/WinForms 创建的应用主窗口（类名 + 标题双重判定）。

    只用标题不够：Win11 任务栏会为每个运行中的应用创建同名
    `Windows.Internal.Shell.TabProxyWindow`（属于 explorer.exe），
    `FindWindowW(None, 'PersonLLMWiki')` 会先命中它——隐藏/关闭/几何操作就全
    打在系统代理窗口上（1.4.2.005 实测：找到 10422882 是 TabProxyWindow（pid
    2216），真实窗口是 2951678 / WindowsForms10.Window.8...）。
    """
    cls_buf = ctypes.create_unicode_buffer(256)
    if not user32.GetClassNameW(hwnd, cls_buf, 256):
        return False
    if not cls_buf.value.startswith('WindowsForms10.Window'):
        return False
    title_buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, title_buf, 256)
    return title_buf.value == WINDOW_TITLE


def find_app_window():
    """查找本机运行中的应用主窗口句柄；找不到返回 None。

    用于「第二次启动激活已有实例」与 install() 的兜底，不依赖
    FindWindowW（会被 Win11 TabProxyWindow 截胡）。
    """
    found = []

    def _cb(hwnd, _lparam):
        if _is_app_window(hwnd):
            found.append(hwnd)
        return True

    callback = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)(_cb)
    user32.EnumWindows(callback, 0)
    return found[0] if found else None


class WindowChrome:
    """承载原生窗口壳的全部状态与消息/几何逻辑。

    状态（原 9 个单元素列表）收敛为实例属性；desktop.pyw 只负责装配
    （Flask/托盘/单实例/首次启动/MCP）并把 pywebview Window 注入进来。
    """

    def __init__(self):
        self.hwnd = None                     # 应用主窗口句柄（pywebview 视图优先，枚举兜底）
        self.allow_close = False             # closing 事件里是否真正关闭（否则隐藏到托盘）
        self.was_minimized = False           # 是否处于最小化（WM_SIZE 跟踪，区分「从最小化恢复」与普通 resize）
        self.pywebview_window = None         # pywebview Window（用于切换 WebView2 Visible / maximize / minimize）
        self._wndproc_callback = None        # WNDPROC 回调引用（防 GC）
        self._original_wndproc = None        # 子类化前原始 WndProc（CallWindowProcW 链回 WinForms）

    # ── 对外（desktop.pyw / 托盘 / JS 桥调用）────────────────────────

    def _resolve_hwnd(self, window):
        """解析应用主窗口句柄：优先 pywebview 视图（WinForms Form），枚举兜底。

        pywebview 的 BrowserView 就是 WinForms Form 本身，取它的 Handle 最准确；
        枚举走 _is_app_window（类名 WindowsForms10.Window + 标题），避免 Win11
        TabProxyWindow 同名截胡。
        """
        try:
            from webview.platforms import winforms as _wf
            bv = _wf.BrowserView.instances.get(window.uid) if window is not None else None
            if bv is not None:
                handle = int(bv.Handle.ToInt64())
                if handle:
                    return handle
        except Exception as e:
            _dbg(f"[Desktop] _resolve_hwnd: pywebview 句柄不可用 {e}", force=True)
        return find_app_window()

    def install(self, window, icon_path, restore_bounds, restore_maximized):
        """找句柄 → 设图标 → 子类化父窗口 → 圆角 → show → 几何恢复。

        R2 兜底：整体包 try/finally —— 任何一步抛异常或找不到句柄提前 return
        都不能跳过 window.show()，否则 hidden 创建的窗口永不显示、托盘也救不回来。
        """
        try:
            print("[Desktop] _install_hook: 开始查找窗口...", flush=True)
            for i in range(15):
                self.hwnd = self._resolve_hwnd(window)
                if self.hwnd:
                    print(f"[Desktop] _install_hook: 找到窗口句柄 {self.hwnd} (第{i + 1}次尝试)", flush=True)
                    break
                time.sleep(0.2)
            if not self.hwnd:
                print("[Desktop] 警告: 未找到窗口句柄", flush=True)
                return

            # 设置标题栏/任务栏图标
            if icon_path:
                hicon = user32.LoadImageW(
                    None, icon_path, 1, 0, 0, 0x0010 | 0x0040
                )
                if hicon:
                    user32.SendMessageW(self.hwnd, WM_SETICON, ICON_SMALL, hicon)
                    user32.SendMessageW(self.hwnd, WM_SETICON, ICON_BIG, hicon)

            # 子类化父窗口（托盘恢复 WM_APP_RESTORE / 最小化白屏 WM_SIZE）
            self._wndproc_callback = WNDPROC(self._wndproc)
            self._original_wndproc = user32.SetWindowLongPtrW(
                self.hwnd, GWL_WNDPROC, self._wndproc_callback
            )
            print("[Desktop] 父窗口子类化完成", flush=True)

            # Win11 圆角（DWMWA_WINDOW_CORNER_PREFERENCE=33，DWMWCP_ROUND=2）
            _corner = ctypes.c_int(2)
            try:
                dwmapi.DwmSetWindowAttribute(self.hwnd, 33, ctypes.byref(_corner), 4)
            except Exception as e:
                print(f"[Desktop] 设置圆角失败: {e}")
        finally:
            # hidden 创建 → 样式集/图标就绪后再显示，保证几何恢复先于首次显示
            try:
                window.show()
            except Exception as e:
                print(f"[Desktop] 显示窗口失败: {e}")

        # 几何恢复在 window.show() 之后统一走 _apply_normal_placement
        if not self.hwnd:
            return
        if restore_bounds:
            self._apply_normal_placement(
                restore_bounds,
                SW_SHOWMAXIMIZED if restore_maximized else SW_SHOWNORMAL,
            )
        elif restore_maximized:
            user32.ShowWindow(self.hwnd, SW_MAXIMIZE)

    def restore_window(self):
        """托盘回调：恢复并聚焦窗口。

        pystray 回调在自己线程，不能直接操作 WinForms 控件；PostMessage 到
        UI 线程（WndProc）处理：SW_HIDE 期间 WebView2 controller 已被挂起，
        恢复后 resume 是异步的且偶发不触发重绘 → 白屏（需等待甚至再
        点一次）。恢复时显式翻转 WebView2 可见性，强制 controller resume +
        重绘（等价于用户观察到的"第二次打开就好了"，自动完成）。
        """
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_APP_RESTORE, 0, 0)

    def hide_to_tray(self):
        """关闭到托盘：投递 WM_APP_HIDE，等 closing 事件走完再由 UI 线程隐藏。

        不能在 FormClosing 回调里直接 ShowWindow(SW_HIDE)：WinForms 取消关闭后
        会把窗口重新显示（它记录的 Visible 仍是 true），表现为「点 ✕ 没反应、
        页面还在」——1.4.2.004 实测：日志连续 6 次 ShowWindow(SW_HIDE) 成功、窗口
        却一直留在屏幕上。投递消息让隐藏发生在关闭流程之后；隐藏走 WinForms
        Form.Hide（同步 Visible 状态），失败再兜底 ShowWindow。
        """
        if not self.hwnd:
            _dbg("[Desktop] hide_to_tray: hwnd 为空，无法隐藏", force=True)
            return
        user32.PostMessageW(self.hwnd, WM_APP_HIDE, 0, 0)
        _dbg("[Desktop] hide_to_tray: 已投递 WM_APP_HIDE", force=True)

    def request_close(self):
        """真正退出：放行 closing 并投递关闭消息（不再隐藏到托盘）。"""
        self.allow_close = True
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def close(self):
        # 走 closing 事件：非退出态隐藏到托盘，与系统 ✕ 语义一致
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def _hide_impl(self):
        """UI 线程真正隐藏窗口（WM_APP_HIDE 处理）。

        优先 Form.Hide()：WinForms 同步更新 Visible 状态，避免「原生已隐藏、
        Form 仍认为可见」导致下一次布局/激活把窗口重新显示。
        """
        t0 = time.time()
        try:
            from webview.platforms import winforms as _wf
            w = self.pywebview_window
            bv = _wf.BrowserView.instances.get(w.uid) if w is not None else None
            if bv is not None:
                bv.Hide()
                _dbg(f"[Desktop] hide_to_tray: Form.Hide 完成 {time.time() - t0:.3f}s", force=True)
                return
            _dbg("[Desktop] hide_to_tray: 无 BrowserView，回退 ShowWindow", force=True)
        except Exception as e:
            _dbg(f"[Desktop] hide_to_tray: Form.Hide 失败 {e}，回退 ShowWindow", force=True)
        user32.ShowWindow(self.hwnd, SW_HIDE)

    def _show_impl(self):
        """UI 线程恢复窗口（WM_APP_RESTORE 处理）。

        与 _hide_impl 对称：优先 Form.Show()（同步 Visible），再翻转 WebView2
        可见性强制重绘；无 pywebview 视图时兜底原生 ShowWindow。
        """
        try:
            from webview.platforms import winforms as _wf
            w = self.pywebview_window
            bv = _wf.BrowserView.instances.get(w.uid) if w is not None else None
            if bv is not None:
                bv.Show()
                bv.Activate()
                self._set_webview_visible(False)
                self._set_webview_visible(True)
                return
        except Exception as e:
            _dbg(f"[Desktop] restore_window: Form.Show 失败 {e}，回退 ShowWindow", force=True)
        if self.hwnd:
            user32.ShowWindow(self.hwnd, SW_RESTORE)
            user32.SetForegroundWindow(self.hwnd)
            self._set_webview_visible(False)
            self._set_webview_visible(True)

    def save_state(self):
        """返回当前窗口状态 (bounds, maximized)，由调用方落盘。

        最大化状态由系统维护（IsZoomed）；bounds：普通态读 GetWindowRect，
        最大化态读 rcNormalPosition（回归原生标题栏后 SetWindowPlacement 不再
        放大帧边距，rcNormalPosition 即意图矩形真源）。关闭到托盘不在此路径。
        """
        maximized = bool(self.hwnd and user32.IsZoomed(self.hwnd))
        bounds = None
        if maximized:
            wp = WINDOWPLACEMENT()
            wp.length = ctypes.sizeof(WINDOWPLACEMENT)
            if user32.GetWindowPlacement(self.hwnd, ctypes.byref(wp)):
                rc = wp.rcNormalPosition
                ox, oy = self._primary_work_area_origin()
                bounds = (rc.left + ox, rc.top + oy,
                          rc.right + ox, rc.bottom + oy)
        elif self.hwnd:
            r = ctypes.wintypes.RECT()
            if user32.GetWindowRect(self.hwnd, ctypes.byref(r)):
                bounds = (r.left, r.top, r.right, r.bottom)
        if bounds:
            bounds = self._validate_window_bounds(bounds)
        return (bounds, maximized)

    def compute_initial_geometry(self, saved_bounds, saved_maximized):
        """计算 create_window 用的初始几何（多显示器/DPI 容错）。

        返回 (x, y, w, h, validated_bounds)：x/y 为 None 表示由系统居中；
        validated_bounds 供 install 阶段 SetWindowPlacement 精确恢复。
        """
        validated = self._validate_window_bounds(saved_bounds)
        if saved_maximized:
            # 最大化：直接用目标显示器 workarea 创建，避免「先小后大」的可见跳变
            work = self._get_work_area_for_bounds(validated or saved_bounds)
            if work:
                return (work[0], work[1], work[2] - work[0], work[3] - work[1], validated)
            return (None, None, 1280, 800, validated)
        if validated:
            return (validated[0], validated[1],
                    max(validated[2] - validated[0], 1024),
                    max(validated[3] - validated[1], 600),
                    validated)
        return (None, None, 1280, 800, validated)

    # ── 消息处理 ────────────────────────────────────────────────────

    def _set_webview_visible(self, visible):
        """切换 WebView2 控件可见性（WinForms Visible），强制恢复重绘。

        窗口最小化时 WebView2 子窗口不自动收窗口消息，恢复后不重绘 → 白屏。
        .NET WinForms 后端不暴露 CoreWebView2Controller.IsVisible，改用控件
        自身 Visible：最小化置 False、恢复置 True，WebView2 内部据 Visible 变化
        同步底层 controller 可见性并触发重绘。
        """
        try:
            from webview.platforms import winforms as _wf
            w = self.pywebview_window
            if not w:
                _dbg("[Desktop] WebView2 Visible: 无 pywebview window")
                return
            bv = _wf.BrowserView.instances.get(w.uid)
            if not bv:
                _dbg("[Desktop] WebView2 Visible: 无 BrowserView")
                return
            wv = getattr(bv, 'webview', None)
            if wv is None:
                _dbg("[Desktop] WebView2 Visible: 无 webview 控件")
                return
            before = wv.Visible
            wv.Visible = bool(visible)
            _dbg(f"[Desktop] WebView2 Visible: {before} -> {bool(visible)}")
        except Exception as e:
            _dbg(f"[Desktop] 切换 WebView2 Visible 失败: {e}", force=True)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        """父窗口子类化消息处理。

        只处理逃不掉的原生消息：WM_APP_RESTORE（托盘恢复）、WM_APP_HIDE（关闭到
        托盘）、WM_SIZE（最小化白屏重绘）。WM_CLOSE 仍走 window.events.closing
        （should_lock=True，UI 线程同步回调）；关闭到托盘的隐藏由 closing 回调投递
        WM_APP_HIDE 完成，避免在 FormClosing 里直接 ShowWindow 被 WinForms 回滚。
        """
        if msg == WM_APP_RESTORE:
            # UI 线程：恢复窗口 + 强制 WebView2 唤醒（见 restore_window 注释）
            self._show_impl()
            return 0
        if msg == WM_APP_HIDE:
            # UI 线程：关闭流程已结束，这时隐藏不会再被回滚
            self._hide_impl()
            return 0
        if msg == WM_SIZE:
            if wparam == 1:  # SIZE_MINIMIZED
                self.was_minimized = True
                self._set_webview_visible(False)
            elif wparam in (0, 2) and self.was_minimized:  # SIZE_RESTORED / SIZE_MAXIMIZED
                self.was_minimized = False
                self._set_webview_visible(True)
            # 不 return：WM_SIZE 必须继续交给 WinForms 更新内部状态
        return user32.CallWindowProcW(
            self._original_wndproc, hwnd, msg, wparam, lparam
        )

    # ── 几何辅助 ────────────────────────────────────────────────────

    def _primary_work_area_origin(self):
        """主显示器 workarea 左上角（rcNormalPosition 的 workspace 坐标原点）。"""
        pt = ctypes.wintypes.POINT(0, 0)
        monitor = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTOPRIMARY)
        if monitor:
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(monitor, ctypes.byref(mi)):
                return (mi.rcWork.left, mi.rcWork.top)
        return (0, 0)

    def _apply_normal_placement(self, bounds, show_cmd):
        """把 bounds 设为窗口正常矩形 + showCmd。返回是否成功。"""
        hwnd = self.hwnd
        if not hwnd or not bounds:
            return False
        ox, oy = self._primary_work_area_origin()
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        wp.showCmd = show_cmd
        wp.rcNormalPosition.left = bounds[0] - ox
        wp.rcNormalPosition.top = bounds[1] - oy
        wp.rcNormalPosition.right = bounds[2] - ox
        wp.rcNormalPosition.bottom = bounds[3] - oy
        return bool(user32.SetWindowPlacement(hwnd, ctypes.byref(wp)))

    def _get_work_area_for_bounds(self, bounds):
        """返回指定 bounds 所在显示器的 workarea（窗口未创建前可用）。"""
        monitor = None
        if bounds:
            r = ctypes.wintypes.RECT(bounds[0], bounds[1], bounds[2], bounds[3])
            monitor = user32.MonitorFromRect(ctypes.byref(r), MONITOR_DEFAULTTONEAREST)
        if monitor:
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(monitor, ctypes.byref(mi)):
                return (mi.rcWork.left, mi.rcWork.top, mi.rcWork.right, mi.rcWork.bottom)
        rect = ctypes.wintypes.RECT()
        if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            return (rect.left, rect.top, rect.right, rect.bottom)
        return None

    def _validate_window_bounds(self, bounds):
        """校验保存的窗口 bounds 是否仍落在虚拟屏幕内（多显示器/DPI 容错）。"""
        if not bounds:
            return None
        vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
        vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        return validate_restore_bounds(
            bounds, vx=vx, vy=vy, vx2=vx + vw, vy2=vy + vh,
        )
