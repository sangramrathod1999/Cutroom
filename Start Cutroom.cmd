@echo off
cd /d "%~dp0"
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"
if exist "runtime\pythonw.exe" set "PY=%~dp0runtime\pythonw.exe"
if exist ".venv\Scripts\pythonw.exe" set "PY=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%PY%" (
 echo Run Install Cutroom.cmd first.
 pause
 exit /b 1
)
start "" "%PY%" -I -B "%~dp0cutroom\server.py"
