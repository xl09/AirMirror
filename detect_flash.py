# -*- coding: utf-8 -*-
"""检测启动/退出 AirMirror 过程中是否闪出过控制台黑框。

做法：每 40ms 枚举一次顶层窗口，只要出现了一个"可见的 ConsoleWindowClass 窗口"，
就记一笔（附时间戳和标题）。这样不用靠肉眼盯着屏幕，也能证明黑框到底还在不在。
"""
import ctypes
import sys
import time
from ctypes import wintypes as wt

user32 = ctypes.windll.user32
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def console_windows() -> dict:
    """返回当前所有可见的控制台窗口 {hwnd: 标题}。"""
    found = {}

    def cb(hwnd, _):
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if cls.value.startswith("ConsoleWindowClass") or cls.value == "CASCADIA_HOSTING_WINDOW_CLASS":
            if user32.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(512)
                user32.GetWindowTextW(hwnd, buf, 512)
                found[hwnd] = buf.value
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return found


def main() -> None:
    base = set(console_windows())
    print(f"基线控制台窗口 {len(base)} 个", flush=True)
    args = sys.argv[1:]
    if args and args[0] == "watch":
        seconds = float(args[1]) if len(args) > 1 else 30.0
        hits = []
        t0 = time.time()
        while time.time() - t0 < seconds:
            for hwnd, title in console_windows().items():
                if hwnd not in base:
                    stamp = round(time.time() - t0, 2)
                    hits.append((stamp, hwnd, title))
                    base.add(hwnd)          # 同一个窗口只记一次
            time.sleep(0.04)
        if hits:
            print("!! 检测到控制台黑框：")
            for s, h, t in hits:
                print(f"   +{s}s hwnd={h} 标题={t!r}")
        else:
            print("没有检测到任何新的控制台窗口")


if __name__ == "__main__":
    main()
