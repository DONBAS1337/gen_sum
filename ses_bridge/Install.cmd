@echo off
setlocal
cd /d "%~dp0"
where py.exe >nul 2>nul
if errorlevel 1 (
  python.exe -I -B install.py %*
) else (
  py.exe -3 -I -B install.py %*
)
if errorlevel 1 echo Install failed. Check the game path and Python 3.8+.
pause
