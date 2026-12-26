# Cierra el tunel de Video Redes sin tocar procesos de otros programas.
# Lo llama tunnel-off.bat. Windows reutiliza los PID: si la PC se apago con el
# tunel abierto, el numero guardado puede ser ya de otro programa.
# Termina con 1 si algo del tunel sigue abierto o no se pudo comprobar.
param(
    [Parameter(Mandatory = $true)][string]$PidFile,
    [Parameter(Mandatory = $true)][int]$Port
)

function Get-Ours([string]$Filter, [string]$Pattern) {
    # Sin linea de comandos visible corre como administrador y puede ser el tunel,
    # salvo en la sesion 0, que es la de los servicios de Windows.
    Get-CimInstance Win32_Process -Filter $Filter -ErrorAction Stop |
        Where-Object {
            $_.CommandLine -match $Pattern -or
            (-not $_.CommandLine -and $_.SessionId -ne 0 -and $_.Name -match '^(python|cloudflared)')
        }
}

# Devuelve $true cuando ya no queda ninguno.
function Stop-IfOurs([string]$Filter, [string]$Pattern) {
    foreach ($process in @(Get-Ours $Filter $Pattern)) {
        if ($process.CommandLine) { taskkill /f /t /pid $process.ProcessId 2>&1 | Out-Null }
    }
    for ($i = 0; $i -lt 12; $i++) {
        if (@(Get-Ours $Filter $Pattern).Count -eq 0) { return $true }
        Start-Sleep -Milliseconds 250
    }
    return $false
}

$stopped = $true
try {
    # Primero home_tunnel.py, para que no relance cloudflared.
    $saved = Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($saved -match '^\d{1,9}$') { $stopped = Stop-IfOurs "ProcessId=$saved" 'home_tunnel\.py' }

    # Despues, un cloudflared que haya quedado suelto en el puerto de esta app.
    $stopped = (Stop-IfOurs "Name='cloudflared.exe'" "--url http://localhost:$Port(\s|$)") -and $stopped
} catch {
    $stopped = $false
}
if ($stopped) { exit 0 } else { exit 1 }
