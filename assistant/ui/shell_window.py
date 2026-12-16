"""Windows 桌面 Owner 和组件原生窗口状态。"""
import ctypes
from ctypes import wintypes
import sys

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QGuiApplication

if sys.platform == "win32":
    from pywintypes import error as NativeError
else:
    NativeError = OSError

GWLP_HWNDPARENT = -8
GWL_EXSTYLE = -20
GW_OWNER = 4
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x80
WS_EX_APPWINDOW = 0x40000
SW_SHOWNOACTIVATE = 4


def _win32():
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        return None
    from win32 import win32gui

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    # 32 位 Windows 的 SetWindowLongPtrW 是头文件宏，没有单独导出的函数。
    name = "SetWindowLongPtrW" if ctypes.sizeof(ctypes.c_void_p) == 8 else "SetWindowLongW"
    setter = getattr(user32, name)
    setter.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
    setter.restype = ctypes.c_ssize_t
    user32.GetShellWindow.restype = wintypes.HWND
    return win32gui, setter, user32.GetShellWindow


def find_desktop_host(gui, get_shell_window) -> int:
    """寻找承载桌面图标的顶层 Explorer 窗口。"""
    hosts = []

    def visit(hwnd, _):
        try:
            if gui.GetClassName(hwnd) in ("WorkerW", "Progman"):
                hosts.append(hwnd)
        except (OSError, NativeError):
            pass  # Explorer 可能在枚举时重建窗口。

    try:
        gui.EnumWindows(visit, None)
        for hwnd in hosts:
            try:
                if gui.FindWindowEx(hwnd, 0, "SHELLDLL_DefView", None):
                    return hwnd
            except (OSError, NativeError):
                continue  # 枚举后某个宿主可能已被 Explorer 销毁。
        # 部分新版 Explorer 把图标宿主嵌在 Progman 内，仍用顶层 Shell 窗口。
        shell = get_shell_window()
        if shell and gui.GetClassName(shell) in ("Progman", "WorkerW"):
            return shell
    except (OSError, NativeError):
        pass
    return 0


def _set_long(setter, hwnd: int, index: int, value: int) -> bool:
    """旧值可以为零，用 GetLastError 区分成功与失败。"""
    ctypes.set_last_error(0)
    return setter(hwnd, index, value) != 0 or ctypes.get_last_error() == 0


def bind_desktop_owner(gui, setter, hwnd: int, owner: int) -> bool:
    """设置顶层窗口 Owner，保留 Qt 的顶层透明窗口与 DPI 上下文。"""
    try:
        if not hwnd or not owner or hwnd == owner or not gui.IsWindow(hwnd) or not gui.IsWindow(owner):
            return False
        style = gui.GetWindowLong(hwnd, GWL_EXSTYLE)
        target = (style | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~WS_EX_APPWINDOW
        if style != target and not _set_long(setter, hwnd, GWL_EXSTYLE, target):
            return False
        return (gui.GetWindow(hwnd, GW_OWNER) == owner
                or _set_long(setter, hwnd, GWLP_HWNDPARENT, owner))
    except (OSError, NativeError):
        return False


class ShellWindow(QObject):
    """显示期间维持 Owner，并无激活地恢复系统最小化的组件。"""

    def __init__(self, window, *, desktop=False):
        super().__init__(window)
        self.window = window
        self.desktop = desktop
        self.owner = 0
        self.api = _win32()
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.ensure)
        if self.api:
            window.visibleChanged.connect(self._visibility)

    def _visibility(self, visible):
        if visible:
            self.ensure()
            self.timer.start()
        else:
            self.timer.stop()

    def ensure(self):
        """重用有效的宿主，Explorer 或 Qt 重建句柄后可重新绑定。"""
        if not self.api or not self.window.isVisible():
            return
        gui, setter, get_shell_window = self.api
        hwnd = int(self.window.winId())
        try:
            if self.desktop:
                if not self.owner or not gui.IsWindow(self.owner):
                    self.owner = find_desktop_host(gui, get_shell_window)
                if self.owner and not bind_desktop_owner(gui, setter, hwnd, self.owner):
                    self.owner = 0
            if gui.IsIconic(hwnd):
                gui.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        except (OSError, NativeError):
            self.owner = 0
