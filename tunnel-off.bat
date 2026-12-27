@echo off
setlocal
cls
cd /d c:\www\video-redes
echo Deteniendo tunel y app local...

REM Mismo puerto que tunnel.bat
if not defined PORT set "PORT=8001"

REM Cierra el tunel y la app comprobando antes que sean de este proyecto, y borra
REM su estado. Ruta completa: un powershell.cmd en el PATH cortaria este .bat.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "scripts\stop-tunnel.ps1" -Port %PORT%
if not "%ERRORLEVEL%"=="0" goto :sigue_abierto

echo.
echo Listo. Tunel y app detenidos.
echo (Corre tunnel-status.bat para confirmar que quedo apagado.)
echo.
pause
exit /b 0

:sigue_abierto
REM Se conserva el estado para poder reintentar.
echo.
echo ATENCION: no se pudo confirmar que todo se cerro. El tunel puede seguir abierto.
echo Reinicia la PC, o ejecuta este archivo como administrador.
echo.
pause
exit /b 1
