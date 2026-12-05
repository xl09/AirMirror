# 抓 AirMirror 主窗口截图，确认嵌入区域里是否有真实画面
# 用 PrintWindow 从窗口自身渲染，不受 RDP 桌面截屏限制
import ctypes
from ctypes import wintypes

u32 = ctypes.windll.user32
g32 = ctypes.windll.gdi32

u32.SetProcessDPIAware()

hwnd = int(__import__("sys").argv[1])
out_path = __import__("sys").argv[2] if len(__import__("sys").argv) > 2 else r"D:\AirMirror\frames\embedded.png"
rect = wintypes.RECT()
u32.GetWindowRect(hwnd, ctypes.byref(rect))
w, h = rect.right - rect.left, rect.bottom - rect.top
print("窗口尺寸:", w, h)

hdc = u32.GetWindowDC(hwnd)
mem = g32.CreateCompatibleDC(hdc)
bmp = g32.CreateCompatibleBitmap(hdc, w, h)
g32.SelectObject(mem, bmp)

# PW_RENDERFULLCONTENT = 0x2，能渲染 DirectComposition / GL 内容
ok = u32.PrintWindow(hwnd, mem, 0x2)
print("PrintWindow:", ok)

# 从 bitmap 里取像素存 PNG
buf = (ctypes.c_ubyte * (w * h * 4))()
class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]

bi = BITMAPINFOHEADER()
bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
bi.biWidth = w
bi.biHeight = -h          # 负号 = 自上而下，省得翻转
bi.biPlanes = 1
bi.biBitCount = 32
bi.biCompression = 0
g32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bi), 0)

try:
    from PIL import Image
    img = Image.frombuffer("RGBA", (w, h), bytes(buf), "raw", "BGRA", 0, 1)
    img.convert("RGB").save(out_path)
    print("已保存", out_path)
except ImportError:
    # 没装 Pillow 就退回 PySide6（venv 里本来就有）
    from PySide6.QtGui import QImage
    img = QImage(bytes(buf), w, h, QImage.Format.Format_ARGB32).rgbSwapped()
    img.save(out_path)
    print("已保存（PySide6）", out_path)
