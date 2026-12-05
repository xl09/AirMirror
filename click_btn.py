# -*- coding: utf-8 -*-
"""用 UIAutomation 精确点击 AirMirror 里的某个按钮（按控件 Name 找）。"""
import sys

from PySide6.QtWidgets import QApplication  # noqa: F401  仅为让 Qt 库加载正常

from PySide6.QtCore import QCoreApplication  # noqa

import comtypes.client  # noqa

target = sys.argv[1] if len(sys.argv) > 1 else "● 开始录制"

uia = comtypes.client.CreateObject("{FF48DBA4-60EF-4201-AA87-54103EEF594E}",
                                  clsctx=comtypes.CLSCTX_INPROC_SERVER)
root = uia.GetRootElement()
cond = uia.CreatePropertyCondition(0x0C, target)  # UIA_NameProperty
el = root.FindFirst(0x04, cond)                   # TreeScope_Descendants
if not el:
    raise SystemExit(f"没找到按钮：{target}")
pat = el.GetCurrentPattern(10000)                 # InvokePattern
pat.Invoke()
print("已点击", target)
