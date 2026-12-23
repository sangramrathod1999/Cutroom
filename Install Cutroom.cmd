@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0cutroom\install.ps1"
if errorlevel 1 (
 echo Setup failed. Check the message above before retrying.
 pause
 exit /b 1
)
call "%~dp0Start Cutroom.cmd"
