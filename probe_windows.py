# 窗口探测：确认 uxplay 的视频窗口是否已被 SetParent 挂进 AirMirror 主窗口
# 用法：python probe_windows.py
import ctypes
from ctypes import wintypes

u32 = ctypes.windll.user32

EnumWindows = u32.EnumWindows
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
EnumChildWindows = u32.EnumChildWindows


def info(hwnd):
    """取窗口的类名、标题、所属进程、可见性、矩形。"""
    cls = ctypes.create_unicode_buffer(256)
    u32.GetClassNameW(hwnd, cls, 256)
    title = ctypes.create_unicode_buffer(256)
    u32.GetWindowTextW(hwnd, title, 256)
    pid = wintypes.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    rect = wintypes.RECT()
    u32.GetWindowRect(hwnd, ctypes.byref(rect))
    parent = u32.GetParent(hwnd)
    return dict(hwnd=hwnd, cls=cls.value, title=title.value, pid=pid.value,
                visible=bool(u32.IsWindowVisible(hwnd)),
                w=rect.right - rect.left, h=rect.bottom - rect.top, parent=parent)


def walk(hwnd, depth=0, out=None):
    """递归收集子窗口。"""
    out = out if out is not None else []
    buf = []

    def cb(h, _):
        buf.append(h)
        return True

    EnumChildWindows(hwnd, EnumWindowsProc(cb), 0)
    for h in buf:
        out.append((depth, info(h)))
    return out


tops = []
EnumWindows(EnumWindowsProc(lambda h, _: (tops.append(info(h)), True)[1]), 0)

# 找主窗口（title 为 AirMirror 的那个）
main = next((t for t in tops if t["title"] == "AirMirror"), None)
print("主窗口:", main)

# uxplay 进程的顶层窗口
ux = [t for t in tops if "uxplay" in t["cls"].lower() or t["w"] > 200]
print("\n--- 尺寸 >200 的顶层窗口 ---")
for t in ux:
    print(t)

if main:
    print("\n--- 主窗口的子窗口（递归） ---")
    for d, c in walk(main["hwnd"]):
        if c["w"] > 50 or c["h"] > 50:
            print("  " * (d + 1) + f'{c["cls"]:<40} {c["w"]}x{c["h"]} pid={c["pid"]}')
