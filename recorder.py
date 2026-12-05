# -*- coding: utf-8 -*-
"""外置录屏内核：用 ffmpeg 直接抓 AirMirror 画面区，支持随时暂停 / 继续。

为什么不用 uxplay 自带的 -mp4：
uxplay 的录制是它 GStreamer 管线里的一条分支，只能"整段开 / 整段关"，
没有暂停接口；而且 mp4 的索引要等会话正常结束才写，中途强杀整段作废。
所以这里把录制从 uxplay 里摘出来，改成外部 ffmpeg 抓屏：

* 随时开始 / 暂停 / 继续 / 结束，每段文件当场就是完整的 mp4；
* 不再要求"必须去手机上断开投屏才能保存"；
* 代价是录的是"窗口里渲染出来的画面"（分辨率 = 画面区大小），
  以及声音要靠系统回环设备（没有回环时退回麦克风）。
"""

import re
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from config import detect_ffmpeg, NO_WINDOW


def find_audio_device() -> str:
    """找一个能录到系统声音的采集设备。

    优先真正的系统回环（立体声混音 / VB-CABLE 之类），找不到就退回默认麦克风，
    麦克风至少能收到外放的游戏声，但会带环境噪音。
    返回空字符串表示不录声音。
    """
    try:
        out = subprocess.run(
            [detect_ffmpeg(), "-hide_banner", "-f", "dshow", "-list_devices", "true", "-i", "dummy"],
            capture_output=True, text=True, encoding="mbcs", errors="ignore", timeout=10,
            creationflags=NO_WINDOW,
        ).stderr
    except Exception:
        return ""
    # 输出形如：  "Microphone (USB Audio Device)" (audio)
    names = re.findall(r'"([^"]+)"\s*\(audio\)', out)
    if not names:
        return ""
    # 1) 优先系统回环类设备
    for n in names:
        low = n.lower()
        if any(k in low for k in ("stereo mix", "立体声混音", "cable output", "virtual-audio", "loopback", "what u hear")):
            return n
    # 2) 其次任何音频设备（通常是麦克风）
    return names[0]


