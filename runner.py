# -*- coding: utf-8 -*-
"""uxplay-windows 托盘内核的托管层。

与最初版本的关键差异（都是实测踩出来的）：
1. 托盘壳 uxplay-windows.exe **不认命令行参数**，只读
   %APPDATA%\\leapbtw\\uxplay-windows\\arguments.txt —— 所以参数字符串必须写文件，
   再启动进程，否则 -mp4 / -avdec 全部被丢弃。
2. 设备名必须是纯 ASCII：写中文会导致 mDNS 注册失败、托盘程序直接崩溃，
   手机上连图标都看不到。
3. 渲染器必须强制回退到 glimagesink：本机 d3d12videosink 一定崩、
   d3d11videosink 在该构建里根本没注册。靠环境变量 GST_PLUGIN_FEATURE_RANK 压制。
4. mp4mux 把 moov 索引留到最后写，录制过程中文件恒为 0 字节，
   只有会话正常结束（手机端断开）才会一次性落盘 —— 所以不能靠"文件在长"判断状态，
   也不能在录制中途强杀进程，否则整段录像作废。
"""

import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from config import PRESETS, NO_WINDOW


def human_size(n: int) -> str:
    """把字节数格式化成人看的大小。"""
    f = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if f < 1024 or unit == "GB":
            return f"{f:.0f} {unit}" if unit == "B" else f"{f:.1f} {unit}"
        f /= 1024
    return f"{f:.1f} GB"


