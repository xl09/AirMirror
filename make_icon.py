# -*- coding: utf-8 -*-
"""生成 exe 用的图标 app.ico（用和程序里同一套画法，避免两处图标不一致）。

PyInstaller 的 --icon 只认 .ico，所以这里把 QPixmap 存成 png 再用 Pillow 合成多尺寸 ico。
"""
import sys

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPixmap

ACCENT = "#727F9A"


def draw(size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(ACCENT))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(2, 2, size - 4, size - 4, size * 0.22, size * 0.22)
    p.setBrush(QColor("#FFFFFF"))
    w = size // 5
    p.drawRoundedRect(size // 2 - w // 2, size // 4, w, size // 2, 3, 3)
    p.end()
    return pm


def main() -> None:
    app = QGuiApplication(sys.argv)       # noqa: F841  QPixmap 需要 QGuiApplication
    png = r"D:\AirMirror\_icon_256.png"
    draw(256).save(png, "PNG")
    img = Image.open(png)
    img.save(r"D:\AirMirror\app.ico",
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("已生成 D:\\AirMirror\\app.ico")


if __name__ == "__main__":
    main()
