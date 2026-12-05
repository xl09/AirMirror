# 诊断：找到真正的 AirMirror 主窗口（面积最大的 Qt 窗口），列出它的子窗口与屏幕位置
import ctypes
from ctypes import wintypes as wt

u32 = ctypes.windll.user32
u32.SetProcessDPIAware()
P = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def rect(h):
    r = wt.RECT()
    u32.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


cands = []


def cb(h, _):
    c = ctypes.create_unicode_buffer(64)
    u32.GetClassNameW(h, c, 64)
    t = ctypes.create_unicode_buffer(64)
    u32.GetWindowTextW(h, t, 64)
    if c.value.startswith("Qt") and t.value == "AirMirror":
        cands.append((h, rect(h)))
    return True


u32.EnumWindows(P(cb), 0)
cands.sort(key=lambda x: x[1][2] * x[1][3], reverse=True)
print("候选主窗口:", cands)
main = cands[0][0]
mx, my, mw, mh = cands[0][1]
print("主窗口:", main, f"{mw}x{mh}@({mx},{my})")

kids = []


def cb2(h, _):
    kids.append(h)
    return True


u32.EnumChildWindows(main, P(cb2), 0)
print(f"子窗口 {len(kids)} 个，其中 GL 类：")
for h in kids:
    c = ctypes.create_unicode_buffer(64)
    u32.GetClassNameW(h, c, 64)
    if "GST" in c.value or "GL" in c.value.upper():
        x, y, w, hh = rect(h)
        print(f"  {c.value} {w}x{hh}@({x},{y})  相对主窗口=({x-mx},{y-my}) class={c.value}")

# 顺便量一下 video_box 应该在哪：截图里黑色容器区域
