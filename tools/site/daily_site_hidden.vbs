' Runs gemini_ondemand.py --arm daily work (the everyday work: requests, new filings, news re-reads and list refreshes, on the arm DAILY_ARMS names
' for today, published to stockpeak.net) with no console window and waits for it, so the scheduled task stays "running" and its repeat starts no
' second copy (IgnoreNew plus the arm's own lock). Paths derive from this script's folder; output goes to cache\gemini_site\worker_daily.out / .err.
Dim fso, sh, here, root, py, siteDir, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
here = fso.GetParentFolderName(WScript.ScriptFullName)
root = fso.GetParentFolderName(fso.GetParentFolderName(here))
py = "C:\Program Files\Python312\python.exe"
siteDir = fso.BuildPath(fso.BuildPath(root, "cache"), "gemini_site")
If Not fso.FolderExists(fso.BuildPath(root, "cache")) Then fso.CreateFolder fso.BuildPath(root, "cache")
If Not fso.FolderExists(siteDir) Then fso.CreateFolder siteDir
sh.Environment("Process")("PYTHONIOENCODING") = "utf-8"
sh.Environment("Process")("VALUE_METHOD") = "decided"   ' operator 2026-11-18: the cloud arms value with the decided method
cmd = "cmd /c """"" & py & """ -u """ & fso.BuildPath(here, "gemini_ondemand.py") & """ --arm daily work" & _
      " >> """ & fso.BuildPath(siteDir, "worker_daily.out") & """ 2>> """ & fso.BuildPath(siteDir, "worker_daily.err") & """"""
WScript.Quit sh.Run(cmd, 0, True)
