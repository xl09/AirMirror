# -*- coding: utf-8 -*-
"""配置读写：便携式（配置跟着 exe 走），首次运行自动生成默认配置。"""

import json
import os
import shutil
import sys
from pathlib import Path


def app_dir() -> Path:
    """程序所在目录。打包成 exe 后取 exe 同级目录，源码运行时取本文件目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


CONFIG_PATH = app_dir() / "config.json"

# 所有外部命令（tasklist / taskkill / sc / ffmpeg / netstat）都必须带这个标记，
# 否则每次调用都会在屏幕上闪一个黑色控制台窗口——打包成 --noconsole 的 exe 后尤其明显。
# CREATE_NO_WINDOW = 0x08000000，非 Windows 上给 0（参数会被忽略）
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# 画质档位 → uxplay 参数。size 是向 iPhone 申请的分辨率，实际以手机回传为准
PRESETS = {
    "1080p60": {"size": "1920x1080", "fps": 60, "h265": False, "label": "1080p 60fps（平衡，推荐录游戏）"},
    "1080p30": {"size": "1920x1080", "fps": 30, "h265": False, "label": "1080p 30fps（低负载 / 老网络）"},
    "4k30":    {"size": "3840x2160", "fps": 30, "h265": True,  "label": "4K 30fps（HEVC，必须走网线）"},
}

DEFAULTS = {
    "uxplay_path": "",                 # 留空则自动在 runtime/ 目录里找 uxplay-windows.exe
    "ffmpeg_path": "",                 # 留空则自动在 runtime/ffmpeg/ 或系统里找 ffmpeg.exe
    "output_dir": "",                  # 录制输出目录；留空则自动决定（D 盘优先）
    # 设备名必须是纯 ASCII！写中文会让 mDNS 注册失败、托盘程序直接崩溃
    "server_name": "AirMirror",        # 在手机上看到的设备名
    "preset": "1080p60",               # 画质档位（当前托盘壳不支持改分辨率，仅作记录）
    "record_by_default": False,        # 默认只投屏，录制要点左栏的「开始录制」
    "auto_start": True,                # 程序一打开就自动开始投屏（手机立刻能搜到）
    "topmost": True,                   # 投屏窗口是否置顶
    "audio_enabled": True,             # 是否录游戏声音（关掉=只录画面）
    # 强制让 autovideosink 选 OpenGL 渲染：本机 d3d12 必崩、d3d11 未注册
    "renderer_rank": "d3d12videosink:0,d3d11videosink:0,glimagesink:300",
    "extra_args": "",                  # 追加给 uxplay 的额外参数（高级用）
    "min_free_gb": 2.0,                # 剩余磁盘低于此值时给出警告
}


# 三个"路径型"配置项。它们可以写绝对路径，也可以写相对程序目录的相对路径
# （例如 "runtime/uxplay-win/uxplay-windows.exe"），这样整个程序文件夹
# 搬到别的盘、别的机器上，配置依然有效，不用手改 config.json。
PATH_KEYS = ("uxplay_path", "ffmpeg_path", "output_dir")


def to_rel(p: str) -> str:
    """写盘前调用：落在程序目录内的绝对路径 → 相对路径；目录外的原样保留。"""
    if not p:
        return ""
    try:
        target = Path(p).resolve()
        root = app_dir().resolve()
        rel = target.relative_to(root)      # 不在程序目录内会抛 ValueError
    except (OSError, ValueError):
        return p                            # 目录外 / 解析失败：保留绝对路径
    return rel.as_posix()                   # 统一正斜杠，跨平台也不会出转义问题


def to_abs(p: str) -> str:
    """读盘后调用：相对路径按程序目录还原成绝对路径；绝对路径原样返回。"""
    if not p:
        return ""
    q = Path(p)
    if q.is_absolute():                     # "D:\..." / "D:/..." / "\\server\share"
        return str(q)
    return str((app_dir() / q).resolve())   # "runtime/ffmpeg/ffmpeg.exe" → 绝对路径


def _default_output_dir() -> str:
    """D 盘存在就用 D 盘（用户约定所有产物不进 C 盘），否则退回程序目录。"""
    if os.path.exists("D:\\"):
        # exe 就放在 D 盘时，录到 exe 同级更便携；否则沿用工程目录
        base = app_dir()
        if base.drive.upper().startswith("D"):
            return str(base / "recordings")
        return r"D:\AirMirror\recordings"
    return str(app_dir() / "recordings")


# ---------------------------------------------------------------------------
# 路径便携化：config.json 里存"相对路径"，运行期用"绝对路径"
#   存盘时：路径落在程序目录内（比如 runtime\uxplay-win\uxplay-windows.exe、
#           recordings）就写成相对路径，整个文件夹搬到别的盘/别的电脑照样能用。
#   读入时：相对路径按程序目录展开成绝对路径，下游代码一律用绝对路径，不受
#           工作目录（CWD）影响。
#   程序目录之外的路径（例如指定到 E:\录像）原样保留，不做改写。
# ---------------------------------------------------------------------------
_PATH_KEYS = ("uxplay_path", "ffmpeg_path", "output_dir")


def to_rel(p: str) -> str:
    """绝对路径 → 相对路径（仅当它确实在程序目录内）；其它情况原样返回。"""
    if not p:
        return p
    try:
        pp = Path(p).resolve()
        rel = pp.relative_to(app_dir())          # 不在程序目录内会抛异常
    except Exception:
        return p
    s = str(rel).replace("\\", "/")              # 统一用 /，跨平台也好读
    return s if s != "." else ""


def to_abs(p: str) -> str:
    """相对路径 → 绝对路径（基于程序目录）；已经是绝对路径就原样返回。"""
    if not p:
        return p
    path = Path(p)
    if path.is_absolute():
        return p
    return str((app_dir() / path).resolve())


def load() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass  # 配置损坏就用默认值，不阻塞启动
    # 先把配置里的相对路径展开，后面所有判断都基于绝对路径
    for k in _PATH_KEYS:
        if cfg.get(k):
            cfg[k] = to_abs(cfg[k])
    if not cfg.get("output_dir"):
        cfg["output_dir"] = _default_output_dir()
    if not cfg.get("uxplay_path"):
        cfg["uxplay_path"] = detect_uxplay()
    return cfg


def save(cfg: dict) -> None:
    # 存盘前把程序目录内的路径改写成相对路径，让 config.json 可以跟着文件夹搬走
    out = dict(cfg)
    for k in _PATH_KEYS:
        if out.get(k):
            out[k] = to_rel(out[k])
    CONFIG_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")


def detect_ffmpeg() -> str:
    """按优先级找 ffmpeg.exe：随包分发的 > 程序目录的 > 系统 PATH > 本机 MSYS2。

    打包后的机器不一定装了 MSYS2，所以首选 runtime\\ffmpeg\\ffmpeg.exe
    （那里已经把 avcodec 等 DLL 一起放好了）。
    """
    candidates = [
        app_dir() / "runtime" / "ffmpeg" / "ffmpeg.exe",
        app_dir() / "ffmpeg.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    found = shutil.which("ffmpeg")
    if found:
        return found
    # 本机开发环境的兜底：MSYS2
    for c in (r"D:\msys64\mingw64\bin\ffmpeg.exe", r"C:\msys64\mingw64\bin\ffmpeg.exe"):
        if Path(c).exists():
            return c
    return "ffmpeg"      # 实在找不到就交给 PATH，报错会在日志里显出来


def detect_uxplay() -> str:
    """在几个常见位置找 uxplay-windows.exe（托盘壳）。"""
    candidates = [
        app_dir() / "runtime" / "uxplay-win" / "uxplay-windows.exe",
        app_dir() / "runtime" / "uxplay-windows.exe",
        app_dir() / "uxplay-windows.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    # 再退一步：在 runtime 下递归找
    rt = app_dir() / "runtime"
    if rt.exists():
        for p in rt.rglob("uxplay-windows.exe"):
            return str(p)
    return ""
