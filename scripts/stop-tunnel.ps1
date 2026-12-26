# Cierra el tunel de Video Redes sin tocar procesos de otros programas.
# Lo llama tunnel-off.bat. Windows reutiliza los PID: si la PC se apago con el
# tunel abierto, el numero guardado puede ser ya de otro programa.
param(
    [Parameter(Mandatory = $true)][string]$PidFile,
    [Parameter(Mandatory = $true)][int]$Port
)

function Stop-IfOurs([string]$Filter, [string]$Pattern) {
    Get-CimInstance Win32_Process -Filter $Filter |
        Where-Object { $_.CommandLine -match $Pattern } |
        ForEach-Object { taskkill /f /t /pid $_.ProcessId 2>&1 | Out-Null }
}

# Primero home_tunnel.py, para que no relance cloudflared.
$saved = Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1
if ($saved -match '^\d+$') { Stop-IfOurs "ProcessId=$saved" 'home_tunnel\.py' }

# Despues, un cloudflared que haya quedado suelto en el puerto de esta app.
Stop-IfOurs "Name='cloudflared.exe'" "--url http://localhost:$Port(\s|$)"
exit 0
