# AirMirror · iPhone 投屏到 Windows（边看边录）

把 iPhone 屏幕无线投到 PC 上看，需要时把**画面区**录成 MP4。窗口是 PySide6 写的壳，AirPlay 接收交给成熟开源内核 [UxPlay](https://github.com/FDH2/UxPlay) 的 Windows 版（`uxplay-windows.exe`），录制交给外置 `ffmpeg.exe` 的 `gdigrab` 抓屏。

## 它怎么工作

```
iPhone ──AirPlay(H.264 + AAC)──► uxplay-windows.exe（接收 / 解码 / 显示）
                                      │  视频渲染窗口（GStreamer GL 子窗口）
                                      ▼
                           嵌入进 AirMirror 的画面区
                                      │
                            ffmpeg -f gdigrab 抓这块矩形
                                      ▼
                          recordings\AirMirror_时间戳.mp4
```

三件事分得很清：

- **AirPlay 协议**（含 FairPlay 加密握手）解不出来，交给 UxPlay 内核，它是 **GPL-3.0-or-later**，有传染性，本项目据此同样按 GPL-3.0 分发。
- **进程托管、窗口嵌入、状态机、磁盘与收尾**，是这层壳自己写的（`runner.py` / `embed.py` / `main.py`）。
- **编码**，交给 ffmpeg。早期版本试过让 uxplay 用 `-mp4` 零转码直封，但 Windows 托盘壳不认这个参数，而且直封只能拿到原始流、拿不到"窗口里实际看到的画面"，所以改成抓屏重编码。

## 功能

| 功能 | 说明 |
|---|---|
| 自动开始投屏 | 程序启动后自动拉起 uxplay，手机在「屏幕镜像」里立刻能看到设备 |
| 开始 / 暂停 / 继续 / 结束录制 | 暂停会正常收尾当前分段（moov 完整），继续则另起一段 |
| 全屏 | 窗口内的「全屏」，只留画面区；Esc / F11 / 双击画面切换 |
| 屏幕全屏 | 铺满整块显示器（F11 也是这个），全屏时静止 3 秒自动隐藏鼠标 |
| 运行日志 | 默认收起，点标题栏展开；日志按 80ms 批量刷新，不刷屏不吃 CPU |
| 清理连接 | 一键杀掉残留的 uxplay 进程，处理"连不上/连了黑屏" |
| 托盘 | 显示窗口 / 退出。关窗即停止投屏与录制，不留后台孤儿进程 |

## 文件说明

| 文件 | 作用 |
|---|---|
| `main.py` | 入口：主窗口、设置页、全屏与光标、托盘、状态刷新 |
| `runner.py` | uxplay 进程托管：拼参数、写参数文件、抓日志、注入 GStreamer 缓存环境变量 |
| `embed.py` | 把 uxplay 的视频子窗口嵌进画面区，并按容器尺寸持续对齐（防裁切） |
| `recorder.py` | ffmpeg 抓屏录制：分段、暂停、收尾、磁盘统计 |
| `winhook.py` | WinEvent 钩子，等 uxplay 的视频窗口出现再接管 |
| `config.py` | 配置读写、路径便携化、画质档位表 |
| `build.ps1` | 一键打包成 exe（6 步，含缓存预热） |
| `runtime/` | `uxplay-win/`（接收端）、`ffmpeg/`（录制端）、`gst-registry.bin`（插件缓存） |

## 跑起来

**1. 准备 runtime**

- `runtime\uxplay-win\` 放 uxplay-windows 的便携包（内含 `uxplay-windows.exe` 与整个 `lib\gstreamer-1.0`）
- `runtime\ffmpeg\ffmpeg.exe` 及配套 DLL（打包脚本会用 `collect_ffmpeg.py` 自动收集）
- 机器上要装 **Bonjour**。没有它，iPhone 的「屏幕镜像」列表里根本不会出现这台电脑——这是最常见的一个坑

**2. 打包**

```powershell
cd D:\AirMirror
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

产物在 `dist\AirMirror\`，整个目录拷到任意位置双击 `AirMirror.exe` 即可（配置跟着走，见下）。直接跑源码也行：`pip install -r requirements.txt` 后 `python main.py`。

**3. 投屏**

PC 用**网线**接路由器、iPhone 连同一路由的 5GHz → 打开 AirMirror → iPhone 控制中心 →「屏幕镜像」→ 选 `AirMirror` → 需要录像就点「● 开始录制」。

## 配置（`config.json`）

配置文件放在 exe 同级目录，便携式：整个文件夹搬走，配置跟着走。

**里面的路径都是相对路径**，相对于程序目录解析，和当前工作目录无关：

```json
{
  "uxplay_path": "runtime/uxplay-win/uxplay-windows.exe",
  "ffmpeg_path": "",
  "output_dir": "recordings",
  "server_name": "AirMirror",
  ...
}
```

- 相对路径按**程序目录**展开，不看你从哪个目录启动
- 留空表示自动探测（`runtime\` 下找 uxplay、`runtime\ffmpeg\` 下找 ffmpeg）
- 想录到别的盘，填绝对路径（如 `E:/录像`），这种路径不会被改写成相对路径
- 程序目录内的绝对路径，存盘时会自动折成相对路径，所以拷到别的电脑不用改配置

## 为「录游戏」和「打得开就快」做的几个具体选择

- **GStreamer 插件缓存。** uxplay 每次冷启动要全量扫描 386MB 的插件目录，实测到 mDNS 广播要 **17.6 秒**；把 `GST_REGISTRY` 指到预生成的 `runtime\gst-registry.bin` 后是 **0.46 秒**。打包脚本会在产物目录就地预生成这份缓存（约 25 秒，只做一次）。
- **实测启动耗时**（打包版）：主窗口 0.31s、uxplay 进程 1.24s、到 mDNS 广播 0.5~0.9s，空闲 CPU ≈ 0%。
- **抓屏而不是转封装。** 好处是录下的就是屏幕上看得到的画面（含全屏、置顶、任何覆盖层）；代价是要过一次 libx264（`veryfast` + `crf 20`，3050 上 1080p30 占用很低）。
- **一个分段一个文件。** 文件名带时间戳，暂停/继续自动分段，按"局"切分，不用事后找时间点。
- **尺寸对齐。** `glimagesink` 收到新流时会自己把窗口改成视频原始分辨率，壳每 400ms 读一次真实窗口尺寸，差超过 1px 就重新对齐，避免画面底部被容器裁掉。
- **温和收尾。** 停止录制先给 ffmpeg 发 `q` 让它写完索引再兜底 kill；停止投屏也是先请 uxplay 自己退，2.5 秒不退才强杀。
- **磁盘预警。** 剩余低于 `min_free_gb`（默认 2GB）先警告，别让一局录到一半断掉。
- **安静的子进程。** 所有 `tasklist`/`taskkill`/`ffmpeg` 调用都带 `CREATE_NO_WINDOW`，配合 `--noconsole` 打包，全程不闪黑框。

## 录制参数（`recorder.py`）

```
ffmpeg -f gdigrab -framerate 30 -offset_x X -offset_y Y -video_size WxH -i desktop
       [-f dshow -i audio=麦克风]
       -c:v libx264 -preset veryfast -crf 20 -pix_fmt yuv420p -r 30
       [-c:a aac -b:a 192k -shortest]
       -movflags +faststart 输出.mp4
```

输出到 `recordings\AirMirror_YYYYmmdd_HHMMSS.mp4`，分段后缀 `_p2`、`_p3`。

## 已知限制

1. **最高 60fps。** AirPlay 镜像没有 120Hz 通道，ProMotion 上的 120fps 游戏录下来就是 30fps（当前录制固定 30fps）。
2. **声音只能走麦克风。** 本机没有"立体声混音"回环设备，录进去的是麦克风收到的声音。要游戏原声，得先装虚拟声卡并把输出路由过去。
3. **录制分辨率锁定在开始那一刻。** 中途切屏幕全屏，继续录还是原来的画面区大小，需要暂停后重新开始。
4. **DRM 内容黑屏。** Netflix、Apple TV 这类受保护视频录出来或显示都是黑的，游戏和普通 App 不受影响。
5. **4K 要网线。** 「4K 30fps」档会开 `-h265`，但 iPhone 一般只在极稳链路下才肯发 4K，Wi-Fi 下大概率回落 1080p。
6. **窗口比例。** iPhone 是 19.5+:9，画面和录像都保持原始比例，显示器上会有黑边，正常。

## 排错

| 现象 | 处理 |
|---|---|
| 手机镜像列表里没有这台电脑 | Bonjour 没装/没运行；防火墙放行 UDP 5353 与 uxplay 的 UDP+TCP 端口 |
| 首次启动明显变慢（十几秒） | `runtime\gst-registry.bin` 不存在或路径变了，缓存失效。重跑一次 `build.ps1` 预热，或把整个目录加进杀毒软件排除项 |
| 有窗口但黑屏 | 设置里「额外参数」填 `-avdec` 强制软件解码，先确认能出画 |
| 画面底部被裁 | 旧版本问题，现已按真实窗口尺寸每 400ms 对齐；若复现请记录分辨率 |
| 录制文件打不开 | 多为强杀导致索引缺失，已改为先 `q` 后 kill；仍复现就检查磁盘剩余 |
| 卡顿掉帧 | 确认 PC 有线、手机 5GHz；关掉占带宽的下载/同步 |
| 连不上、连了没反应 | 点「清理连接」，然后重新打开程序 |

## 依赖与许可

- 界面：`PySide6>=6.6`（唯一的第三方 Python 依赖，其余全用标准库）
- 接收端：UxPlay 1.73.6 + 内嵌 GStreamer 1.28.1 —— **GPL-3.0-or-later**
- 录制端：ffmpeg（本机取自 MSYS2 mingw64 构建，`gdigrab` + `dshow` 必需）
- 本项目因静态整合 UxPlay，整体以 **GPL-3.0-or-later** 分发；分发 `dist` 时请一并保留本文件与许可声明。
