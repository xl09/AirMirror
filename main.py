# -*- coding: utf-8 -*-
"""AirMirror —— iPhone 投屏到 Windows，边看边把画面原样录成 MP4。

UI 采用深色极简风格，主界面只回答三个问题：现在什么状态、录了多久、文件在哪。
"""

import ctypes
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import Qt, QEvent, QTimer, QSize, QPoint, QRect
from PySide6.QtGui import (QAction, QColor, QCursor, QFont, QIcon, QKeySequence,
                           QPainter, QPixmap, QShortcut)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenu,
    QMessageBox, QPlainTextEdit, QPushButton, QDoubleSpinBox, QSizePolicy,
    QSplitter, QSystemTrayIcon, QVBoxLayout, QWidget,
)

import config
from config import app_dir
from embed import Embedder, force_show
from recorder import ScreenRecorder
from winhook import VideoWindowWatcher, _log as hook_log
from runner import MirrorSession, human_size, human_time

ACCENT = "#727F9A"   # 主色（灰蓝），沿用你偏好的色值
REC_RED = "#E5484D"  # 录制红点
BG = "#15171A"
CARD = "#1D2025"
TEXT = "#E6E8EB"
MUTED = "#8A9099"

STYLE = f"""
QMainWindow, QWidget {{ background: {BG}; color: {TEXT}; }}
QLabel {{ color: {TEXT}; }}
QLabel#muted {{ color: {MUTED}; }}
QFrame#card {{ background: {CARD}; border: 1px solid #2A2E34; border-radius: 12px; }}
QPushButton {{
    background: {CARD}; color: {TEXT}; border: 1px solid #2F343B;
    border-radius: 10px; padding: 10px 14px; font-size: 13px;
}}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #565C66; border-color: #23272D; }}
QPushButton#primary {{ background: {ACCENT}; color: #FFFFFF; border: none; font-weight: 600; }}
QPushButton#primary:hover {{ background: #808EA8; }}
QPushButton#primary:disabled {{ background: #3A4048; color: #7C838D; }}
QPushButton#danger {{ background: {REC_RED}; color: #FFFFFF; border: none; font-weight: 600; }}
QPlainTextEdit {{ background: #101215; border: 1px solid #23272D; border-radius: 10px;
                  color: {MUTED}; font-family: Consolas, Menlo, monospace; font-size: 11px; }}
QFrame#video {{ background: #000000; border: 1px solid #2A2E34; border-radius: 12px; }}
QLineEdit, QComboBox, QDoubleSpinBox {{ background: #101215; border: 1px solid #2F343B;
                  border-radius: 8px; padding: 6px 8px; color: {TEXT}; }}
"""


def logo_pixmap(size: int = 64) -> QPixmap:
    """用代码画一个托盘/窗口图标：圆角方块 + 投影箭头，免去外部资源依赖。"""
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


class SettingsDialog(QDialog):
    """设置页：改完立刻写盘，不另外弹保存确认。"""

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("设置")
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(460)

        form = QFormLayout()
        form.setSpacing(12)
        form.setLabelAlignment(Qt.AlignRight)

        # uxplay.exe 路径 + 浏览
        self.ed_exe = QLineEdit(cfg.get("uxplay_path", ""))
        btn_exe = QPushButton("浏览")
        btn_exe.clicked.connect(self._pick_exe)
        row_exe = QHBoxLayout()
        row_exe.addWidget(self.ed_exe)
        row_exe.addWidget(btn_exe)
        form.addRow("uxplay.exe", self._wrap(row_exe))

        # 录制输出目录 + 浏览
        self.ed_out = QLineEdit(cfg.get("output_dir", ""))
        btn_out = QPushButton("浏览")
        btn_out.clicked.connect(self._pick_out)
        row_out = QHBoxLayout()
        row_out.addWidget(self.ed_out)
        row_out.addWidget(btn_out)
        form.addRow("录制目录", self._wrap(row_out))

        # 设备名：托盘壳用 ASCII 字节写 mDNS，中文会让手机搜不到设备
        self.ed_name = QLineEdit(cfg.get("server_name", ""))
        self.ed_name.setPlaceholderText("只能用英文/数字，中文会导致手机搜不到")
        form.addRow("设备名", self.ed_name)

        # 画质档位
        self.cb_preset = QComboBox()
        self._preset_keys = list(config.PRESETS.keys())
        for k in self._preset_keys:
            self.cb_preset.addItem(config.PRESETS[k]["label"], k)
        idx = self._preset_keys.index(cfg.get("preset")) if cfg.get("preset") in self._preset_keys else 0
        self.cb_preset.setCurrentIndex(idx)
        form.addRow("画质", self.cb_preset)

        # 额外参数：高级用户直通 uxplay
        self.ed_extra = QLineEdit(cfg.get("extra_args", ""))
        self.ed_extra.setPlaceholderText("例如：-db -20")
        form.addRow("额外参数", self.ed_extra)

        # 启动时是否自动开录：完全按设置来（默认不勾，即只投屏不录）
        self.cb_record = QCheckBox("手机连上后自动开始录制（不勾则只投屏，需要录制再点「开始录制」）")
        self.cb_record.setChecked(bool(cfg.get("record_by_default", False)))
        # 关掉之后只录画面、不录音频（录屏改用外部 ffmpeg 后，声音走系统采集设备）
        self.cb_audio = QCheckBox("录制游戏声音")
        self.cb_audio.setChecked(bool(cfg.get("audio_enabled", True)))
        self.cb_top = QCheckBox("投屏窗口置顶")
        self.cb_top.setChecked(bool(cfg.get("topmost", True)))
        self.sp_free = QDoubleSpinBox()
        self.sp_free.setRange(1.0, 50.0)
        self.sp_free.setSingleStep(0.5)
        self.sp_free.setValue(float(cfg.get("min_free_gb", 2.0)))
        form.addRow("磁盘告警", self.sp_free)

        box = QVBoxLayout(self)
        box.addLayout(form)
        box.addWidget(self.cb_record)
        box.addWidget(self.cb_audio)
        box.addWidget(self.cb_top)
        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._save)
        btns.rejected.connect(self.reject)
        box.addWidget(btns)

    @staticmethod
    def _wrap(layout) -> QWidget:
        w = QWidget()
        layout.setContentsMargins(0, 0, 0, 0)
        w.setLayout(layout)
        return w

    def _pick_exe(self):
        f, _ = QFileDialog.getOpenFileName(self, "选择 uxplay.exe", "", "可执行文件 (*.exe);;所有文件 (*)")
        if f:
            self.ed_exe.setText(f)

    def _pick_out(self):
        d = QFileDialog.getExistingDirectory(self, "选择录制目录", self.ed_out.text() or "")
        if d:
            self.ed_out.setText(d)

    def _save(self):
        # 设备名只能 ASCII，非 ASCII 直接回退，避免写坏 mDNS 让托盘壳崩溃
        name = self.ed_name.text().strip() or "AirMirror"
        if not name.isascii():
            name = "AirMirror"
        self.cfg.update({
            "uxplay_path": self.ed_exe.text().strip(),
            "output_dir": self.ed_out.text().strip(),
            "server_name": name,
            "preset": self.cb_preset.currentData(),
            "audio_enabled": self.cb_audio.isChecked(),
            "extra_args": self.ed_extra.text().strip(),
            "record_by_default": self.cb_record.isChecked(),   # 启动/开始投屏时是否同时录制
            "topmost": self.cb_top.isChecked(),
            "min_free_gb": self.sp_free.value(),
        })
        config.save(self.cfg)
        self.accept()


