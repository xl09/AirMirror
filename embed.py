# -*- coding: utf-8 -*-
"""把 uxplay 的投屏窗口嵌进 AirMirror 自己的界面里。

为什么要这么做：
托盘壳 uxplay-windows.exe 把视频管线写死成 `autovideosink`，`-vs` 参数会被丢弃，
所以没法让它直接渲染到我们的窗口句柄上。它一定会自己弹一个顶层窗口。

唯一可靠的办法是 Win32 的窗口重挂（re-parenting）：
找到 uxplay 进程创建的那个视频窗口，用 SetParent 把它挂成我们容器控件的子窗口，
再去掉标题栏/边框，随容器大小同步 MoveWindow。
视觉上就等于"投屏画面固定显示在 AirMirror 里"。

注意：这一步只影响显示，不影响录制 —— 录制是 GStreamer 在后台把数据写进 mp4 的。
"""

import ctypes
import ctypes.wintypes as wt
from typing import Optional

user32 = ctypes.WinDLL("user32", use_last_error=True)

# Win32 常量
GWL_STYLE = -16
WS_CHILD = 0x40000000
WS_POPUP = 0x80000000
WS_CAPTION = 0x00C00000          # WS_BORDER | WS_DLGFRAME
WS_THICKFRAME = 0x00040000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_SYSMENU = 0x00080000
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SW_HIDE = 0
SW_SHOW = 5

user32.SetParent.argtypes = [wt.HWND, wt.HWND]
user32.SetParent.restype = wt.HWND
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, ctypes.c_uint]
user32.SetWindowPos.restype = wt.BOOL
user32.MoveWindow.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, wt.BOOL]
user32.MoveWindow.restype = wt.BOOL
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.ShowWindow.restype = wt.BOOL
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindow.restype = wt.BOOL
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindowVisible.restype = wt.BOOL
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD

WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def _iter_top_windows():
    """枚举当前进程可见的所有顶层窗口，返回 [(hwnd, rect)]。"""
    found = []

    def _cb(hwnd, _):
        r = wt.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(r)):
            found.append((hwnd, (r.left, r.top, r.right, r.bottom)))
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return found


def _class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _pid_of(hwnd) -> int:
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def find_video_window(pid: int) -> Optional[int]:
    """在指定进程里找"像视频输出"的那个窗口。

    判据：可见、面积足够大（>= 200x200）、且不是托盘/提示类的小窗口。
    glimagesink 建出来的窗口通常就是一个纯粹的画面窗口，没有标题栏子控件。
    """
    best = None
    best_area = 0
    for hwnd, (l, t, r, b) in _iter_top_windows():
        if _pid_of(hwnd) != pid:
            continue
        if not user32.IsWindowVisible(hwnd):
            continue
        w, h = r - l, b - t
        if w < 200 or h < 200:
            continue
        area = w * h
        if area > best_area:
            best, best_area = hwnd, area
    return best


