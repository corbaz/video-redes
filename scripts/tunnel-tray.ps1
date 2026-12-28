# Ícono junto al reloj: rojo con el túnel abierto y gris con el túnel apagado.
# Clic derecho: apagarlo o volver a encenderlo. Lo abre tunnel.bat y se queda,
# aunque el túnel se cierre, hasta elegir "Quitar ícono".
param([Parameter(Mandatory = $true)][int]$Port)

Add-Type -AssemblyName System.Windows.Forms, System.Drawing

$root = Split-Path $PSScriptRoot
$pidFile = Join-Path $root '.tunnel_pid'
$urlFile = Join-Path $root '.tunnel_url'

$first = $false
$mutex = New-Object System.Threading.Mutex($true, "Local\VideoRedesTunnel-$Port", [ref]$first)
if (-not $first) { exit 0 }

$iconOpen = New-Object System.Drawing.Icon (Join-Path $root 'video-redes.ico')
$iconOff = New-Object System.Drawing.Icon (Join-Path $root 'video-redes-off.ico')

# seen: ya se vio el túnel corriendo. stopping: el apagado en curso, y target el PID
# que intenta cerrar. opening: ese apagado es para limpiar antes de encender.
# failed: el PID que seguía abierto (0 si ninguno) cuando no se pudo confirmar el
# apagado. rechecked: ya se volvió a comprobar solo. deadline: hasta cuándo esperar
# a que el túnel se abra; vacío si no se está abriendo.
$state = @{ seen = $false; stopping = $null; target = 0; opening = $false; failed = $null; rechecked = $false; deadline = (Get-Date).AddMinutes(1) }

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$status = $menu.Items.Add('')
$status.Enabled = $false
[void]$menu.Items.Add('-')
$on = $menu.Items.Add('Encender túnel')
$off = $menu.Items.Add('Apagar túnel')
$quit = $menu.Items.Add('Quitar ícono')

$notify = New-Object System.Windows.Forms.NotifyIcon
$notify.ContextMenuStrip = $menu

# Action: lo que ofrece el menú, 'encender' o 'apagar'. Vacío mientras trabaja.
function Show-State([string]$Text, $Icon, [string]$Action) {
    $on.Visible = $Action -eq 'encender'
    $quit.Visible = $Action -eq 'encender'
    $off.Visible = $Action -ne 'encender'
    $off.Enabled = $Action -eq 'apagar'
    if ($status.Text -eq $Text) { return }
    $status.Text = $Text
    $notify.Text = "Video Redes: $Text"
    $notify.Icon = $Icon
}

function Show-Message([string]$Text, [string]$Kind = 'Info') {
    $notify.BalloonTipTitle = 'Video Redes'
    $notify.BalloonTipText = $Text
    $notify.BalloonTipIcon = $Kind
    $notify.ShowBalloonTip(8000)
}

function Show-Off([string]$Message) {
    $state.seen = $false
    $state.failed = $null
    $state.rechecked = $false
    $state.deadline = $null
    Show-State 'túnel apagado' $iconOff 'encender'
    Show-Message $Message
}

# Windows reutiliza los PID: si el proceso empezó después de guardarse el número, es otro.
function Get-TunnelProcess {
    $savedAt = (Get-Item $pidFile -ErrorAction SilentlyContinue).LastWriteTime
    $saved = Get-Content $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not ($saved -match '^\d{1,9}$')) { return }  # -notmatch no detecta un archivo ausente
    Get-Process -Id $saved -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -like 'python*' -and $_.StartTime -le $savedAt }
}

# La URL de una ejecución anterior no cuenta: tiene que ser posterior al proceso.
function Test-Open($Process) {
    $url = Get-Item $urlFile -ErrorAction SilentlyContinue
    return ($url -and $url.Length -gt 0 -and $url.LastWriteTime -ge $Process.StartTime)
}

function Start-StopScript {
    $script = Join-Path $PSScriptRoot 'stop-tunnel.ps1'
    $state.stopping = Start-Process -PassThru -WindowStyle Hidden -FilePath (Get-Process -Id $PID).Path `
        -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$script`" -Port $Port"
    [void]$state.stopping.Handle  # sin esto, ExitCode queda vacío
}

function Start-Shutdown {
    # Se anota al empezar: mientras tanto podría abrirse otro túnel.
    $state.target = [int](Get-TunnelProcess).Id
    Show-State 'apagando...' $iconOff
    Start-StopScript
}

# Si solo se cerró el túnel, la app sigue abierta: sin limpiar antes habría dos copias.
function Start-Opening {
    $state.opening = $true
    Show-State 'abriendo, puede tardar minutos...' $iconOff
    Start-StopScript
}

function Start-Launcher {
    $state.opening = $false
    $state.deadline = (Get-Date).AddMinutes(1)
    $env:PORT = $Port
    Start-Process -WindowStyle Minimized -FilePath (Join-Path $root 'tunnel.bat')
}

function Update-Tray {
    if ($state.stopping) {
        if (-not $state.stopping.HasExited) { return }
        $closed = $state.stopping.ExitCode -eq 0
        $state.stopping = $null
        if ($state.opening) {
            # Se enciende igual: es lo que se pidió, y al apagar se vuelve a intentar.
            if (-not $closed) { Show-Message 'No se pudo cerrar algo que quedó abierto de antes. El túnel se abre igual; si falla, reinicia la PC.' 'Warning' }
            Start-Launcher
            return
        }
        if ($closed) { Show-Off 'El túnel se apagó. Para encenderlo, clic derecho en este ícono.'; return }
        $state.failed = $state.target
        Show-State 'no se pudo confirmar el apagado' $iconOpen 'apagar'
        Show-Message 'No se pudo confirmar el apagado: el túnel puede seguir abierto. Prueba otra vez.' 'Warning'
        return
    }

    $process = Get-TunnelProcess
    if ($null -ne $state.failed) {
        if ($process -and $process.Id -ne $state.failed) {
            $state.failed = $null  # se abrió otro túnel
            $state.rechecked = $false
        } elseif ($process -or $state.rechecked) {
            return
        } else {
            # Se cerró desde otro lado: comprobar una sola vez que no quede nada.
            $state.rechecked = $true
            Start-Shutdown
            return
        }
    }
    if ($process) {
        $state.seen = $true
        if (Test-Open $process) { Show-State 'túnel abierto' $iconOpen 'apagar' } else { Show-State 'abriendo, puede tardar minutos...' $iconOff 'apagar' }
    } elseif ($state.seen) {
        Show-Off 'El túnel se cerró. Para encenderlo, clic derecho en este ícono.'
    } elseif ($state.deadline -and (Get-Date) -gt $state.deadline) {
        Show-Off 'El túnel no llegó a abrirse.'
    }
}

$on.Add_Click({ Start-Opening })
$off.Add_Click({ $state.rechecked = $false; Start-Shutdown })
$quit.Add_Click({ [System.Windows.Forms.Application]::Exit() })

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 1000
$timer.Add_Tick({ Update-Tray })

try {
    Show-State 'abriendo, puede tardar minutos...' $iconOff
    $notify.Visible = $true
    Update-Tray
    $timer.Start()
    [System.Windows.Forms.Application]::Run()
} finally {
    $notify.Visible = $false
    $notify.Dispose()
    $mutex.ReleaseMutex()
}