class ScreenRecorder(QObject):
    """按"段"工作的录屏器：暂停就是结束当前段，继续就是开新段。"""

    sig_log = Signal(str)       # 给右栏日志
    sig_file = Signal(str)      # 当前正在写的文件
    sig_state = Signal(str)     # recording / paused / idle

    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = cfg
        self.proc = None
        self.path = ""
        self._region = (0, 0, 0, 0)
        self._seg = 0               # 第几段（暂停继续会加 1）
        self._t0 = 0.0              # 当前段开始时间
        self._acc = 0.0             # 之前各段累计秒数
        self._thumb = ""

    # ---------- 状态 ----------
    def is_recording(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def is_paused(self) -> bool:
        return self._seg > 0 and not self.is_recording()

    def elapsed(self) -> float:
        """累计录制时长（暂停期间不增长）。"""
        if self.is_recording():
            return self._acc + (time.time() - self._t0)
        return self._acc

    def cur_path(self) -> str:
        """当前（或最近一段）正在写的文件路径。"""
        return self.path

    def cur_size(self) -> int:
        """当前文件已经写了多少字节（文件不存在返回 0）。"""
        try:
            return Path(self.path).stat().st_size if self.path else 0
        except OSError:
            return 0

    # ---------- 参数拼装 ----------
    def _ffmpeg(self) -> str:
        """ffmpeg 路径：设置里指定的优先（换机器/换版本时改这一项即可）。"""
        return (self.cfg.get("ffmpeg_path") or "").strip() or detect_ffmpeg()

    def _audio_args(self):
        """录制声音的输入参数；返回 (参数列表, 是否真的带上了音频)。

        设置里关掉、或者系统找不到任何采集设备，就不录声音（只录画面）。
        """
        if not self.cfg.get("audio_enabled", True):
            return [], False
        dev = self.cfg.get("audio_device") or find_audio_device()
        if not dev:
            return [], False
        self.cfg["audio_device"] = dev
        return ["-f", "dshow", "-i", f"audio={dev}"], True

    def _out_path(self) -> Path:
        out = Path(self.cfg.get("output_dir") or "D:/AirMirror/recordings")
        out.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        name = f"AirMirror_{ts}.mp4" if self._seg <= 1 else f"AirMirror_{ts}_p{self._seg}.mp4"
        return out / name

    # ---------- 控制 ----------
    def start(self, region) -> bool:
        """开始（或继续）录制。region 是画面区在屏幕上的 (x, y, w, h)。"""
        if self.is_recording():
            return True
        self._region = tuple(int(v) for v in region)
        x, y, w, h = self._region
        # gdigrab 要求偶数宽高，否则 libx264 会报 yuv420p 尺寸奇数
        w -= w % 2
        h -= h % 2
        if w < 64 or h < 64:
            self.sig_log.emit("[录制] 画面区太小，先让投屏画面出来再录")
            return False
        self._seg += 1
        path = self._out_path()
        cmd = [
            self._ffmpeg(), "-hide_banner", "-loglevel", "warning", "-y",
            "-f", "gdigrab", "-framerate", "30",
            "-offset_x", str(x), "-offset_y", str(y),
            "-video_size", f"{w}x{h}", "-i", "desktop",
        ]
        audio_args, has_audio = self._audio_args()
        cmd += audio_args
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-pix_fmt", "yuv420p", "-r", "30"]
        if has_audio:
            cmd += ["-c:a", "aac", "-b:a", "192k", "-shortest"]
        cmd += ["-movflags", "+faststart", str(path)]

        try:
            self.proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, creationflags=NO_WINDOW,  # 不弹黑框
            )
        except Exception as e:
            self.sig_log.emit(f"[录制] 启动 ffmpeg 失败：{e}")
            self._seg -= 1
            return False

        self.path = str(path)
        self._t0 = time.time()
        self.sig_file.emit(self.path)
        self.sig_state.emit("recording")
        self.sig_log.emit(f"[录制] 第 {self._seg} 段开始：{path.name}  区域 {w}x{h} @{x},{y}")
        threading.Thread(target=self._read_err, args=(self.proc,), daemon=True).start()
        return True

    def pause(self) -> None:
        """暂停：把当前段正常收尾（'q' 让 ffmpeg 写好索引），时长累加。"""
        if not self.is_recording():
            return
        self._acc += time.time() - self._t0
        self._quit(self.proc)
        self.proc = None
        self.sig_state.emit("paused")
        self.sig_log.emit(f"[录制] 已暂停（累计 {int(self._acc)} 秒），文件已写好：{Path(self.path).name}")

    def resume(self, region) -> bool:
        """继续：开新的一段（文件名带 _p2、_p3）。返回是否成功开录。"""
        if self.is_recording():
            return True
        # 区域可能变了（比如中间切过全屏），每段都重新取
        ok = self.start(region)
        if not ok:
            self.sig_state.emit("paused" if self._seg else "idle")
        return ok

    def stop(self) -> None:
        """结束录制：收尾当前段并回到空闲。"""
        if self.is_recording():
            self._acc += time.time() - self._t0
            self._quit(self.proc)
            self.proc = None
        self.sig_state.emit("idle")
        if self.path:
            self.sig_log.emit(f"[录制] 已结束，共 {int(self._acc)} 秒，文件：{Path(self.path).name}")
        self._seg = 0
        self._acc = 0.0

    def shutdown(self) -> None:
        """程序退出时收尾，避免留一个野 ffmpeg 一直录屏。"""
        if self.is_recording():
            self._quit(self.proc)
            self.proc = None

    # ---------- 内部 ----------
    @staticmethod
    def _quit(proc) -> None:
        """给 ffmpeg 发 'q'，让它把 moov 写完再退出；不行再强杀。"""
        try:
            if proc and proc.stdin:
                proc.stdin.write(b"q")
                proc.stdin.flush()
        except Exception:
            pass
        try:
            proc.wait(timeout=8)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _read_err(self, proc) -> None:
        """把 ffmpeg 的告警转进日志（只挑有用的行，避免刷屏）。"""
        try:
            for raw in proc.stderr:
                line = raw.decode("mbcs", errors="ignore").strip()
                if not line:
                    continue
                if "frame=" in line or "size=" in line:
                    continue
                self.sig_log.emit(f"[ffmpeg] {line}")
        except Exception:
            pass