def human_time(sec: float) -> str:
    """秒 → HH:MM:SS。"""
    sec = max(0, int(sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


class MirrorSession(QObject):
    """一次投屏会话 = 一个 uxplay-windows.exe 进程 + 一个暂存目录。"""

    sig_log = Signal(str)        # 原始日志行
    sig_state = Signal(str)      # idle / starting / live / stopping / need_client_stop
    sig_rec = Signal(str)        # 当前暂存文件路径（录制中为空串，因为还没落盘）
    sig_finished = Signal(str)   # 会话结束，参数是归档后的 mp4 路径（可能为空）

    # 托盘壳读取参数的固定位置（用户级）。机器级 %ProgramData% 优先，
    # 我们不写机器级，避免权限问题和残留配置互相打架。
    ARGS_FILE = Path(os.environ.get("APPDATA", "")) / "leapbtw" / "uxplay-windows" / "arguments.txt"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cfg: dict = {}
        self.proc: subprocess.Popen | None = None
        self.stage: Path | None = None      # 本次会话的暂存目录，uxplay 在里面写 mp4
        self._reader: threading.Thread | None = None
        self._started_at = 0.0              # 进程启动时刻，用于算时长
        self._stop_requested = False        # 是否已点过"停止并保存"

        # 每 700ms 扫一次：判断进程存活 + 暂存目录里是否出现了已落盘的 mp4
        self._poll = QTimer(self)
        self._poll.setInterval(700)
        self._poll.timeout.connect(self._scan)

        # 自动清理看门狗：空闲时定期扫残留进程，不用人工点按钮
        self._watcher = QTimer(self)
        self._watcher.setInterval(15000)   # 15 秒一轮
        self._watcher.timeout.connect(self._auto_watch)

    # ---------------- 对外接口 ----------------
    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    @property
    def pid(self) -> int:
        """uxplay 子进程 PID，用于找它的视频窗口做嵌入。"""
        return self.proc.pid if self.proc is not None else 0

    def elapsed(self) -> float:
        """从启动到现在经过的秒数，录制时长就按它显示。"""
        return max(0.0, time.time() - self._started_at) if self._started_at else 0.0

    def start_auto_watch(self, interval_ms: int = 15000) -> None:
        """打开自动清理看门狗（程序启动时调用一次即可）。"""
        self._watcher.setInterval(max(5000, int(interval_ms)))
        if not self._watcher.isActive():
            self._watcher.start()

    def stop_auto_watch(self) -> None:
        self._watcher.stop()

    def _auto_watch(self) -> None:
        """空闲时定期把残留的 uxplay 进程清掉。

        只在“我们自己没在投屏”时才动手，避免误杀正在跑的会话。
        这样用户从手机上断开之后，哪怕忘了清理，下一轮连接也不会撞上
        `409 Conflict / rejecting new connection` 这个"第一次连必断"的老毛病。
        """
        if self.is_running() or self._stop_requested:
            return   # 正在投屏、或正在等手机断开，千万别碰
        if self.has_stale_process():
            killed = self._kill_all_quiet()
            if killed:
                self.sig_log.emit(f"[自动清理] 已清除 {killed} 个残留 uxplay 进程")

    @staticmethod
    def has_stale_process() -> bool:
        """有没有残留的 uxplay 进程（用 tasklist 判断，不依赖 psutil）。"""
        if os.name != "nt":
            return False
        try:
            # 关键：tasklist 在中文 Windows 上输出 GBK，必须显式指定并容错，
            # 否则解码异常会在读取线程里抛出，让整个判断失效
            r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq uxplay-windows.exe"],
                               capture_output=True, text=True,
                               encoding="mbcs", errors="ignore", timeout=8,
                               creationflags=NO_WINDOW)
            return "uxplay-windows.exe" in (r.stdout or "")
        except Exception:
            return False

    def _kill_all_quiet(self) -> int:
        """静默杀掉残留进程，返回被杀掉的个数（不打印日志，由调用方决定怎么说）。"""
        if os.name != "nt":
            return 0
        n = 0
        for name in ("uxplay-windows.exe", "uxplay-bluetooth-beacon.exe"):
            try:
                r = subprocess.run(["taskkill", "/F", "/IM", name],
                                   capture_output=True, text=True,
                                   encoding="mbcs", errors="ignore", timeout=10,
                                   creationflags=NO_WINDOW)
                n += (r.stdout or "").count("SUCCESS")
            except Exception:
                pass
        if n:
            time.sleep(1.2)   # 给系统回收 socket 的时间
        return n

    def start(self, cfg: dict, record: bool) -> str | None:
        """启动会话，返回错误信息；None 表示成功。"""
        if self.is_running():
            return "已经在投屏了"

        self.cfg = cfg
        exe = Path(cfg.get("uxplay_path") or "")
        if not exe.exists():
            return "找不到 uxplay-windows.exe，请先在设置里指定路径"

        root = exe.parent
        out = Path(cfg.get("output_dir") or root)
        try:
            out.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            return f"无法创建输出目录：{out}（{e}）"

        # 每次会话单独一个暂存目录：uxplay 只会写 recording.1.H264.AAC.mp4 这种固定名，
        # 不隔离的话第二次录制会覆盖第一次。
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        self.stage = out / "_staging" / stamp
        try:
            self.stage.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            return f"无法创建暂存目录：{self.stage}（{e}）"

        # 1) 先清掉可能残留的旧进程，否则会出现 409 Conflict / rejecting new connection
        self._kill_stale(exe.name)

        # 2) 写参数文件（这是唯一的参数入口）
        try:
            self._write_args(cfg, record)
        except Exception as e:
            return f"无法写入参数文件：{e}"

        self.sig_log.emit("$ " + " ".join(self._build_args(cfg, record)))
        self.sig_state.emit("starting")

        # 3) 准备环境变量：把 d3d12 压到 0，让 autovideosink 自动选 glimagesink
        env = os.environ.copy()
        env["GST_PLUGIN_FEATURE_RANK"] = cfg.get(
            "renderer_rank", "d3d12videosink:0,d3d11videosink:0,glimagesink:300"
        )
        env.pop("GST_DEBUG", None)          # 关掉调试输出，否则日志几秒涨到几十兆
        # GStreamer 每次启动都要扫一遍插件目录（几百 MB 的 DLL），这是 uxplay
        # 从"进程起来"到"手机能搜到"之间最耗时的部分。把注册表缓存固定到我们
        # 自己的目录并允许自动更新：第一次仍会扫，之后直接读缓存，能省好几秒。
        try:
            import config as _cfg
            reg = Path(_cfg.app_dir()) / "runtime" / "gst-registry.bin"
            reg.parent.mkdir(parents=True, exist_ok=True)
            env["GST_REGISTRY"] = str(reg)
            env["GST_REGISTRY_UPDATE"] = "auto"
            env["GST_REGISTRY_FORK"] = "no"
        except Exception:
            pass

        flags = 0
        if os.name == "nt":
            # 独立进程组：这样能对它发 CTRL_BREAK 走温和退出，让 mp4 写完索引
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self.proc = subprocess.Popen(
                [str(exe)],
                cwd=str(self.stage),        # 工作目录决定 mp4 落在哪
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                creationflags=flags,
            )
        except Exception as e:
            self.proc = None
            self.sig_state.emit("idle")
            return f"启动 uxplay 失败：{e}"

        self._started_at = time.time()
        self._stop_requested = False
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self._poll.start()
        self.sig_state.emit("live")
        return None

    def stop(self, wait: float = 8.0) -> None:
        """请求停止。

        真实机制：mp4 只有会话正常结束才落盘，最可靠的方式是手机端断开投屏。
        所以这里先发 CTRL_BREAK 让内核自己走 EOS；同时在界面上提示用户去手机断开。
        """
        if not self.is_running():
            return
        self._stop_requested = True
        self.sig_state.emit("need_client_stop")
        proc = self.proc
        if os.name == "nt":
            try:
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            except Exception:
                pass
        # 给内核一点时间收尾；没结束也不要紧，等手机断开照样能落盘
        deadline = time.time() + wait
        while time.time() < deadline and proc.poll() is None:
            time.sleep(0.15)

    def force_kill(self) -> None:
        """兜底强杀。注意：强杀会让正在录的 mp4 丢掉索引，文件不可用。"""
        if not self.is_running():
            return
        try:
            self.proc.kill()
        except Exception:
            pass

    def shutdown(self) -> None:
        """退出程序时的清理。"""
        self._poll.stop()
        if self.is_running():
            self.stop(wait=1.5)
            if self.is_running():
                self.force_kill()

    # ---------------- 内部实现 ----------------
    def cleanup_zombies(self, quiet: bool = False) -> str:
        """清理僵尸连接：杀掉残留的 uxplay 进程，等端口和 mDNS 名字释放。

        为什么需要它：托盘壳带 -nc 时，客户端断开后进程和监听端口依然占着，
        内部的旧会话记录也不会清。手机再连时服务端回
        `409 Conflict` / `rejecting new connection`，表现就是"第一次连必断"。
        每次开始投屏前自动跑一遍，也可以由用户在界面上手动触发。

        返回一句可读的清理结果，便于写进日志。
        """
        if os.name != "nt":
            return "非 Windows 环境，跳过"
        # 统一走 _kill_all_quiet，保证手动/自动两条路径逻辑一致
        n = self._kill_all_quiet()

        # 复查：确认典型端口已释放
        left = self._busy_ports()
        if not quiet:
            if n:
                self.sig_log.emit(f"[清理] 已终止 {n} 个残留进程")
            else:
                self.sig_log.emit("[清理] 没有发现残留进程")
            if left:
                self.sig_log.emit(f"[清理] 端口仍被占用：{left}")
            else:
                self.sig_log.emit("[清理] 端口已全部释放")
        return f"killed={n}, ports={left or 'free'}"

    @staticmethod
    def _busy_ports() -> list[int]:
        """查 uxplay 那组端口还被谁占着（用于清理后复查）。"""
        busy = []
        try:
            r = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                               encoding="mbcs", errors="ignore", timeout=10,
                               creationflags=NO_WINDOW)
            for line in (r.stdout or "").splitlines():
                if "LISTENING" not in line:
                    continue
                parts = line.split()
                if len(parts) < 5:
                    continue
                try:
                    port = int(parts[1].rsplit(":", 1)[-1])
                except Exception:
                    continue
                # 托盘壳固定占这几类端口：AirPlay 镜像 / RTSP / 蓝牙信标
                if port in (7000, 7100, 60880, 60881, 60882):
                    busy.append(port)
        except Exception:
            pass
        return sorted(set(busy))

    def _kill_stale(self, exe_name: str) -> None:
        """内部别名，保持 start() 里的调用语义清晰。"""
        self.cleanup_zombies(quiet=True)

    def _build_args(self, cfg: dict, record: bool) -> list[str]:
        """拼参数串（写进 arguments.txt 的那一行）。只允许托盘壳白名单内的参数。

        注意：**不再把 -mp4 传给内核**。录制改由外部 ffmpeg 抓屏完成，
        这样才支持随时暂停/继续，也不必等手机上断开会话才落盘。
        record 参数保留只为兼容旧调用。
        """
        name = (cfg.get("server_name") or "AirMirror").strip()
        # 设备名必须是 ASCII，中文会让 mDNS 注册失败并导致托盘程序崩溃
        if not name.isascii():
            name = "AirMirror"

        a = ["-n", name, "-nh", "-d", "1", "-nc", "-avdec"]
        # 画质档位 → 向手机请求的分辨率（-s WxH 在托盘壳白名单内，能真正传到内核）
        preset = (cfg.get("preset") or "").strip()
        size = (PRESETS.get(preset) or {}).get("size")
        if size:
            a += ["-s", size]
        extra = (cfg.get("extra_args") or "").strip()
        if extra:
            a += extra.split()
        return a

    def _write_args(self, cfg: dict, record: bool) -> None:
        """把参数写成一行、ASCII 编码、无 BOM —— 托盘壳按字节读，编码错了就解析失败。"""
        self.ARGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        line = " ".join(self._build_args(cfg, record))
        # 同时清理机器级配置，避免它的优先级更高把我们覆盖掉
        machine = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "uxplay-windows" / "arguments.txt"
        if machine.exists():
            try:
                machine.unlink()
            except Exception:
                pass
        self.ARGS_FILE.write_text(line, encoding="ascii", errors="ignore")

    def _read_loop(self) -> None:
        """持续读进程输出做日志展示，并顺手抓分辨率。"""
        proc = self.proc
        if not proc or not proc.stdout:
            return
        try:
            for line in proc.stdout:
                line = line.rstrip()
                if not line:
                    continue
                self.sig_log.emit(line)
                m = re.search(r"width_source = (\d+\.?\d*).*height_source = (\d+\.?\d*)", line)
                if m:
                    self.sig_log.emit(f"[RES] {int(float(m.group(1)))}x{int(float(m.group(2)))}")
        except Exception:
            pass   # 进程被杀时管道会断，属正常

    def _scan(self) -> None:
        """主线程轮询：进程活着就报时长，进程结束就归档文件 + 自动清场。"""
        if self.proc is not None and self.proc.poll() is not None:
            self.proc = None
            self._poll.stop()
            final = self._archive()
            self.sig_state.emit("idle")
            self.sig_finished.emit(final)
            # 会话已结束：立刻把托盘壳和蓝牙信标一起收掉，
            # 否则它们会一直占着端口，下一次连接就是"第一次连必断"
            self._stop_requested = False
            n = self._kill_all_quiet()
            if n:
                self.sig_log.emit(f"[自动清理] 会话结束，已清除 {n} 个残留进程")
            return

        # 录制过程中文件是 0 字节，这里不做"文件在长"的判断，
        # 只把暂存目录路径报给界面，让用户知道东西会落到哪
        if self.stage and not self._stop_requested:
            self.sig_rec.emit("")

    def _archive(self) -> str:
        """把暂存目录里落盘的 mp4 搬到正式录制目录，并删掉空的暂存目录。"""
        if not self.stage or not self.cfg:
            return ""
        try:
            mp4s = sorted(self.stage.glob("*.mp4"), key=lambda p: p.stat().st_size, reverse=True)
        except Exception:
            return ""
        best = next((p for p in mp4s if p.stat().st_size > 0), None)
        if not best:
            return ""
        out = Path(self.cfg.get("output_dir") or self.stage.parent.parent)
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        target = out / f"{stamp}_{best.name}"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(best, target)      # 同盘直接改名，不复制大文件
        except Exception:
            try:
                import shutil
                shutil.move(str(best), str(target))
            except Exception:
                return str(best)
        # 清掉本次会话的暂存目录（里面只剩 0 字节残片）
        try:
            for p in self.stage.glob("*"):
                if p.is_file():
                    p.unlink()
            self.stage.rmdir()
            parent = self.stage.parent
            if parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
        except Exception:
            pass
        self.stage = None
        return str(target)
