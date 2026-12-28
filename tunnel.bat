@echo off
setlocal
cls
echo ============================================
echo   Video-Redes: App + Tunel (backend casa)
echo ============================================
echo.
cd /d c:\www\video-redes
REM Puerto propio: el 8000 lo usan otros proyectos y el tunel los expondria.
if not defined PORT set "PORT=8001"
echo Levantando la app local en http://localhost:%PORT% ...
REM Con la ruta completa, el apagado reconoce que el proceso es de este proyecto.
start "Video-Redes App" cmd /c ".venv\Scripts\activate.bat && python "%CD%\src\server.py""
echo Esperando a que la app arranque...
timeout /t 5 >nul
echo Abriendo tunel y registrandolo en Railway...
start "Video-Redes Tunnel" cmd /c ".venv\Scripts\activate.bat && python -u "%CD%\home_tunnel.py""
REM Icono junto al reloj. Start-Process lo abre sin dejar otra ventana.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command "Start-Process -WindowStyle Hidden -FilePath (Get-Process -Id $PID).Path -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File scripts\tunnel-tray.ps1 -Port %PORT%'"
echo.
echo Listo. Se abrieron 2 ventanas: "Video-Redes App" y "Video-Redes Tunnel".
echo   - Para apagar o volver a encender: clic derecho en el icono junto al reloj
echo     (si no lo ves, para apagar usa tunnel-off.bat)
echo   - Para chequear: tunnel-status.bat
echo.
echo (Podes cerrar esta ventana; las otras dos siguen corriendo.)
timeout /t 6 >nul