class Embedder:
    """负责把外部窗口挂进 Qt 容器，并在停止时还原。

    用法：
        emb = Embedder(container_widget)
        emb.attach(uxplay_pid)        # 找到视频窗口并挂进来
        emb.fit()                     # 容器尺寸变化时调用
        emb.detach()                  # 停止投屏前调用，把窗口还回桌面
    """

    def __init__(self, container):
        self.container = container      # 任意 QWidget，会被当作宿主
        self.hwnd: Optional[int] = None
        self._src_ratio = 0.0           # 源画面宽高比（来自 uxplay 日志的视频尺寸）
        self._last_size = (0, 0)        # 上次已应用的容器尺寸，用来跳过无意义的 MoveWindow

    # ---------- 基本属性 ----------
    @property
    def embedded(self) -> bool:
        return self.hwnd is not None and bool(user32.IsWindow(self.hwnd))

    def _host(self) -> int:
        """拿容器的原生窗口句柄（Qt 会在需要时创建）。"""
        return int(self.container.winId())

    # ---------- 挂载 ----------
    def attach(self, pid: int, hwnd: int = 0) -> bool:
        """把视频窗口挂进容器。成功返回 True。

        hwnd 给了就直接用（看门狗提前藏起来的窗口，此时它是不可见的，
        所以不能再去按"可见 + 面积"筛选）；没给就自己去进程里找。
        """
        if self.embedded:
            return True
        if not hwnd:
            hwnd = find_video_window(pid)
        if not hwnd:
            return False

        # 记录源窗口比例，后续等比缩放用
        r = wt.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(r)):
            w, h = r.right - r.left, r.bottom - r.top
            self._src_ratio = (w / h) if h else 0.0

        # 看门狗可能在 WinEvent 回调里已经把它收养进来了（这是消除闪屏的关键），
        # 已经挂在正确宿主上就不要再改样式/SetParent 一次
        already = user32.GetParent(hwnd) == self._host()
        if not already:
            # 去掉顶层窗口的装饰，改成子窗口样式，否则挂进来会带标题栏
            style = user32.GetWindowLongW(hwnd, GWL_STYLE)
            style &= ~(WS_POPUP | WS_CAPTION | WS_THICKFRAME | WS_MINIMIZEBOX
                       | WS_MAXIMIZEBOX | WS_SYSMENU)
            style |= WS_CHILD
            user32.SetWindowLongW(hwnd, GWL_STYLE, style)

            if not user32.SetParent(hwnd, self._host()):
                return False

        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)
        user32.ShowWindow(hwnd, SW_SHOW)
        self.hwnd = hwnd
        self._last_size = (0, 0)    # 换了窗口，尺寸记录要作废，保证这次一定铺一次
        self.fit()
        return True

    def set_source(self, width: int, height: int) -> None:
        """记录视频源真实分辨率（来自 uxplay 日志），用于判断画面是横还是竖。"""
        if width > 0 and height > 0:
            self._src_ratio = width / height

    @property
    def source_is_portrait(self) -> bool:
        """当前画面是不是竖的（手机竖着拿）。"""
        return 0 < self._src_ratio < 1.0

    # ---------- 尺寸同步 ----------
    def fit(self) -> None:
        """把视频窗口铺满整个容器。

        回到"只保留全屏/清理连接"的那一版行为：窗口尺寸始终等于容器尺寸，
        画面由 GStreamer 的渲染器负责缩放。窗口内外保持一致，
        进全屏时画面自然跟着铺满窗口，退出时跟着缩回中栏。
        """
        if not self.embedded:
            return
        cw = max(1, self.container.width())
        ch = max(1, self.container.height())
        # 布局还没算完时容器可能只有几像素，此时绝不能去改窗口尺寸，
        # 否则会把视频窗口压成 0x0，GStreamer 之后就不再渲染（表现为黑屏）。
        if cw < 32 or ch < 32:
            return
        # 关键：这里比的是**视频窗口此刻的真实尺寸**，而不是"上次我们设的尺寸"。
        # 原因：glimagesink 收到新视频流时会自己把窗口改成视频原生分辨率
        # （手机竖屏就是 498x1080），如果我们只拿 "_last_size" 做去重，
        # 就会以为"已经铺好了"而跳过，结果视频窗口比容器高一大截，
        # 多出来的部分被父窗口裁掉 —— 表现就是"画面下面少了一截"。
        r = wt.RECT()
        if user32.GetWindowRect(self.hwnd, ctypes.byref(r)):
            real_w, real_h = r.right - r.left, r.bottom - r.top
            if abs(real_w - cw) <= 1 and abs(real_h - ch) <= 1:
                self._last_size = (cw, ch)
                return
        user32.MoveWindow(self.hwnd, 0, 0, cw, ch, True)
        self._last_size = (cw, ch)

    # ---------- 还原 ----------
    def detach(self) -> None:
        """把窗口还给桌面，避免宿主控件销毁时连带把视频窗口一起干掉。"""
        if self.hwnd and user32.IsWindow(self.hwnd):
            # cover 模式下窗口被放大并裁切过，还原前先把区域恢复正常
            user32.SetWindowRgn(self.hwnd, None, True)
            style = user32.GetWindowLongW(self.hwnd, GWL_STYLE)
            style &= ~WS_CHILD
            style |= WS_POPUP
            user32.SetWindowLongW(self.hwnd, GWL_STYLE, style)
            user32.SetParent(self.hwnd, 0)
        self.hwnd = None
        self._last_size = (0, 0)


def force_show(hwnd: int) -> None:
    """把被提前藏起来的窗口重新显示出来（收尾兜底用）。"""
    if hwnd and user32.IsWindow(hwnd):
        user32.ShowWindow(hwnd, 5)      # SW_SHOW

