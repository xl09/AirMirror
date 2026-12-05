# AirMirror · iPhone 投屏到 Windows（边看边录）

一个可运行的 Windows 桌面程序。把 iPhone 屏幕无线投到 PC 上看，同时**原样**把画面和声音录成 MP4——不重编码，所以录下来的画质就是 iPhone 发出来的画质。

## 它怎么工作

```
iPhone ──AirPlay(H.264 1080p60 + AAC)──► uxplay.exe（接收/解码/显示）
                                          └─► -mp4 直接封装成 MP4（copy，零转码）
AirMirror.exe  ←── 只管"什么时候起、录到哪、文件多大"这一层
```

分工很明确：AirPlay 协议解不出来（FairPlay 加密），这部分交给 GPLv3 的开源内核 [UxPlay](https://github.com/FDH2/UxPlay)；界面、录制目录、磁盘与状态管理、托盘和收尾逻辑，是这个程序自己写的。

## 文件说明

| 文件 | 作用 |
|---|---|
| `main.py` | 入口：主窗口、设置页、托盘、状态刷新 |
| `runner.py` | uxplay 进程托管：拼参数、抓日志、扫录制文件、温和收尾 |
| `config.py` | 配置读写 + 画质档位表（配置跟着 exe 走，便携） |
| `build.ps1` | 一键打包成 exe |
| `runtime/` | 放 `uxplay.exe` 与 Bonjour 的地方 |

## 三步跑起来

**1. 准备接收端**
按 `runtime/README.txt` 把 uxplay.exe 放进去（推荐直接用 uxplay-windows 的 portable 包），并安装 Bonjour。**没有 Bonjour，iPhone 的「屏幕镜像」列表里根本不会出现这台电脑**——这是新手最常踩的坑。

**2. 打包**
```powershell
cd D:\Hikiot\AirMirror\AirMirror
powershell -ExecutionPolicy Bypass -File .\build.ps1
```
产物在 `dist\AirMirror\`，双击 `AirMirror.exe`。想直接跑源码也行：`pip install -r requirements.txt && python main.py`。

**3. 录游戏**
- PC 用**网线**接路由器，iPhone 连同一路由器的 5GHz（这一条决定延迟和掉帧）
- 点「开始投屏 + 录制」→ iPhone 控制中心 →「屏幕镜像」→ 选 `der包投屏`
- 打完一局，点「停止并保存」。文件落在 `D:\Hikiot\AirMirror\recordings\2026-12-04_19-30-00.1.H264.AAC.mp4`

## 为"录游戏"做的几个具体选择

- **`-mp4` 直封，不转码。** H.264 与 AAC 从手机进来时就被 mp4mux 装进容器，画面零损失，CPU 只花在解码显示上。你 3050 走 d3d11 硬解，录 1080p60 时 CPU 基本感觉不到。
- **一个会话一个文件。** 文件名带时间戳，开局连、收局停，天然按"局"切分，不用事后找时间点。
- **参数固定走 d3d11videosink。** 不附加任何属性，这样它自带 `Alt+Enter` 全屏切换——投屏窗口上按一下就满屏，再按一下回来。
- **温和收尾。** 停止时先给子进程发 `CTRL_BREAK`、等 2.5 秒再强杀，尽量让 mp4 把 moov 头写完整。
- **磁盘预警。** 剩余低于阈值（默认 2 GB）先弹警告，别让一局录像录到一半断掉。

## 已知限制（都是协议本身带来的，不是程序 bug）

1. **最高 60fps。** AirPlay 镜像没有 120Hz 通道，ProMotion 手机上的 120fps 游戏，录下来就是 60fps。
2. **4K 要网线。** 程序里的「4K 30fps」档会开 `-h265` 走 HEVC，但 iPhone 一般只在有线/极稳的链路下才肯发 4K。Wi-Fi 下大概率仍回落到 1080p。
3. **DRM 内容会黑屏。** 苹果对受保护视频做了加密，Netflix、Apple TV 这类录出来是黑的。游戏、系统界面、普通 App 不受影响。
4. **麦克风不进录像。** 录进去的是手机的 App 音频（AAC）。游戏语音、实况解说想一起收，需要另外用 OBS 抓麦克风。
5. **窗口比例。** iPhone 是 19.5:9，投屏窗口和 MP4 都保持原始比例，PC 显示器上会有上下黑边，这是正常的。

## 排错

| 现象 | 处理 |
|---|---|
| 手机镜像列表里没有这台电脑 | Bonjour 没装 / 没运行；防火墙放行 UDP 5353 与 uxplay 的三个 UDP+TCP 端口 |
| 有窗口但黑屏没画面 | 显卡解码插件问题，设置里「额外参数」填 `-avdec` 强制软件解码，先确认能出画再调回来 |
| 停止后 MP4 打不开 | 大概率是被强杀导致 moov 缺失。习惯上先在手机上点「停止镜像」，等 3 秒再点程序里的停止 |
| 卡顿、掉帧 | 换 1080p30 档；确认 PC 是有线；关掉占带宽的下载/同步 |

## 后面可以加的（按需要点单）

- 无损裁切：`ffmpeg -ss 00:30 -to 02:10 -i x.mp4 -c copy out.mp4`，几秒切出精彩片段
- 自动生成封面缩略图 + 记录到 `index.csv`（时间、时长、体积、画质档）
- OBS 联动：用 UxPlay 的 `-vrtp` 把裸流推给 OBS，做直播而不是录像
