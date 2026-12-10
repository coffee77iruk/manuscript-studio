' Opens the manuscript studio: http://127.0.0.1:8642/
' Starts it first, without a console window, when it is not running. A studio that is running is left alone.
' With /quiet the page is not opened (used when Windows starts). Stop the studio with stop_studio.cmd.
Option Explicit
Dim sh, here, url, quiet, a, i
Set sh = CreateObject("WScript.Shell")
here = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
url = "http://127.0.0.1:8642/"
quiet = False
For Each a In WScript.Arguments
  If LCase(a) = "/quiet" Then quiet = True
Next

If Not Running() Then
  sh.Environment("Process")("STUDIO_HIDDEN") = "1"
  sh.Run "cmd /c """ & here & "\start_studio.cmd""", 0, False
  For i = 1 To 60
    WScript.Sleep 500
    If Running() Then Exit For
  Next
End If

If Not quiet Then
  If Running() Then
    sh.Run url
  Else
    MsgBox "The studio did not start." & vbCrLf & vbCrLf & "Double-click start_studio.cmd in" & vbCrLf & here & vbCrLf & "to see the error message.", 48, "Manuscript Studio"
  End If
End If

Function Running()
  Dim http
  Running = False
  On Error Resume Next
  Set http = CreateObject("MSXML2.ServerXMLHTTP.6.0")
  http.setTimeouts 1000, 1000, 2000, 2000
  http.Open "GET", url & "api/papers", False
  http.Send
  If Err.Number = 0 Then
    If http.Status = 200 Then Running = True
  End If
  Err.Clear
  On Error GoTo 0
End Function
