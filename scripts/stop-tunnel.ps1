# Cierra el tunel y la app local de Video Redes sin tocar otros programas.
# Lo llaman tunnel-off.bat y el icono de la barra (tunnel-tray.ps1).
#
# No cierra ventanas por titulo: Windows Terminal las reune en un solo proceso y
# se cerrarian todas. Al terminar el proceso, su ventana se cierra sola.
#
# Windows reutiliza los PID: si la PC se apago con el tunel abierto, el numero
# guardado puede ser ya de otro programa.
# Termina con 1 si algo del tunel sigue abierto o no se pudo comprobar.
param(
    [Parameter(Mandatory = $true)][int]$Port,
    [string]$Root
)
# Windows PowerShell 5.1 deja $PSScriptRoot vacio dentro de param().
if (-not $Root) { $Root = Split-Path $PSScriptRoot }
$pidFile = Join-Path $Root '.tunnel_pid'

function Get-Ours([string]$Filter, [string]$Pattern, [bool]$ReportHidden = $true) {
    # Sin linea de comandos visible corre como administrador y puede ser el tunel,
    # salvo en la sesion 0, que es la de los servicios de Windows.
    Get-CimInstance Win32_Process -Filter $Filter -ErrorAction Stop |
        Where-Object {
            $_.CommandLine -match $Pattern -or
            ($ReportHidden -and -not $_.CommandLine -and $_.SessionId -ne 0 -and $_.Name -match '^(python|cloudflared)')
        }
}

# Devuelve $true cuando ya no queda ninguno.
function Stop-IfOurs([string]$Filter, [string]$Pattern, [bool]$ReportHidden = $true) {
    foreach ($process in @(Get-Ours $Filter $Pattern $ReportHidden)) {
        if ($process.CommandLine) { taskkill /f /t /pid $process.ProcessId 2>&1 | Out-Null }
    }
    for ($i = 0; $i -lt 12; $i++) {
        if (@(Get-Ours $Filter $Pattern $ReportHidden).Count -eq 0) { return $true }
        Start-Sleep -Milliseconds 250
    }
    return $false
}

# Los Python que ejecutan este archivo del proyecto. No avisa por los que ocultan su
# linea de comandos: seria cualquiera que corra como administrador. Al tunel lo delata
# su PID guardado, y a la app, el puerto.
function Stop-Script([string]$File) {
    Stop-IfOurs "Name LIKE 'python%'" ([regex]::Escape((Join-Path $Root $File))) $false
}

$stopped = $true
try {
    # Primero home_tunnel.py: el de la version anterior relanzaba cloudflared.
    $saved = Get-Content $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($saved -match '^\d{1,9}$') { $stopped = Stop-IfOurs "ProcessId=$saved" 'home_tunnel\.py' }

    # Si tunnel.bat se abrio dos veces, el archivo solo guarda el ultimo: se buscan
    # todos por la ruta de este proyecto.
    $stopped = (Stop-Script 'home_tunnel.py') -and $stopped

    # Despues, un cloudflared que haya dejado abierto la version anterior, que lo usaba:
    # su direccion publica volveria a mostrar la app al encenderla.
    $stopped = (Stop-IfOurs "Name='cloudflared.exe'" "--url http://localhost:$Port(\s|$)") -and $stopped

    # Y la app local que abrio tunnel.bat.
    $stopped = (Stop-Script 'src\server.py') -and $stopped

    # Si el puerto lo tiene un Python que oculta su linea de comandos, puede ser la app
    # abierta como administrador.
    $listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    foreach ($id in @($listeners | Select-Object -ExpandProperty OwningProcess -Unique)) {
        $stopped = (Stop-IfOurs "ProcessId=$id" ([regex]::Escape((Join-Path $Root 'src\server.py')))) -and $stopped
    }
} catch {
    $stopped = $false
}
# Si algo sigue abierto se conserva el estado, para poder reintentar.
if (-not $stopped) { exit 1 }
Remove-Item $pidFile, (Join-Path $Root '.tunnel_url') -Force -ErrorAction SilentlyContinue
exit 0
