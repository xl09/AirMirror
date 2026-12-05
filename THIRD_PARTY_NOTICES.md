# 第三方组件与许可

本项目（AirMirror 壳）以 **GPL-3.0-or-later** 分发，原因是在同一个产品里整合了以 GPL 授权的 UxPlay。发布 `dist` 目录（二进制分发）时，请确保本文件、`LICENSE` 与源代码获取地址一并提供给接收者。

## 组件清单

| 组件 | 版本 | 许可 | 在本项目中的角色 | 源码 |
|---|---|---|---|---|
| UxPlay | 1.73.6 | GPL-3.0-or-later | AirPlay 接收/解码核心，`runtime/uxplay-win/uxplay-windows.exe`（Windows 托盘壳 + 内嵌 GStreamer） | https://github.com/FDH2/UxPlay |
| GStreamer | 1.28.1（随 UxPlay 内嵌） | LGPL-2.1-or-later（部分插件为 GPL） | 视频解码与渲染（`glimagesink`） | https://gstreamer.freedesktop.org/ |
| ffmpeg | MSYS2 mingw64 构建 | LGPL-2.1-or-later / GPL 视编译选项 | 抓屏录制（`gdigrab` + `libx264` + `dshow`） | https://ffmpeg.org/ |
| PySide6 / Qt | 6.x | LGPL-3.0（Qt for Python 为 LGPLv3） | GUI 框架 | https://www.qt.io/ |
| Python | 3.13 | PSF-2.0 | 运行时 | https://www.python.org/ |

## 分发注意

1. **必须提供源代码。** 本项目源代码：https://github.com/xl09/AirMirror 。GPL-3.0 第 6 条要求二进制分发时提供对应源码的获取方式。
2. **不得附加额外限制。** 再分发 `dist` 时不能加装使用限制、收费授权或 DRM。
3. **UxPlay 与本项目不可拆分授权。** 因静态整合/同产品分发，整体按 GPL-3.0-or-later 处理。
4. **ffmpeg 为独立进程调用。** 通过命令行调用独立可执行文件，通常视为聚合（aggregate），不改变本项目自身的许可判断，但随包分发的 ffmpeg 仍需遵守其自身许可（保留版权声明与许可文本）。
5. **Apple / AirPlay 相关商标**归 Apple Inc. 所有，本项目与 Apple 无关联；AirPlay 接收功能依赖社区实现，不含任何 Apple 授权代码。
