@echo off
setlocal
cls
cd /d c:\www\video-redes
REM Mismo puerto que tunnel.bat
if not defined PORT set "PORT=8001"
call .venv\Scripts\activate.bat
python tunnel_status.py
echo.
pause
