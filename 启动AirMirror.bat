@echo off
chcp 65001 >nul
rem AirMirror 一键启动：用 D 盘 venv 里的 pythonw 无窗口运行
start "" "D:\AirMirror\.venv\Scripts\pythonw.exe" "D:\AirMirror\main.py"
