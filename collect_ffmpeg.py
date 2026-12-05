# -*- coding: utf-8 -*-
"""把 ffmpeg.exe 连同它真正要用的 DLL 一起收进 runtime\\ffmpeg\\。

为什么需要这一步：
MSYS2 的 ffmpeg 是动态链接的（avcodec/avformat/libx264...一长串 DLL），
直接拷一个 exe 到别的机器上会报"找不到 avcodec-63.dll"。
这里按 PE 导入表递归走一遍依赖，把能找到的 DLL 全部复制到同一个目录，
Windows 加载同目录 DLL 的规则会让 ffmpeg 在任意位置都能跑起来。
"""

import shutil
import sys
from pathlib import Path

sys.path.insert(0, r"D:\AirMirror\_dl")
from pe_deps import imports  # noqa: E402

SRC_BIN = Path(r"D:\msys64\mingw64\bin")
DST = Path(r"D:\AirMirror\runtime\ffmpeg")
FFMPEG = SRC_BIN / "ffmpeg.exe"

# 系统自带、绝对不能复制的 DLL（复制了反而会破坏运行）
SKIP = {
    "kernel32.dll", "user32.dll", "gdi32.dll", "msvcrt.dll", "advapi32.dll",
    "shell32.dll", "ole32.dll", "oleaut32.dll", "ws2_32.dll", "opengl32.dll",
    "combase.dll", "bcrypt.dll", "crypt32.dll", "secur32.dll", "iphlpapi.dll",
    "shlwapi.dll", "version.dll", "winmm.dll", "setupapi.dll", "dnsapi.dll",
    "imm32.dll", "netapi32.dll", "userenv.dll", "uxtheme.dll", "dwmapi.dll",
    "psapi.dll", "powrprof.dll", "ntdll.dll", "normaliz.dll", "mfplat.dll",
}

seen: set[str] = set()
copied: list[str] = []
missing: list[str] = []


def walk(path: Path) -> None:
    name = path.name.lower()
    if name in seen:
        return
    seen.add(name)
    try:
        deps = imports(str(path))
    except Exception as e:  # 解析失败不致命，记下来即可
        print(f"  跳过 {path.name}: {e}")
        return
    for d in deps:
        low = d.lower()
        if not low.endswith(".dll") or low in SKIP or low.startswith("api-ms-win"):
            continue
        full = SRC_BIN / d
        if full.exists():
            dst = DST / d
            if not dst.exists():
                shutil.copy2(full, dst)
                copied.append(d)
            walk(full)
        else:
            missing.append(d)


def main() -> None:
    DST.mkdir(parents=True, exist_ok=True)
    shutil.copy2(FFMPEG, DST / "ffmpeg.exe")
    walk(FFMPEG)
    print(f"复制 {len(copied)} 个 DLL，缺失 {len(missing)} 个")
    for m in missing:
        print("  缺:", m)


if __name__ == "__main__":
    main()
