' Video Downloader — silent launcher.
' Double-click this file to start the app with no console window.
'
' On first run (no venv yet) the terminal is shown briefly so the user
' can see setup progress and any errors.  On all subsequent launches
' the terminal is completely hidden.

Dim sh, fso, dir, bat, wstyle

Set sh  = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

dir = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\"))
bat = dir & "run.bat"

' Show terminal only when first-time setup is needed.
If fso.FolderExists(dir & "venv") Then
    wstyle = 0   ' hidden — normal daily use
Else
    wstyle = 1   ' normal (visible) — first-time setup so errors are readable
End If

' False = don't wait; the bat will detach pythonw and exit itself.
sh.Run "cmd /c """ & bat & """", wstyle, False
