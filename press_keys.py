# 给 AirMirror 发一个组合键（验证布局切换等快捷键）
# 用法：python press_keys.py <hwnd> ctrl+l
import ctypes, sys, time
from ctypes import wintypes as wt

u32 = ctypes.windll.user32
hwnd = int(sys.argv[1])
combo = (sys.argv[2] if len(sys.argv) > 2 else "ctrl+l").lower()

VK = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "l": 0x4C, "f11": 0x7A, "escape": 0x1B, "esc": 0x1B}
KEYUP = 0x0002

u32.ShowWindow(hwnd, 9)
u32.SetForegroundWindow(hwnd)
time.sleep(0.5)

parts = [p for p in combo.split("+") if p]
for p in parts:                       # 依次按下
    u32.keybd_event(VK[p], 0, 0, 0)
    time.sleep(0.05)
for p in reversed(parts):             # 倒序抬起
    u32.keybd_event(VK[p], 0, KEYUP, 0)
    time.sleep(0.05)

time.sleep(1.5)
r = wt.RECT()
u32.GetWindowRect(hwnd, ctypes.byref(r))
print(f"发送 {combo} 后窗口: {r.right-r.left}x{r.bottom-r.top}")
