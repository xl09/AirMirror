# -*- coding: utf-8 -*-
"""离线自测：不动界面，单独验证外置录屏内核能不能真的录出可播放的 mp4。

测三件事：
1. start 之后文件在增长（说明 gdigrab 真抓到了画面）；
2. pause 之后文件立刻完整（ffmpeg 收到 q 写完 moov）；
3. resume 会另开一段 _p2。
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, r"D:\AirMirror")

from PySide6.QtCore import QCoreApplication  # noqa: E402

from recorder import ScreenRecorder  # noqa: E402

app = QCoreApplication(sys.argv)
cfg = {"output_dir": r"D:\AirMirror\recordings\_rec_test", "audio_enabled": False}
rec = ScreenRecorder(cfg)
rec.sig_log.connect(lambda s: print(s, flush=True))
rec.sig_state.connect(lambda s: print(f"STATE={s}", flush=True))

# 屏幕左上角 640x360 一块，足够验证"能录"
ok = rec.start((0, 0, 640, 360))
print("start ok:", ok, flush=True)
time.sleep(4)
print("size after 4s:", rec.cur_size(), flush=True)
rec.pause()
time.sleep(1)
first = Path(rec.path)
print("paused file size:", first.stat().st_size if first.exists() else -1, flush=True)
time.sleep(1.2)
rec.resume((0, 0, 640, 360))
time.sleep(3)
rec.stop()
for p in sorted(Path(cfg["output_dir"]).glob("*.mp4")):
    print("FILE", p.name, p.stat().st_size, flush=True)
print("TOTAL SECONDS:", round(rec.elapsed(), 1), flush=True)
