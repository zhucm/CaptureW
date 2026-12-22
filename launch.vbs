Option Explicit
Dim shell, files, root, python, result
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
root = files.GetParentFolderName(WScript.ScriptFullName)
python = files.BuildPath(root, ".venv\Scripts\pythonw.exe")
If Not files.FileExists(python) Then
    MsgBox "Missing project Python environment. See README.md for setup.", 48, "CaptureW"
    WScript.Quit 1
End If
shell.CurrentDirectory = root
result = shell.Run(Chr(34) & python & Chr(34) & " " & Chr(34) & files.BuildPath(root, "run.py") & Chr(34), 0, False)
