# -*- coding: utf-8 -*-
"""测量 uxplay 壳从启动到"完成 mDNS 广播"（= 手机能搜到）用了多久。

用途：验证 GST_REGISTRY 插件缓存有没有真的省时间。
参数：python measure_uxplay.py [noreset]
      默认先删掉缓存文件跑一次"冷启动"，再跑一次"热启动"（用缓存）。
"""
import os
import subprocess
import sys
import time
from pathlib import Path

EXE = Path(r"D:\AirMirror\runtime\uxplay-win\uxplay-windows.exe")
REG = Path(r"D:\AirMirror\runtime\gst-registry.bin")
READY_KEYS = ("register _msdns", "advertised", "onAirPlayStarted")


def kill():
    for n in ("uxplay-windows.exe", "uxplay-bluetooth-beacon.exe"):
        subprocess.run(["taskkill", "/F", "/IM", n], capture_output=True,
                       creationflags=0x08000000)
    time.sleep(1.0)


def run_once(tag):
    env = os.environ.copy()
    env["GST_PLUGIN_FEATURE_RANK"] = "d3d12videosink:0,d3d11videosink:0,glimagesink:300"
    env.pop("GST_DEBUG", None)
    env["GST_REGISTRY"] = str(REG)
    env["GST_REGISTRY_UPDATE"] = "auto"
    env["GST_REGISTRY_FORK"] = "no"
    t0 = time.time()
    p = subprocess.Popen([str(EXE)], cwd=str(EXE.parent), env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace",
                         creationflags=0x08000000)
    t_first = None
    t_ready = None
    while time.time() - t0 < 45:
        line = p.stdout.readline()
        if not line:
            if p.poll() is not None:
                break
            continue
        low = line.lower()
        if t_first is None:
            t_first = time.time() - t0
        if any(k.lower() in low for k in READY_KEYS):
            t_ready = time.time() - t0
            break
    print("[%s] 首行输出 %.2fs  广播就绪 %s  缓存文件=%s" %
          (tag, t_first or -1, ("%.2fs" % t_ready) if t_ready else "超时/未匹配",
           REG.exists() and ("%.1fMB" % (REG.stat().st_size / 1048576))))
    try:
        p.kill()
    except Exception:
        pass
    time.sleep(0.5)


if __name__ == "__main__":
    kill()
    if "--warm" not in sys.argv:
        # 冷启动：先删缓存，模拟"从没跑过"
        if REG.exists():
            REG.unlink()
            print("已删除旧缓存")
    run_once("冷启动" if "--warm" not in sys.argv else "热启动")
    kill()
    run_once("热启动")
