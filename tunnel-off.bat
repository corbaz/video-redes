@echo off
setlocal
cls
cd /d c:\www\video-redes
echo Deteniendo tunel y app local...

REM Mismo puerto que tunnel.bat
if not defined PORT set "PORT=8001"

REM 1) Matar home_tunnel y su cloudflared, comprobando antes que sean de esta app.
REM    Ruta completa: un powershell.cmd en el PATH cortaria este .bat a la mitad.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "scripts\stop-tunnel.ps1" -PidFile ".tunnel_pid" -Port %PORT%
del /q ".tunnel_pid" >nul 2>&1

REM 2) Matar las ventanas por titulo (y sus hijos con /t)
taskkill /f /t /fi "WINDOWTITLE eq Video-Redes Tunnel*" >nul 2>&1
taskkill /f /t /fi "WINDOWTITLE eq Video-Redes App*" >nul 2>&1

REM 3) Limpiar el estado
del /q ".tunnel_url" >nul 2>&1

echo.
echo Listo. Tunel y app detenidos.
echo (Corre tunnel-status.bat para confirmar que quedo apagado.)
echo.
pause
