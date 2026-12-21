' Runs gemini_ondemand.py --arm haiku work --stale-only (the names a valuation-method change left stale, valued with Claude Haiku, published to stockpeak.net) with no
' console window and waits for it, so the scheduled task stays "running" and its repeat starts no second copy (IgnoreNew plus the
' worker's own cache\gemini_site\worker_haiku.lock). Paths derive from this script's folder; output goes to cache\gemini_site\worker_haiku.out / worker_haiku.err.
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
cmd = "cmd /c """"" & py & """ -u """ & fso.BuildPath(here, "gemini_ondemand.py") & """ --arm haiku work --stale-only" & _
      " >> """ & fso.BuildPath(siteDir, "worker_haiku.out") & """ 2>> """ & fso.BuildPath(siteDir, "worker_haiku.err") & """"""
WScript.Quit sh.Run(cmd, 0, True)
