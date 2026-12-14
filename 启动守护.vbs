Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "D:\Users\Administrator\Documents\deepseek-harness\default-workspace\projects\wxbushu\app"
sh.Run """D:\Users\Administrator\Documents\deepseek-harness\default-workspace\projects\wxbushu\venv\Scripts\pythonw.exe"" ""D:\Users\Administrator\Documents\deepseek-harness\default-workspace\projects\wxbushu\app\guard.py""", 0, False