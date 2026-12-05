"""抢在 uxplay 的视频窗口显示到桌面之前，把它藏起来交给 Embedder。

为什么要这个：
uxplay 一开始推流就会新建一个独立的顶层窗口（类名 GSTGL / GST 开头），
它先按默认大小显示在桌面上，我们的定时器要等下一轮（原本 1 秒）才把它
SetParent 挂进容器——所以用户会看到"画面在桌面上闪一下，然后才进容器"。

这里用 WinEvent hook 监听 EVENT_OBJECT_SHOW（任何窗口显示时触发），
一发现是 GStreamer 的画面窗口就立刻 SW_HIDE，并记进待嵌入队列；
主线程的定时器下一拍（150ms 内）直接拿这个句柄去嵌入，几乎看不到闪。
"""
import ctypes
import time
from ctypes import wintypes as wt
from pathlib import Path

user32 = ctypes.windll.user32

EVENT_OBJECT_CREATE = 0x8000       # 窗口被创建（此时还没显示，最理想的拦截点）
EVENT_OBJECT_SHOW = 0x8002          # 窗口被显示
WINEVENT_OUTOFCONTEXT = 0x0000      # 回调走调用方线程的消息循环
WINEVENT_SKIPOWNPROCESS = 0x0002    # 不理会本进程自己的窗口
OBJID_WINDOW = 0                    # 只关心"窗口本身"的事件，不要子对象/光标之类

# 诊断日志：记录每个被 hook 命中的窗口和时刻，方便对比"闪"到底发生在哪一步
# 路径跟着程序走（打包成 exe 后写 exe 同级目录，别写死 D:\AirMirror）
try:
    from config import app_dir as _app_dir
    LOG_PATH = str(Path(_app_dir()) / "hook.log")
except Exception:                 # 单独引用本模块做实验时不至于崩
    LOG_PATH = str(Path(__file__).resolve().parent / "hook.log")


def _log(msg: str) -> None:
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')}.{int(time.time() * 1000) % 1000:03d} {msg}\n")
    except Exception:
        pass


# 回调函数类型（Win32 的 WINEVENTPROC）
WINEVENTPROC = ctypes.WINFUNCTYPE(
    None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD
)


class VideoWindowWatcher:
    """全局监听新出现的 GStreamer 画面窗口，先藏后交。"""

    # 从 embed.py 复用的样式位（这里内联一份，避免循环导入）
    GWL_STYLE = -16
    WS_CHILD = 0x40000000
    WS_POPUP = 0x80000000
    WS_CAPTION = 0x00C00000
    WS_THICKFRAME = 0x00040000
    WS_MINIMIZEBOX = 0x00020000
    WS_MAXIMIZEBOX = 0x00010000
    WS_SYSMENU = 0x00080000

    def __init__(self):
        self._pending = []                                  # [(hwnd, pid)] 待嵌入
        self._hook = None
        self._host = 0                                      # 画面容器的 HWND（提前存好，回调里直接用）
        # 回调对象必须自己持有引用，否则 Python 侧回收后 Win32 回调会打到野指针上
        self._proc = WINEVENTPROC(self._on_win_event)

    def set_host(self, hwnd: int) -> None:
        """把画面容器的窗口句柄交给看门狗，回调里就能当场把窗口收养进来。"""
        self._host = int(hwnd or 0)

    # ---------- 内部回调 ----------
    def _on_win_event(self, hook, event, hwnd, id_object, id_child, thread, t):
        """收到"窗口被创建/被显示"的通知：如果是 GStreamer 画面窗口就立即藏起来并收养。"""
        try:
            if id_object != OBJID_WINDOW or not hwnd:
                return
            # 只认 GStreamer 的窗口类名
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls, 64)
            if not cls.value.startswith("GST"):
                return
            parent = user32.GetParent(hwnd)
            # 已经被我们收养过的窗口，后续再收到 SHOW 通知不用重复处理
            if parent and parent == self._host:
                return
            # 已经有别的父窗口说明不是我们要管的窗口
            if parent:
                return
            tag = "CREATE" if event == EVENT_OBJECT_CREATE else "SHOW"
            r = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            _log(f"[{tag}] hwnd={hwnd} class={cls.value} "
                 f"rect={r.right - r.left}x{r.bottom - r.top}@{r.left},{r.top} "
                 f"visible={bool(user32.IsWindowVisible(hwnd))} host={self._host}")
            # 只隐藏，**不在这里 SetParent**。
            # 实测过：在窗口刚创建时就把它挂成子窗口，GStreamer 的 GL 上下文拿不到
            # 正常的顶层表面，结果是"挂上了但画面全黑"。所以收养动作交给主线程
            # 的 20ms 高频扫描（fast_tick）来做，那时窗口已经完成初始化。
            user32.ShowWindow(hwnd, 0)                      # SW_HIDE
            pid = wt.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            item = (hwnd, pid.value)
            if item not in self._pending:
                self._pending.append(item)
        except Exception:
            # 回调里绝不能抛异常出去，否则会影响系统的事件分发
            pass

    # ---------- 生命周期 ----------
    def start(self):
        """开始监听（在注册线程的消息循环里回调，所以在 Qt 主线程调用即可）。"""
        if self._hook:
            return
        self._hook = user32.SetWinEventHook(
            EVENT_OBJECT_CREATE, EVENT_OBJECT_SHOW, 0, self._proc, 0, 0,
            WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
        )
        _log(f"hook 注册结果={self._hook}")

    def stop(self):
        if self._hook:
            user32.UnhookWinEvent(self._hook)
            self._hook = None
        self.restore_all()

    # ---------- 取用 ----------
    def take(self, pid: int = 0):
        """取走一个待嵌入窗口；给了 pid 就只取属于这个进程的。取不到返回 0。"""
        for i, (hwnd, wpid) in enumerate(self._pending):
            if pid and wpid != pid:
                continue
            del self._pending[i]
            if user32.IsWindow(hwnd):
                return hwnd
        return 0

    def restore_all(self):
        """把还没嵌入就被藏起来的窗口重新显示出来（收尾兜底，避免窗口"消失不见"）。"""
        for hwnd, _pid in self._pending:
            if user32.IsWindow(hwnd):
                user32.ShowWindow(hwnd, 5)                  # SW_SHOW
        self._pending.clear()
