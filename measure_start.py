# -*- coding: utf-8 -*-
"""启动耗时测量：从拉起 exe 到主窗口真正出现，以及 uxplay 内核进程起来的时间。

用法：python measure_start.py [次数]
只做测量，不改任何东西。
"""
import ctypes
import subprocess
import sys
import time

user32 = ctypes.windll.user32
EXE = r"D:\AirMirror\dist\AirMirror\AirMirror.exe"


def kill_all():
    for name in ("AirMirror.exe", "uxplay-windows.exe", "uxplay-bluetooth-beacon.exe"):
        subprocess.run(["taskkill", "/F", "/IM", name],
                       capture_output=True, creationflags=0x08000000)


def proc_exists(name):
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq " + name],
                         capture_output=True, text=True,
                         encoding="mbcs", errors="ignore",
                         creationflags=0x08000000)
    return name.lower() in (out.stdout or "").lower()


def wait_window(timeout=40.0):
    """轮询看窗口出现（类名 Qt*、标题 AirMirror、宽 > 500）。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        hwnd = user32.FindWindowW(None, "AirMirror")
        if hwnd:
            user32.GetWindowRect(hwnd, ctypes.byref(ctypes.create_string_buffer(16)))
            return time.time() - t0
        time.sleep(0.02)
    return None


def run_once(tag):
    kill_all()
    time.sleep(0.8)
    t0 = time.time()
    p = subprocess.Popen([EXE], cwd=r"D:\AirMirror\dist\AirMirror")
    win = wait_window()
    t_win = time.time() - t0
    # 等 uxplay 壳起来（它才是"手机能不能搜到"的关键）
    t_ux = None
    while time.time() - t0 < 40:
        if proc_exists("uxplay-windows.exe"):
            t_ux = time.time() - t0
            break
        time.sleep(0.15)
    print("[%s] 主窗口 %.2fs  uxplay进程 %s" %
          (tag, t_win if win is not None else -1,
           ("%.2fs" % t_ux) if t_ux else "超时"))
    subprocess.run(["taskkill", "/F", "/PID", str(p.pid)],
                   capture_output=True, creationflags=0x08000000)
    time.sleep(0.5)


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    for i in range(n):
        run_once("第%d次" % (i + 1))