class MainWindow(QMainWindow):
    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = cfg
        self.session = MirrorSession(self)
        self.rec_start = 0.0
        self.rec_path = ""
        self._rec_on = False         # 本轮是否在录制（决定状态文案）
        self._connected = False      # 手机是否真的连上来了（不是"进程在跑"）
        self._stop_pending = False   # 是否已请求停止、正等手机端断开

        self.setWindowTitle("AirMirror")
        self.setWindowIcon(QIcon(logo_pixmap()))
        self.setMinimumSize(1100, 660)
        self.resize(1440, 860)
        self.setStyleSheet(STYLE)

        central = QWidget()
        # 左中右三栏：左侧状态与控制、中间投屏画面、右侧运行日志
        root = QHBoxLayout(central)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(14)

        # ==================== 左栏：标题 + 状态 + 所有操作 ====================
        left_col = QWidget()
        left_col.setMinimumWidth(280)
        left_col.setMaximumWidth(380)
        col = QVBoxLayout(left_col)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(12)

        # 标题行
        head = QHBoxLayout()
        tt = QVBoxLayout()
        tt.setSpacing(2)
        title = QLabel("AirMirror")
        title.setFont(QFont("Microsoft YaHei", 16, QFont.Bold))
        sub = QLabel("iPhone → Windows · 边看边录")
        sub.setObjectName("muted")
        tt.addWidget(title)
        tt.addWidget(sub)
        head.addLayout(tt)
        head.addStretch(1)
        self.chip = QLabel("未连接")
        self.chip.setStyleSheet(
            f"color:{MUTED}; border:1px solid #2F343B; border-radius:11px; padding:3px 10px; font-size:12px;")
        head.addWidget(self.chip, 0, Qt.AlignTop)
        col.addLayout(head)

        # 状态卡：现在什么状态、录了多久、文件在哪
        card = QFrame()
        card.setObjectName("card")
        grid = QVBoxLayout(card)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setSpacing(10)

        self.lb_state = QLabel("等待开始")
        self.lb_state.setFont(QFont("Microsoft YaHei", 13, QFont.DemiBold))
        grid.addWidget(self.lb_state)

        self.lb_rec = QLabel("录制时长 00:00:00    0.0 MB")
        self.lb_rec.setObjectName("muted")
        grid.addWidget(self.lb_rec)

        self.lb_file = QLabel("尚未产生文件")
        self.lb_file.setObjectName("muted")
        self.lb_file.setWordWrap(True)
        grid.addWidget(self.lb_file)
        col.addWidget(card)

        # 不再放「开始投屏」按钮：程序打开就自动投屏，左栏只留跟录制相关的操作，
        # 避免误点。要停投屏走托盘菜单的「停止」。
        # 录制开关：开始 → 暂停 → 继续，三态切换
        self.btn_rec = QPushButton("● 开始录制")
        self.btn_rec.setMinimumHeight(42)
        self.btn_rec.setToolTip("点它才开始录制；录制中可以点它暂停，再点继续（暂停即分段存盘）")
        self.btn_rec.clicked.connect(self.record_now)
        col.addWidget(self.btn_rec)

        # 结束录制：随时可用，立刻把当前这段写成完整 mp4
        self.btn_stop_rec = QPushButton("■ 结束录制")
        self.btn_stop_rec.setMinimumHeight(38)
        self.btn_stop_rec.setToolTip("结束录制并保存当前片段（不需要去手机上断开投屏）")
        self.btn_stop_rec.clicked.connect(self.stop_record)
        self.btn_stop_rec.setVisible(False)
        col.addWidget(self.btn_stop_rec)

        # 次级操作
        row2 = QHBoxLayout()
        row2.setSpacing(10)
        self.btn_open = QPushButton("录制目录")
        self.btn_open.clicked.connect(self.open_dir)
        self.btn_set = QPushButton("设置")
        self.btn_set.clicked.connect(self.open_settings)
        row2.addWidget(self.btn_open, 1)
        row2.addWidget(self.btn_set, 1)
        col.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setSpacing(10)
        self.btn_full = QPushButton("全屏")
        self.btn_full.setToolTip("投屏画面铺满 AirMirror 窗口（左右两栏收起，不占用整个屏幕）；"
                                 "按 Esc 或 F11 恢复")
        self.btn_full.clicked.connect(self.toggle_fullscreen)
        row3.addWidget(self.btn_full, 1)
        col.addLayout(row3)

        # 按显示器全屏：真正的系统全屏，窗口铺满当前所在的那块显示器
        self.btn_monitor = QPushButton("屏幕全屏")
        self.btn_monitor.setToolTip("整块显示器都给投屏画面（隐藏窗口边框和任务栏，"
                                    "只占当前这块屏，不会影响另一块屏）；按 Esc 退出")
        self.btn_monitor.clicked.connect(self.toggle_monitor_fullscreen)
        col.addWidget(self.btn_monitor)

        self.btn_clean = QPushButton("清理连接")
        self.btn_clean.setToolTip("杀掉残留的 uxplay 进程并释放端口，"
                                  "解决“手机第一次连必断 / 收不到设备”")
        self.btn_clean.clicked.connect(self.clean_zombies)
        col.addWidget(self.btn_clean)

        # 日志收起后，这个按钮出现在同一位置附近，点它把右栏拉回来
        self.btn_log_toggle = QPushButton("显示运行日志")
        self.btn_log_toggle.setToolTip("把右侧运行日志栏展开（也可以点日志栏标题右边的 ⟩ 收起）")
        self.btn_log_toggle.setVisible(False)
        self.btn_log_toggle.clicked.connect(lambda: self._set_log_collapsed(False))
        col.addWidget(self.btn_log_toggle)

        col.addStretch(1)          # 按钮靠上，底部留白

        # ==================== 中栏：投屏画面 ====================
        self.video_box = QFrame()
        self.video_box.setObjectName("video")
        self.video_box.setMinimumSize(240, 240)
        self.video_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        # 容器必须有原生句柄，SetParent 才有地方挂
        self.video_box.setAttribute(Qt.WA_NativeWindow, True)

        # 画面外面再包一层居中容器：让画面栏始终居中，三栏结构保持不变。
        mid_col = QWidget()
        mid_layout = QHBoxLayout(mid_col)
        mid_layout.setContentsMargins(0, 0, 0, 0)
        mid_layout.setSpacing(0)
        mid_layout.addStretch(1)
        mid_layout.addWidget(self.video_box, 8)
        mid_layout.addStretch(1)
        self._mid_layout = mid_layout

        # 画面中央的占位提示（嵌入成功后隐藏）
        self.video_hint = QLabel("投屏画面将显示在这里", self.video_box)
        self.video_hint.setAlignment(Qt.AlignCenter)
        self.video_hint.setStyleSheet("color:#565C66; background:transparent; font-size:13px;")
        self.video_hint.setGeometry(0, 0, 1, 1)

        self.embedder = Embedder(self.video_box)
        # 外部录屏内核：随时开始 / 暂停 / 继续 / 结束，文件即时可用
        self.recorder = ScreenRecorder(cfg)
        self.recorder.sig_log.connect(lambda s: self.log.appendPlainText(s))
        self.recorder.sig_file.connect(self.on_recorder_file)
        self.recorder.sig_state.connect(self.on_recorder_state)
        self._auto_record = False    # 本轮是否要"连上就自动开录"（按设置）
        # 画面窗口的"抢先藏"看门狗：uxplay 一建出视频窗口就立刻隐藏并排队，
        # 避免它在桌面上闪一下才被挂进容器
        self.watcher = VideoWindowWatcher()
        # 把容器句柄提前交给它：回调里就能当场收养窗口，不用等主线程定时器，
        # 这是"完全不闪"的关键
        self.watcher.set_host(int(self.video_box.winId()))
        self.watcher.start()

        # ==================== 右栏：运行日志（可收起） ====================
        right_col = QWidget()
        right_col.setMinimumWidth(300)
        right_col.setMaximumWidth(460)
        rcol = QVBoxLayout(right_col)
        rcol.setContentsMargins(0, 0, 0, 0)
        rcol.setSpacing(10)

        # 标题行：左边标题，右边一个"收起"按钮（收起后整栏让位给画面）
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        lb_log = QLabel("运行日志")
        lb_log.setFont(QFont("Microsoft YaHei", 11, QFont.DemiBold))
        head.addWidget(lb_log, 1)
        self.btn_log_hide = QPushButton("⟩")
        self.btn_log_hide.setFixedSize(28, 24)
        # 用无边框的纯文字样式，别跟左栏那些大按钮混成一样
        self.btn_log_hide.setStyleSheet(
            "QPushButton{border:none;background:transparent;color:#8A9099;"
            "font-size:18px;font-weight:600;padding:0;}"
            "QPushButton:hover{color:#E6E8EB;}")
        self.btn_log_hide.setToolTip("收起运行日志，把宽度让给投屏画面")
        self.btn_log_hide.clicked.connect(lambda: self._set_log_collapsed(True))
        head.addWidget(self.btn_log_hide, 0)
        rcol.addLayout(head)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(600)
        self.log.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        rcol.addWidget(self.log, 1)

        # 收起后右侧不留窄条，改成在左栏出现「显示运行日志」按钮，
        # 位置固定、一眼能找到（窄条贴边太容易看不见）
        self.right_holder = QWidget()
        rh = QHBoxLayout(self.right_holder)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.setSpacing(0)
        rh.addWidget(right_col, 1)
        self.right_holder.setMinimumWidth(300)
        self.right_holder.setMaximumWidth(460)
        self._right_col = right_col
        # 运行日志默认收起（用户要求）：进程序就是纯画面 + 左栏按钮，
        # 点左栏「显示运行日志」才拉出来
        self._log_collapsed = True
        # 日志批量刷新的缓冲与定时器（见 on_log / _flush_log）
        self._log_buf = []
        self._log_timer = QTimer(self)
        self._log_timer.setInterval(80)
        self._log_timer.timeout.connect(self._flush_log)
        self._log_timer.start()

        # ==================== 三栏装进分隔器（可拖拽调整宽度） ====================
        # 这里不再换向：布局就是固定的左中右，横竖屏切换只作用于中间的画面区域。
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)   # 不允许把某一栏拖没
        self.splitter.setHandleWidth(8)
        self.splitter.addWidget(left_col)
        self.splitter.addWidget(mid_col)
        self.splitter.addWidget(self.right_holder)
        self.splitter.setStretchFactor(0, 0)          # 左栏不抢空间
        self.splitter.setStretchFactor(1, 1)          # 只有画面栏吃掉多余尺寸
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([300, 820, 330])
        root.addWidget(self.splitter, 1)

        self.setCentralWidget(central)

        # 全屏要用到的状态：根布局、当前是否全屏、被临时隐藏的控件
        self._root_layout = root
        self._fullscreen = False
        self._monitor_full = False        # 是否处于"按显示器全屏"（系统全屏）
        self._normal_geometry = None      # 进显示器全屏前的窗口位置尺寸，用来原样还原
        self._hidden_widgets = []
        # 双击画面也能进/出全屏（画面区域是原生子窗口，所以另挂 Esc / F11 快捷键兜底）
        self.video_box.installEventFilter(self)
        # F11 = 按显示器全屏（真正铺满一块屏），和窗口内的"全屏"按钮区分开
        self.sc_full = QShortcut(QKeySequence("F11"), self)
        self.sc_full.activated.connect(self.toggle_monitor_fullscreen)
        self.sc_esc = QShortcut(QKeySequence("Escape"), self)
        self.sc_esc.activated.connect(self._exit_fullscreen_if_any)

        # ---- 全屏下的鼠标光标自动隐身 ----
        # 注意：退出全屏的"悬浮按钮"已经按用户要求彻底删掉了。
        # 现在全局退出全屏只有三个入口：Esc、F11、鼠标双击画面。
        # 画面是 SetParent 进来的原生子窗口，会把 MouseMove/Enter/Leave 全吃掉，
        # Qt 收不到，所以只能轻量轮询全局鼠标坐标（80ms 一次，几乎不耗 CPU）。
        self._fs_hover = QTimer(self)
        self._fs_hover.setInterval(80)
        self._fs_hover.timeout.connect(self._tick_cursor)
        self._fs_last_pos = None
        self._fs_last_move = 0.0
        self._fs_arm = 0.0

        # 屏幕全屏藏光标用的状态：鼠标捕获是否已拿到
        self._cursor_captured = False

        # ---- 信号 ----
        self.session.sig_state.connect(self.on_state)
        self.session.sig_rec.connect(self.on_rec)
        self.session.sig_log.connect(self.on_log)
        self.session.sig_finished.connect(self.on_finished)

        # 1 秒刷新一次时长和体积
        self.tick = QTimer(self)
        self.tick.setInterval(1000)
        self.tick.timeout.connect(self.refresh_stats)
        self.tick.start()

        # 每 400ms 试一次把 uxplay 的视频窗口挂进容器（窗口要等开始推流才出现）；
        # 真正的"不闪"靠 winhook 的抢先隐藏 + 推流刚开始那段的 20ms 高频扫描，
        # 这里只是常态兜底，频率越低越省 CPU，画面也不会被频繁重排打断。
        self.embed_tick = QTimer(self)
        self.embed_tick.setInterval(400)
        self.embed_tick.timeout.connect(self.try_embed)
        self.embed_tick.start()

        # 高频扫窗口：WinEvent 回调要经过消息队列投递（实测落 300ms 左右），
        # 光靠它窗口还是会在桌面上待几帧。推流刚开始的这段时间改用 20ms 轮询兜底，
        # 一旦画面挂上或超时就自动停，平时不占 CPU。
        self.fast_tick = QTimer(self)
        self.fast_tick.setInterval(20)
        self.fast_tick.timeout.connect(self._fast_scan)
        self._fast_until = 0.0

        self._build_tray()
        self._bonjour_hint()

        # 默认把运行日志收起来：主界面一打开就是"左栏按钮 + 尽量大的画面"，
        # 需要看日志再点左栏的「显示运行日志」拉回来
        self._set_log_collapsed(True)

        # 启动就开自动清理看门狗：空闲时每 15 秒扫一次残留进程。
        # 这样手机上没正常断开、或者程序被强杀过，都不会留下下次连接的障碍。
        self.session.start_auto_watch()
        # 开机先清一遍历史残留（上一次运行遗留的托盘壳/蓝牙信标）；
        # 清完会立刻自动广播，不再另外挂一个固定延时的 auto_start
        QTimer.singleShot(200, self._startup_clean)

    def _auto_start(self):
        """自动开始投屏：把异常写进 ui.log，避免 pythonw 无控制台时"静默失败"看不到原因。

        是否同时录制完全按设置里的「打开时默认同时录制」来，默认是不录。
        """
        try:
            self.start(record=bool(self.cfg.get("record_by_default", False)))
        except Exception:
            import traceback
            Path(app_dir() / "ui.log").write_text(traceback.format_exc(), encoding="utf-8")
            raise

    # ---------------- 录制（外部 ffmpeg，可暂停） ----------------
    def _video_region(self):
        """算出画面区在屏幕上的物理像素区域，给 gdigrab 用。

        Qt 给的是逻辑像素，Windows 开了缩放时要乘 devicePixelRatio，
        否则录出来的画面会偏移/只录到一角。
        """
        box = self.video_box
        pt = box.mapToGlobal(box.rect().topLeft())
        dpr = self.devicePixelRatioF() or 1.0
        return (int(pt.x() * dpr), int(pt.y() * dpr),
                int(box.width() * dpr), int(box.height() * dpr))

    def _auto_start_record(self):
        """按设置自动开录（连上后延迟一会儿，等画面稳定、容器尺寸定型）。"""
        if not self._connected or self.recorder.is_recording():
            return
        if self.recorder.start(self._video_region()):
            self.log.appendPlainText("[录制] 已按设置自动开始录制")

    def record_now(self):
        """「开始录制」按钮：开始 → 暂停 → 继续 三态切换。"""
        if self.recorder.is_recording():
            self.recorder.pause()
            return
        if not self._connected:
            hook_log("点击开始录制 → 手机未连接，拒绝")
            QMessageBox.information(
                self, "还不能录制",
                "手机还没连上来，现在录会录到一段空画面。\n\n"
                "请先在手机上连上 AirMirror（控制中心 → 屏幕镜像），画面出来后再点「开始录制」。")
            return
        ok = self.recorder.resume(self._video_region()) if self.recorder.is_paused() \
            else self.recorder.start(self._video_region())
        if not ok:
            self.log.appendPlainText("[录制] 启动失败，检查 ffmpeg 路径和画面区大小")

    def stop_record(self):
        """「结束录制」：把这一段收尾成完整 mp4。"""
        self.recorder.stop()
        self.refresh_stats()

    def on_recorder_file(self, path: str):
        self.lb_file.setText(Path(path).name)
        self.lb_file.setToolTip(path)

    def on_recorder_state(self, state: str):
        """录制状态变化时刷新按钮与状态文案。"""
        self._rec_on = state in ("recording", "paused")
        if state == "recording":
            self.btn_rec.setText("⏸ 暂停录制")
            self.btn_stop_rec.setVisible(True)
        elif state == "paused":
            self.btn_rec.setText("▶ 继续录制")
            self.btn_stop_rec.setVisible(True)
        else:
            self.btn_rec.setText("● 开始录制")
            self.btn_stop_rec.setVisible(False)
        self.on_state("live" if self.session.is_running() else "idle")
        self.refresh_stats()

    def _startup_clean(self):
        """启动时静默清理一次历史残留，不打扰用户，只写日志。"""
        if self.session.is_running():
            return
        n = self.session._kill_all_quiet()
        if n:
            self.log.appendPlainText(f"[自动清理] 启动时清除 {n} 个历史残留进程")
        # GStreamer 插件缓存不存在时（换了目录、拷到新机器、手动删过），
        # uxplay 启动会先把插件目录完整扫一遍，实测 15 秒以上才开始广播。
        # 这不是卡死，提前说一声，别让用户以为程序挂了。
        try:
            import config as _cfg
            if not (_cfg.app_dir() / "runtime" / "gst-registry.bin").exists():
                self.log.appendPlainText(
                    "[首次预热] 正在重建投屏内核插件缓存，约 15 秒，只需一次；之后启动都是秒开")
        except Exception:
            pass
        # 清完立刻广播：原来固定再等 1.8 秒，等于白白让手机端多等 2 秒才看到设备。
        # 这里只留 200ms 让主窗口先画出来，剩下的都交给 uxplay 自己去初始化。
        if self.cfg.get("auto_start", True):
            QTimer.singleShot(200, self._auto_start)

    # ---------------- 画面嵌入 ----------------
    def _fast_scan(self):
        """推流开始阶段的高频兜底扫描：挂上了或超时就自己停。"""
        if self.embedder.embedded or not self.session.is_running() or time.time() > self._fast_until:
            self.fast_tick.stop()
            return
        self.try_embed()

    def try_embed(self):
        """把 uxplay 的视频窗口挂进 video_box。

        uxplay 的视频窗口只在开始推流后才创建，所以必须周期性尝试；
        真正的"不闪"由 winhook 的 WinEvent 回调和这里的 20ms 高频扫描共同保证。
        """
        if not self.session.is_running():
            # 没在投屏：把可能被误藏的画面窗口还回去，别让它"人间蒸发"
            self.watcher.restore_all()
            return
        if self.embedder.embedded:
            # 已挂上也要定期校正尺寸：窗口刚被 SetParent 时容器可能还没完成布局，
            # 或者用户拖动了窗口大小，这里负责把视频窗口重新对齐（自愈）
            self.embedder.fit()
            return
        # 优先用看门狗提前藏好的窗口（它已经被隐藏，必须显式把它挂进来）
        # 先按 uxplay 进程 pid 精确挑，挑不到再收任意 GST 窗口兜底
        # （托盘壳 uxplay-windows.exe 有可能把真正出画面的子进程另起一个 pid）
        early = self.watcher.take(self.session.pid) or self.watcher.take()
        if early:
            hook_log(f"take hwnd={early}，开始嵌入")
            if self.embedder.attach(self.session.pid, hwnd=early):
                hook_log(f"attach 成功 hwnd={early}")
                self.video_hint.hide()
                self.log.appendPlainText("[画面] 已嵌入 AirMirror 窗口")
                # 有画面了才算"投屏中"，状态文案和计时跟着刷新一次
                self.on_state("live")
                self.refresh_stats()
            else:
                hook_log(f"attach 失败 hwnd={early}")
                force_show(early)       # 挂不上就还回去，至少别让它消失
            return
        if self.embedder.attach(self.session.pid):
            self.video_hint.hide()      # 挂上了就把占位文字收掉
            self.log.appendPlainText("[画面] 已嵌入 AirMirror 窗口")
            self.on_state("live")
            self.refresh_stats()

    # ---------------- 全屏显示画面 ----------------
    @staticmethod
    def _wraps(widget, target) -> bool:
        """判断 widget 是不是 target 本身或它的某个祖先（用于全屏时保留画面栏）。"""
        p = target
        while p is not None:
            if p is widget:
                return True
            p = p.parent()
        return False

    def _collect_hide(self, layout, keep):
        """收集布局里除 keep 之外的所有控件（含嵌套子布局、QSplitter），全屏时统一隐藏。"""
        out = []
        for i in range(layout.count()):
            it = layout.itemAt(i)
            w = it.widget()
            if w is None:
                sub = it.layout()
                if sub is not None:
                    out.extend(self._collect_hide(sub, keep))
                continue
            if w is keep:
                continue
            if self._wraps(w, keep):
                # 这个控件是画面栏的"外壳"（分隔器、中间那层居中容器），不能整块藏掉，
                # 要钻进去只藏它里面除画面之外的内容
                out.extend(self._collect_hide_in(w, keep))
            else:
                out.append(w)
        return out

    def _collect_hide_in(self, widget, keep):
        """从一个"包含画面栏的容器"里，找出所有需要隐藏的兄弟控件。"""
        out = []
        if isinstance(widget, QSplitter):
            # 分隔器里装着三栏：逐个子控件判断，是要藏，还是要继续往里钻
            for j in range(widget.count()):
                sub_w = widget.widget(j)
                if sub_w is None or sub_w is keep:
                    continue
                if self._wraps(sub_w, keep):
                    out.extend(self._collect_hide_in(sub_w, keep))
                else:
                    out.append(sub_w)
        elif widget.layout() is not None:
            out.extend(self._collect_hide(widget.layout(), keep))
        return out

    def toggle_fullscreen(self):
        if self._fullscreen:
            self.exit_fullscreen()
        else:
            self.enter_fullscreen()

    def _exit_fullscreen_if_any(self):
        """Esc 或点悬浮按钮：优先退出"按显示器全屏"，没有的话再退"窗口内全屏"。"""
        if self._monitor_full:
            self.exit_monitor_fullscreen()
        elif self._fullscreen:
            self.exit_fullscreen()

    def _start_fs_hover(self):
        """进入全屏后开始盯着鼠标（只管光标，退出全屏按钮已按要求删除）。"""
        self._fs_last_pos = None       # 清空位置，下一轮视为"刚动过"
        self._fs_last_move = 0.0
        self._fs_arm = time.time()     # 记进屏时刻，做 1 秒静默期
        self._fs_hover.start()

    def _sync_cursor_hidden(self, hidden: bool) -> None:
        """屏幕全屏时隐藏 / 恢复鼠标光标。

        走过的弯路，别再踩：
        1) QApplication.setOverrideCursor(BlankCursor) —— 无效。鼠标下面是 uxplay
           进程的渲染窗口，光标形状由它决定，Qt 收不到 WM_SETCURSOR。
        2) 在画面上盖一层几乎透明的 layered 子窗口抢光标 —— 会让下面的 GL 渲染
           中断，画面直接卡住，已回滚，绝对不要再做。
        3) 自绘半透明光标 —— Windows 的光标位图对 alpha 不可靠，实测变成"全透明
           看不见"。用户已决定不要这个功能，恢复成"静止就完全隐藏"。

        现在用 SetCapture：鼠标输入捕获到 video_box（我们进程的窗口），光标才归
        Qt 管，BlankCursor 才生效；画面之上不叠任何东西，不影响渲染。
        """
        if os.name != "nt":
            return
        u = ctypes.windll.user32
        if hidden and not self._cursor_captured:
            try:
                hwnd = ctypes.c_void_p(int(self.video_box.winId()))
                u.SetCapture(hwnd)
                self._cursor_captured = True
                u.SetCursor(None)                       # 直接置空 = 不可见
                self.video_box.setCursor(Qt.BlankCursor)  # Qt 侧状态保持一致
            except Exception:
                self._cursor_captured = False
        elif not hidden and self._cursor_captured:
            try:
                u.ReleaseCapture()
            except Exception:
                pass
            self._cursor_captured = False
            self.video_box.unsetCursor()

    def _stop_fs_hover(self):
        """退出全屏：停轮询，并把光标恢复成系统标准箭头。"""
        self._fs_hover.stop()
        self._sync_cursor_hidden(False)

    def _tick_cursor(self):
        """轮询鼠标位置：静止 3 秒就把光标藏起来，一动立刻恢复。

        退出全屏的悬浮按钮已经删除，这里不再涉及任何控件显示逻辑。
        系统全屏时画面就是整块屏，鼠标不会"移出"，所以只能靠静止时长判断。
        """
        now = time.time()
        if not (self._fullscreen or self._monitor_full):
            self._fs_hover.stop()          # 已不在全屏，轮询没有意义
            return
        pos = QCursor.pos()
        if self._fs_last_pos is None or pos != self._fs_last_pos:
            self._fs_last_pos = pos
            self._fs_last_move = now
        idle = (now - self._fs_last_move) >= 3.0
        # 刚进全屏的 1 秒内先别藏，避免刚全屏光标就没了，看着像失灵
        if now - self._fs_arm < 1.0:
            idle = False
        # 只在"按显示器全屏"时藏光标；窗口内全屏还要操作标题栏，不藏
        self._sync_cursor_hidden(self._monitor_full and idle)


    # ---------- 按显示器全屏（系统全屏，铺满一整块屏） ----------
    def toggle_monitor_fullscreen(self):
        if self._monitor_full:
            self.exit_monitor_fullscreen()
        else:
            self.enter_monitor_fullscreen()

    def enter_monitor_fullscreen(self):
        """把窗口变成系统全屏，只占它当前所在的那块显示器。

        和"全屏"按钮的区别：这里会连窗口边框、标题栏、任务栏一起盖掉，
        等于整块屏幕只有投屏画面；多显示器时不会动另一块屏。
        进之前先记下窗口原来的位置尺寸，退出时原样还原。
        """
        if self._monitor_full:
            return
        # 先把左右两栏收起来，保证全屏状态下看到的是纯画面
        if not self._fullscreen:
            self.enter_fullscreen()
        self._normal_geometry = self.geometry()
        self._monitor_full = True
        # 记下要全屏到哪块屏：用窗口当前所在的屏，窗口在副屏就全屏副屏
        scr = self.screen()
        if scr is None:
            scr = QApplication.primaryScreen()
        # 先把窗口平移到这块屏，Qt 的 showFullScreen 只会作用于窗口所在的屏
        self.setGeometry(scr.geometry())
        self.showFullScreen()
        # 全屏后容器尺寸变化很大，立刻排一次，再补一次兜底
        QTimer.singleShot(0, self.embedder.fit)
        QTimer.singleShot(150, self.embedder.fit)
        self._start_fs_hover()             # 开始盯鼠标：静止就藏光标，一动就恢复

    def exit_monitor_fullscreen(self):
        """退出系统全屏：还原窗口位置和尺寸，并恢复左右两栏。"""
        if not self._monitor_full:
            return
        self._monitor_full = False
        self._stop_fs_hover()              # 不在全屏了，悬浮按钮和轮询一起收
        self.showNormal()
        if self._normal_geometry is not None:
            self.setGeometry(self._normal_geometry)
            self._normal_geometry = None
        # 再退出窗口内的铺满状态，把左右两栏恢复回来
        if self._fullscreen:
            self.exit_fullscreen()
        QTimer.singleShot(0, self.embedder.fit)
        QTimer.singleShot(150, self.embedder.fit)

    def _set_log_collapsed(self, collapsed: bool) -> None:
        """收起 / 展开右侧运行日志栏。

        收起后右栏只留 26px 宽的一条，画面立刻多出 300px 左右的宽度。
        宽度要在"壳"和"内层"两处同时改：Qt 布局会按可见子控件算最小宽度，
        只改壳的话内层仍撑着 300px，收不下去。
        """
        self._log_collapsed = bool(collapsed)
        self._right_col.setVisible(not collapsed)
        self.btn_log_toggle.setVisible(collapsed)
        if collapsed:
            self._right_col.setMinimumWidth(0)
            self.right_holder.setMinimumWidth(0)
            self.right_holder.setMaximumWidth(0)
            self.right_holder.setVisible(False)
            sizes = self.splitter.sizes()
            sizes[2] = 0
            self.splitter.setSizes(sizes)
        else:
            self.right_holder.setVisible(True)
            self._right_col.setMinimumWidth(300)
            self.right_holder.setMinimumWidth(300)
            self.right_holder.setMaximumWidth(460)
            sizes = self.splitter.sizes()
            sizes[2] = 330
            self.splitter.setSizes(sizes)
        # 画面区宽度变了，嵌入窗口要马上跟着重排
        QTimer.singleShot(0, self.embedder.fit)
        QTimer.singleShot(120, self.embedder.fit)

    def enter_fullscreen(self):
        """画面放大：收起左右两栏，让投屏画面铺满 AirMirror 窗口本身。

        注意这里**不改窗口模式**（不调 showFullScreen），所以不会占满整个屏幕，
        只是把应用窗口内部的空间全给画面；窗口边框、托盘、快捷键都照常。
        画面本身的等比缩放仍由 GStreamer 负责，不会拉伸变形。
        """
        if self._fullscreen:
            return
        self._fullscreen = True
        self._hidden_widgets = self._collect_hide(self._root_layout, self.video_box)
        for w in self._hidden_widgets:
            w.hide()
        self._root_layout.setContentsMargins(0, 0, 0, 0)
        self._root_layout.setSpacing(0)
        # 中间那栏里原本是"留白 : 画面(8) : 留白"，全屏时把留白清零，画面吃满
        self._mid_layout.setStretch(0, 0)
        self._mid_layout.setStretch(1, 1)
        self._mid_layout.setStretch(2, 0)
        # 0ms 时容器尺寸未必算完，再补一次兜底（真正对齐由 Resize 事件负责）
        QTimer.singleShot(0, self.embedder.fit)
        QTimer.singleShot(120, self.embedder.fit)
        self._start_fs_hover()             # 全屏期间轮询鼠标，移入画面显示退出按钮

    def exit_fullscreen(self):
        if not self._fullscreen:
            return
        self._fullscreen = False
        for w in self._hidden_widgets:
            w.show()
        self._hidden_widgets = []
        self._root_layout.setContentsMargins(18, 16, 18, 16)
        self._root_layout.setSpacing(14)
        # 恢复"留白 : 画面 : 留白" = 1 : 8 : 1 的居中比例
        self._mid_layout.setStretch(0, 1)
        self._mid_layout.setStretch(1, 8)
        self._mid_layout.setStretch(2, 1)
        # 全屏恢复时上面的 show() 会把日志栏一并显示出来，
        # 如果用户本来把日志收起了，这里要按原状态收回去
        self._set_log_collapsed(self._log_collapsed)
        # 退出全屏后悬浮按钮立刻消失，轮询也停掉
        self._stop_fs_hover()
        QTimer.singleShot(0, self.embedder.fit)
        QTimer.singleShot(120, self.embedder.fit)

    def eventFilter(self, obj, ev):
        """画面的双击进/出全屏，以及在画面容器尺寸变化时立刻重排嵌入窗口。

        为什么必须捕获 Resize：进出全屏后容器的宽高是 Qt 异步算出来的，
        QTimer.singleShot(0) 触发时容器往往还是旧尺寸，按旧尺寸算出来的
        视频窗口会溢出新容器（被裁掉一部分，看起来就是"画面不对/被切"）。
        容器真正改完尺寸时一定会有 Resize 事件，在这里补一次 fit 最可靠。
        """
        if obj is self.video_box:
            if ev.type() == QEvent.MouseButtonDblClick:
                self.toggle_fullscreen()
                return True
            if ev.type() == QEvent.Resize:
                self.embedder.fit()
                return False
        return super().eventFilter(obj, ev)

    def resizeEvent(self, e):
        """窗口缩放时让嵌入的画面跟着等比铺满。"""
        super().resizeEvent(e)
        try:
            self.embedder.fit()
            if self.video_hint.isVisible():
                self.video_hint.setGeometry(0, 0, self.video_box.width(), self.video_box.height())
        except Exception:
            pass

    def confirm_stop(self):
        """停止投屏。录制改由外部 ffmpeg 完成后，不再需要"去手机上正常断开"。

        ffmpeg 收到 q 就会写完 moov 立刻落盘，所以这里可以放心直接结束内核。
        """
        # 先把录制收尾（会阻塞很短一会儿等 ffmpeg 写完索引），再关内核
        if self.recorder.is_recording() or self.recorder.is_paused():
            self.recorder.stop()
            self.log.appendPlainText("[录制] 已结束当前录制并保存")
        self._stop_pending = False
        self.session.force_kill()
        self.lb_state.setText("已停止投屏")
        self.log.appendPlainText("[提示] 已停止投屏")

    def clean_zombies(self):
        """手动清理：解决"第一次连必断"、"手机搜不到设备"这类残留问题。"""
        if self.session.is_running():
            QMessageBox.warning(self, "正在投屏", "请先停止当前投屏，再清理僵尸连接。")
            return
        self.log.appendPlainText("开始清理僵尸连接…")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            report = self.session.cleanup_zombies()
        finally:
            QApplication.restoreOverrideCursor()
        self.log.appendPlainText(f"清理完成：{report}")

    def _apply_topmost(self):
        """把主窗口按设置压到最上层 / 取消置顶。

        用 Win32 的 SetWindowPos 而不是 Qt 的 WindowStaysOnTopHint：
        后者要重建原生窗口，会让已经挂进来的视频子窗口脱离容器。
        """
        try:
            HWND_TOPMOST = -1
            HWND_NOTOPMOST = -2
            SWP_NOSIZE = 0x0001
            SWP_NOMOVE = 0x0002
            target = HWND_TOPMOST if self.cfg.get("topmost", True) else HWND_NOTOPMOST
            ctypes.windll.user32.SetWindowPos(
                int(self.winId()), target, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE)
        except Exception:
            pass

    def start(self, record: bool):
        out = Path(self.cfg.get("output_dir") or ".")
        try:
            free_gb = shutil.disk_usage(out if out.exists() else out.parent).free / (1024 ** 3)
            if free_gb < float(self.cfg.get("min_free_gb", 2.0)):
                QMessageBox.warning(self, "磁盘空间不足",
                                    f"{out} 剩余 {free_gb:.1f} GB，低于设定阈值，录制可能中断。")
        except Exception:
            pass
        # 永远让 uxplay 只投屏、不带 -mp4：录制改由外部 ffmpeg 完成，才能随便暂停
        err = self.session.start(self.cfg, False)
        if err:
            QMessageBox.critical(self, "启动失败", err)
        else:
            # uxplay 只负责投屏，录制交给外部 ffmpeg；这里记下"连上后要不要自动开录"
            self._auto_record = bool(record)
            self._rec_on = False
            # 新会话开始，手机还没连上来；等握手日志出现再把状态切成"投屏中"
            self._connected = False
            # 新一轮投屏开始，清掉上一轮遗留的"待嵌入"窗口记录
            self.watcher.restore_all()
            # 接下来 60 秒内开启 20ms 高频扫描，抢在画面窗口刚冒头时把它收进容器
            self._fast_until = time.time() + 60
            self.fast_tick.start()
            # 设置里的"投屏窗口置顶"在这里真正落地
            self._apply_topmost()

    def on_state(self, s: str):
        # 是否在录制：以外部录屏器的真实状态为准，不再靠配置猜
        rec_live = self.recorder.is_recording()
        rec_paused = self.recorder.is_paused()
        live_txt = "投屏中 · 录制中" if rec_live else (
            "投屏中 · 录制已暂停" if rec_paused else "投屏中 · 仅投屏")
        live_chip = ("已运行", ACCENT)
        # 进程在跑但手机还没连进来：这是"等待连接"，不是"投屏中"
        if s == "live" and not self._connected:
            live_txt = "等待手机连接"
            live_chip = ("等待中", MUTED)
        map_ = {
            "idle": ("等待开始", "未连接", MUTED),
            "starting": ("正在启动…", "启动中", ACCENT),
            "live": (live_txt, "已运行", ACCENT),
            "need_client_stop": ("正在停止…", "收尾中", "#E5A04D"),
            "stopping": ("正在收尾…", "停止中", ACCENT),
        }
        txt, chip, color = map_.get(s, ("未知", "未知", MUTED))
        if s == "live":
            # 用前面算好的文案与状态色（未连接时是"等待手机连接 / 等待中"）
            txt = live_txt
            chip, color = live_chip
        self.lb_state.setText(txt)
        # 会话结束：把画面窗口还回桌面，并恢复占位提示
        if s == "idle":
            self._connected = False       # 会话结束，连接状态清零
            try:
                # 先退出旋转模式，否则抓帧线程会对着一个已经不存在的窗口空转
                self.embedder.detach()
            except Exception:
                pass
            self.video_hint.show()
            self.video_hint.setGeometry(0, 0, self.video_box.width(), self.video_box.height())
        self.chip.setText(chip)
        self.chip.setStyleSheet(
            f"color:{color}; border:1px solid {color}; border-radius:11px; padding:3px 10px; font-size:12px;")
        # 左栏已经没有"开始投屏"按钮了：启停只走托盘菜单，状态只体现在顶部角标和文案里。
        # 录制按钮的可用性/文案由 on_recorder_state 负责，这里不覆盖。

    def on_rec(self, path: str):
        """兼容旧信号：内核不再自己写 mp4，这里只把路径记下来。"""
        self.rec_path = path

    def on_log(self, line: str):
        # GStreamer 的总线调试信息（每条 sink element 都刷一行）纯噪音，
        # 会把真正有用的握手/报错挤没，直接丢掉
        if line.startswith("GStreamer h264 bus message") or line.startswith("GStreamer h265 bus message"):
            return
        if line.startswith("[RES] "):
            # 分辨率行不写进日志区，只用来记录源画面比例（手机横/竖会变）
            try:
                w, h = line[6:].split("x")
                w, h = int(w), int(h)
                self.embedder.set_source(w, h)
                self.embedder.fit()      # 分辨率变了（手机横竖切换）立刻重排
            except Exception:
                pass
            return
        # 判断手机真正连上来了没有：uxplay 没客户端时也会把管线跑起来并建窗口，
        # 所以不能拿"进程在跑"或"窗口存在"当连接判据，只能看握手日志。
        if not self._connected and ("Begin streaming to GStreamer" in line
                                    or "Client:" in line
                                    or "Received video streaming performance info" in line):
            self._connected = True
            self.log.appendPlainText("[连接] 手机已连上，开始收流")
            self.on_state("live")
            self.refresh_stats()
            # 设置里勾了"打开时默认同时录制"：等画面出现再开录，避免录到空窗口
            if self._auto_record and not self.recorder.is_recording():
                QTimer.singleShot(1500, self._auto_start_record)
        # 日志进缓冲，由 _flush_log 每 80ms 一次性写入文本框。
        # 投屏刚连上时 GStreamer 会连刷几十行，逐行 appendPlainText 会让界面明显卡顿。
        self._log_buf.append(line)
        if len(self._log_buf) >= 300:      # 缓冲太大先吐一次，避免积压
            self._flush_log()

    def _flush_log(self):
        """把缓冲里的日志一次性写进文本框（多行一次插入只重排一次）。"""
        if not self._log_buf:
            return
        text = "\n".join(self._log_buf)
        self._log_buf.clear()
        self.log.appendPlainText(text)

    def on_finished(self, final: str):
        """内核进程结束：录制不归它管了，这里只把界面收拾干净。"""
        if self.recorder.is_recording() or self.recorder.is_paused():
            # 内核意外退出（手机断开）时，ffmpeg 还在录黑屏，必须一起收掉
            self.recorder.stop()
        self._connected = False
        self._auto_record = False
        if final:
            self.lb_file.setText(Path(final).name)
            self.log.appendPlainText(f"[录制] 内核产出的文件：{final}")
        self.lb_rec.setText("录制时长 00:00:00")

    def refresh_stats(self):
        """每秒刷新：没连上写"等待连接"，连上后按录制状态区分。"""
        rec = self.recorder
        if self.session.is_running():
            if not self._connected:
                self.lb_rec.setText("等待手机连接…")
            elif rec.is_recording():
                # mp4 带 faststart，中途字节数是缓存的，显示出来只会误导，
                # 这里只报时长；真实大小在暂停/结束后看文件
                self.lb_rec.setText(f"● 录制中 {human_time(rec.elapsed())}")
                self.lb_file.setText(Path(rec.cur_path()).name if rec.cur_path() else self.lb_file.text())
            elif rec.is_paused():
                self.lb_rec.setText(
                    f"已暂停（已录 {human_time(rec.elapsed())}），点「继续录制」接着录")
            else:
                self.lb_rec.setText(
                    f"已投屏 {human_time(self.session.elapsed())}    （未录制）")
        elif rec.is_recording() or rec.is_paused():
            self.lb_rec.setText(f"录制中 {human_time(rec.elapsed())}")

    # ---------------- 杂项 ----------------
    def open_dir(self):
        d = self.cfg.get("output_dir") or ""
        if os.name == "nt" and d:
            try:
                # 刚装好还没录过时目录不存在，直接 startfile 会报错，先建出来
                Path(d).mkdir(parents=True, exist_ok=True)
                os.startfile(d)  # noqa: 仅 Windows 可用
            except Exception as e:
                self.log.appendPlainText(f"[提示] 打不开录制目录 {d}：{e}")
        else:
            self.log.appendPlainText(f"录制目录：{d}")

    def open_settings(self):
        if SettingsDialog(self.cfg, self).exec():
            # 能立刻生效的项先应用掉，其余说明清楚要重启
            self._apply_topmost()
            self.log.appendPlainText(
                "设置已保存。设备名 / 录制目录 / 画质 / 音频 会在下次开始投屏时生效；"
                "投屏窗口置顶已立即应用")

    def _bonjour_hint(self):
        """没有 Bonjour 时 iPhone 根本发现不了这台电脑，提前说清楚。"""
        if os.name != "nt":
            return
        try:
            out = subprocess.run(["sc", "query", "Bonjour Service"], capture_output=True,
                                 text=True, encoding="mbcs", errors="ignore", timeout=3,
                                 creationflags=config.NO_WINDOW)
            if "RUNNING" not in out.stdout:
                self.log.appendPlainText("[提示] Bonjour 服务未在运行，iPhone 可能搜不到本机。"
                                         "请安装 uxplay-windows 自带的 Bonjour 组件。")
        except Exception:
            self.log.appendPlainText("[提示] 未能确认 Bonjour 服务状态，若手机搜不到设备请先装 Bonjour。")

    def _build_tray(self):
        self.tray = QSystemTrayIcon(QIcon(logo_pixmap()), self)
        self.tray.setToolTip("AirMirror")
        m = QMenu()
        a_show = QAction("显示窗口", self)
        a_show.triggered.connect(self.showNormal)
        # 托盘里不做「开始投屏」也不做「停止」：开程序就投屏，关窗口就是停止。
        # 这样只有一条明确的路径，不会出现"点了停止却还在后台跑"的困惑。
        a_dir = QAction("打开录制目录", self)
        a_dir.triggered.connect(self.open_dir)
        a_quit = QAction("退出", self)
        a_quit.triggered.connect(self.close)
        for a in (a_show, a_dir):
            m.addAction(a)
        m.addSeparator()
        m.addAction(a_quit)
        self.tray.setContextMenu(m)
        self.tray.activated.connect(lambda r: self.showNormal() if r == QSystemTrayIcon.Trigger else None)
        self.tray.show()

    def closeEvent(self, e):
        # 关窗口 = 停止投屏：先把录制收尾（ffmpeg 写完索引），再把内核进程杀掉。
        # 这是现在唯一的"停止"入口，所以必须保证顺序和兜底都在。
        # 若是在屏幕全屏里直接关窗，先把光标接管层撤掉，别把光标锁在不可见状态
        try:
            self._sync_cursor_hidden(False)
        except Exception:
            pass
        # 日志是批量写入的，关窗前把缓冲里剩下的几行补上，别丢
        try:
            self._flush_log()
        except Exception:
            pass
        try:
            self.confirm_stop()
        except Exception:
            pass
        # 兜底：万一 confirm_stop 中途抛错，这里再确认一次没有野 ffmpeg 在录屏
        try:
            self.recorder.shutdown()
        except Exception:
            pass
        # 先解绑，否则宿主窗口销毁会连带把视频窗口拆掉，进程可能收尾异常
        try:
            self.embedder.detach()
        except Exception:
            pass
        # 停掉窗口看门狗，并把还没嵌入就被藏起来的窗口放回去
        try:
            self.watcher.stop()
        except Exception:
            pass
        self.session.shutdown()
        # uxplay 会另起 uxplay-bluetooth-beacon.exe，只杀主进程它们会留在后台，
        # 关窗口时一并清掉，避免下次启动还占着蓝牙/端口
        try:
            n = self.session._kill_all_quiet()
            if n:
                self.log.appendPlainText(f"[退出] 已清理 {n} 个残留进程")
        except Exception:
            pass
        # 托盘图标要显式隐藏，否则程序退出后可能留一个残影图标
        try:
            self.tray.hide()
        except Exception:
            pass
        QApplication.quit()
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # 关窗后留在托盘
    cfg = config.load()
    w = MainWindow(cfg)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
