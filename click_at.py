# 在 AirMirror 窗口的客户端坐标上模拟一次鼠标点击（用来验证 UI 交互）
# 用法：python click_at.py <hwnd> <x> <y>
import ctypes, sys, time
from ctypes import wintypes as wt

u32 = ctypes.windll.user32
hwnd, x, y = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])

pt = wt.POINT(x, y)
u32.ClientToScreen(hwnd, ctypes.byref(pt))
print(f"点击屏幕坐标 {pt.x},{pt.y}")

u32.SetForegroundWindow(hwnd)
time.sleep(0.3)
u32.SetCursorPos(pt.x, pt.y)
time.sleep(0.2)
u32.mouse_event(0x0002, 0, 0, 0, 0)   # 左键按下
time.sleep(0.06)
u32.mouse_event(0x0004, 0, 0, 0, 0)   # 左键抬起
time.sleep(1.2)
