' Makes a desktop shortcut "Manuscript Studio" that starts the studio (when needed) and opens the page,
' and, if wanted, a shortcut in the Startup folder so that the studio starts when Windows starts.
' Run it again to remove both. It only makes or deletes these two shortcut files.
Option Explicit
Dim sh, fso, here, desk, auto, answer, made
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
desk = sh.SpecialFolders("Desktop") & "\Manuscript Studio.lnk"
auto = sh.SpecialFolders("Startup") & "\Manuscript Studio.lnk"

If fso.FileExists(desk) Or fso.FileExists(auto) Then
  answer = MsgBox("The shortcuts are already there." & vbCrLf & vbCrLf & "Yes: remove them" & vbCrLf & "No: make them again (for example after moving the folder)", 3 + 32, "Manuscript Studio")
  If answer = 2 Then WScript.Quit
  If fso.FileExists(desk) Then fso.DeleteFile desk, True
  If fso.FileExists(auto) Then fso.DeleteFile auto, True
  If answer = 6 Then
    MsgBox "Removed.", 64, "Manuscript Studio"
    WScript.Quit
  End If
End If

answer = MsgBox("Start the studio when Windows starts?" & vbCrLf & vbCrLf & "Yes: desktop shortcut, and start with Windows" & vbCrLf & "No: desktop shortcut only", 3 + 32, "Manuscript Studio")
If answer = 2 Then WScript.Quit
Shortcut desk, ""
made = "Desktop: Manuscript Studio"
If answer = 6 Then
  Shortcut auto, " /quiet"
  made = made & vbCrLf & "Starts with Windows: yes"
End If
MsgBox made & vbCrLf & vbCrLf & "Run this file again to remove.", 64, "Manuscript Studio"

Sub Shortcut(path, extra)
  Dim l
  Set l = sh.CreateShortcut(path)
  l.TargetPath = sh.ExpandEnvironmentStrings("%SystemRoot%\System32\wscript.exe")
  l.Arguments = """" & here & "\start_studio_hidden.vbs""" & extra
  l.WorkingDirectory = here
  l.Description = "Manuscript Studio"
  l.Save
End Sub
