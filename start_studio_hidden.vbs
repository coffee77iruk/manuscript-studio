' Starts the manuscript studio without a console window: http://127.0.0.1:8642/
' Stop it with stop_studio.cmd.
Set sh = CreateObject("WScript.Shell")
here = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
sh.Environment("Process")("STUDIO_HIDDEN") = "1"
sh.Run "cmd /c """ & here & "\start_studio.cmd""", 0, False
