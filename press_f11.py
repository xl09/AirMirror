# 外部触发 AirMirror 的 F11（全屏切换），并截图验证
# 用法：python press_f11.py <hwnd>
import ctypes, sys, time
from ctypes import wintypes as wt

u32 = ctypes.windll.user32
VK_F11 = 0x7A
KEYEVENTF_KEYUP = 0x0002

hwnd = int(sys.argv[1])

# 先抢前台焦点，快捷键才能生效
u32.ShowWindow(hwnd, 9)            # SW_RESTORE
u32.SetForegroundWindow(hwnd)
time.sleep(0.6)

u32.keybd_event(VK_F11, 0, 0, 0)
time.sleep(0.15)
u32.keybd_event(VK_F11, 0, KEYEVENTF_KEYUP, 0)
time.sleep(1.5)

r = wt.RECT()
u32.GetWindowRect(hwnd, ctypes.byref(r))
print(f"切换后窗口: {r.right-r.left}x{r.bottom-r.top}")
