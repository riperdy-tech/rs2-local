' Runs telegram_status_bot.py with no console window (RS2-Telegram-Bot task wrapper), waits for it, and returns its exit code.
' The task used to start cmd.exe directly, which opened a terminal window; closing that window stopped the bot (exit 0xC000013A,
' 2026-12-06). Paths derive from this script's own folder; output appends to cache\telegram_bot_task.log as before.
Dim fso, root, py, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(WScript.ScriptFullName)
py = "C:\Program Files\Python312\python.exe"
cmd = "cmd /c """"" & py & """ -u """ & fso.BuildPath(root, "telegram_status_bot.py") & """ >> """ & _
      fso.BuildPath(fso.BuildPath(root, "cache"), "telegram_bot_task.log") & """ 2>&1"""
WScript.Quit CreateObject("WScript.Shell").Run(cmd, 0, True)
