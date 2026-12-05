# AirMirror 一键打包脚本（Windows PowerShell）
# 用法：  powershell -ExecutionPolicy Bypass -File D:\AirMirror\build.ps1
# 产物：  D:\AirMirror\dist\AirMirror\   整个文件夹拷走即可运行
#
# 设计取舍：
#   * 用 onedir（目录模式）而不是 onefile：启动快、杀软误报少，
#     而且体积大头是 uxplay 运行时（386MB）和 ffmpeg（167MB），
#     压进单文件只会让每次启动都解压一遍，纯浪费。
#   * runtime 不进 _internal，而是复制到 exe 同级目录：
#     程序里的 config.app_dir() 就是按"exe 同级"找 runtime、config.json、recordings。

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

$py = Join-Path $here ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "没找到虚拟环境：$py" }

Write-Host "[1/6] 生成图标 app.ico ..." -ForegroundColor Cyan
& $py make_icon.py

Write-Host "[2/6] 收集 ffmpeg 及其 DLL ..." -ForegroundColor Cyan
if (-not (Test-Path ".\runtime\ffmpeg\ffmpeg.exe")) {
    & $py collect_ffmpeg.py
} else {
    Write-Host "  已存在 runtime\ffmpeg\ffmpeg.exe，跳过"
}

Write-Host "[3/6] 语法检查 ..." -ForegroundColor Cyan
& $py -m py_compile main.py runner.py embed.py winhook.py recorder.py config.py
if ($LASTEXITCODE -ne 0) { throw "源码有语法错误，先修好再打包" }

Write-Host "[4/6] 清理旧产物 ..." -ForegroundColor Cyan
foreach ($d in @(".\build", ".\dist")) {
    if (Test-Path $d) { Remove-Item $d -Recurse -Force }
}

Write-Host "[5/6] PyInstaller 打包 ..." -ForegroundColor Cyan
# --noconsole      : 不弹黑窗（日志写进界面右栏和 hook.log）
# --onedir         : 目录模式
# --exclude-module : 明确排掉本程序用不到的大件，减小体积
& $py -m PyInstaller `
    --noconfirm --clean --onedir --noconsole `
    --name AirMirror `
    --icon ".\app.ico" `
    --exclude-module tkinter `
    --exclude-module unittest `
    --exclude-module pydoc `
    --exclude-module PySide6.QtWebEngineCore `
    --exclude-module PySide6.QtWebEngineWidgets `
    --exclude-module PySide6.Qt3DCore `
    --exclude-module PySide6.QtQuick `
    --exclude-module PySide6.QtQml `
    --exclude-module PySide6.QtMultimedia `
    main.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败" }

Write-Host "[6/6] 复制 runtime（uxplay + ffmpeg）到产物目录 ..." -ForegroundColor Cyan
$dst = Join-Path $here "dist\AirMirror\runtime"
robocopy ".\runtime" $dst /E /NFL /NDL /NJH /NJS /NP /XD __pycache__ /XF gst-registry.bin | Out-Null
# robocopy 的退出码 0~7 都算成功（1 = 有文件被复制），只有 >=8 才是真失败
if ($LASTEXITCODE -ge 8) { throw "复制 runtime 失败" }
$global:LASTEXITCODE = 0

# 预置一份默认配置：设备名纯 ASCII、默认只投屏不自动录制、置顶
$cfg = @'
{
  "uxplay_path": "",
  "ffmpeg_path": "",
  "output_dir": "",
  "server_name": "AirMirror",
  "preset": "1080p60",
  "record_by_default": false,
  "auto_start": true,
  "topmost": true,
  "audio_enabled": true,
  "renderer_rank": "d3d12videosink:0,d3d11videosink:0,glimagesink:300",
  "extra_args": "",
  "min_free_gb": 2.0
}
'@
Set-Content -Path (Join-Path $here "dist\AirMirror\config.json") -Value $cfg -Encoding UTF8

# 说明文件跟着产物一起发（dist 每次都会清空，所以每轮都复制一遍）
if (Test-Path ".\使用说明.txt") {
    Copy-Item ".\使用说明.txt" (Join-Path $here "dist\AirMirror\使用说明.txt") -Force
}

# ---------------------------------------------------------------
# 预生成 GStreamer 插件注册表缓存（关键性能项）
# 没有这个缓存，uxplay 每次启动都要把 386MB 插件目录重新扫一遍，
# 实测从"进程起来"到"手机能搜到"要 17.6 秒；有缓存只要 0.5 秒。
# 缓存里记的是插件的**绝对路径**，所以必须在产物目录里就地生成。
# ---------------------------------------------------------------
$reg = Join-Path $here "dist\AirMirror\runtime\gst-registry.bin"
if (-not (Test-Path $reg)) {
    Write-Host "  预生成 GStreamer 插件缓存（约 25 秒，只做一次）..." -ForegroundColor Yellow
    $uxexe = Join-Path $here "dist\AirMirror\runtime\uxplay-win\uxplay-windows.exe"
    if (Test-Path $uxexe) {
        $env:GST_REGISTRY = $reg
        $env:GST_REGISTRY_UPDATE = "auto"
        $env:GST_REGISTRY_FORK = "no"
        $env:GST_PLUGIN_FEATURE_RANK = "d3d12videosink:0,d3d11videosink:0,glimagesink:300"
        $p = Start-Process -FilePath $uxexe -WorkingDirectory (Split-Path $uxexe) -PassThru -WindowStyle Hidden
        Start-Sleep -Seconds 25
        if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }
        Get-Process uxplay-bluetooth-beacon -ErrorAction SilentlyContinue |
            Stop-Process -Force -ErrorAction SilentlyContinue
        if (Test-Path $reg) {
            Write-Host ("  缓存已生成：{0:N1} MB" -f ((Get-Item $reg).Length / 1MB)) -ForegroundColor Yellow
        } else {
            Write-Host "  警告：缓存没生成，用户首次启动会多花约 17 秒" -ForegroundColor Red
        }
    }
} else {
    Write-Host "  已存在 runtime\gst-registry.bin，跳过预热"
}

$exe = Join-Path $here "dist\AirMirror\AirMirror.exe"
$size = (Get-ChildItem (Join-Path $here "dist\AirMirror") -Recurse -File |
         Measure-Object Length -Sum).Sum / 1MB
Write-Host ""
Write-Host ("完成。产物：$exe") -ForegroundColor Green
Write-Host ("整个目录 {0:N0} MB，拷到别的机器 D 盘任意目录，双击 AirMirror.exe 即可。" -f $size) -ForegroundColor Green
