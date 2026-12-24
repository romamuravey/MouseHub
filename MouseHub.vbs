Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = baseDir & "\.venv\Scripts\pythonw.exe"
script = baseDir & "\app.py"
args = ""
For Each a In WScript.Arguments
    args = args & " " & Chr(34) & a & Chr(34)
Next
If fso.FileExists(pyw) Then
    sh.Run Chr(34) & pyw & Chr(34) & " " & Chr(34) & script & Chr(34) & args, 0, False
Else
    MsgBox "Виртуальное окружение не найдено. Сначала запусти install.bat!", 48, "MouseHub"
End If
