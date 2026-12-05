' AirMirror 启动器（无黑框）
' 双击 .bat 时 cmd 会自己弹一个黑窗口，用 .vbs + 隐藏窗口方式启动就完全看不到黑框。
' 用法：双击本文件即可，效果和双击 AirMirror.exe 一样。
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)

' 已打包：优先跑同目录的 exe
exePath = here & "\dist\AirMirror\AirMirror.exe"
pywPath = here & "\.venv\Scripts\pythonw.exe"
pyPath = here & "\main.py"

Set sh = CreateObject("WScript.Shell")
If fso.FileExists(exePath) Then
    sh.CurrentDirectory = here & "\dist\AirMirror"
    sh.Run """" & exePath & """", 0, False
ElseIf fso.FileExists(pywPath) Then
    sh.CurrentDirectory = here
    sh.Run """" & pywPath & """ """ & pyPath & """", 0, False
Else
    MsgBox "没找到 AirMirror.exe 或 .venv，请先打包或安装依赖。", 48, "AirMirror"
End If
