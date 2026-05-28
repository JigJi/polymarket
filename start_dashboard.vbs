Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "D:\0_jig_dev\polymarket"
WshShell.Run "C:\Users\alprdev\AppData\Local\Programs\Python\Python310\pythonw.exe run_dashboard.py", 0, False
