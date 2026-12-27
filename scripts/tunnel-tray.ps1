# Ícono junto al reloj mientras el túnel está abierto. Clic derecho: apagarlo.
# Lo abre tunnel.bat y se va solo cuando el túnel se cierra, sea como sea.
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

# seen: ya se vio el túnel corriendo. stopping: el apagado en curso, y
# target el PID que intenta cerrar. failed: el
# PID que seguía abierto (0 si ninguno) cuando no se pudo confirmar el apagado.
# rechecked: ya se volvió a comprobar solo. exitAt: cuándo quitar el ícono.
$state = @{ seen = $false; stopping = $null; target = 0; failed = $null; rechecked = $false; exitAt = $null; deadline = (Get-Date).AddMinutes(5) }

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$status = $menu.Items.Add('')
$status.Enabled = $false
[void]$menu.Items.Add('-')
$off = $menu.Items.Add('Apagar túnel')

$notify = New-Object System.Windows.Forms.NotifyIcon
$notify.ContextMenuStrip = $menu

function Show-State([string]$Text, $Icon) {
    if ($status.Text -eq $Text) { return }
    $status.Text = $Text
    $notify.Text = "Video Redes: $Text"
    $notify.Icon = $Icon
}

function Close-Tray([string]$Message) {
    $off.Enabled = $false
    Show-State 'túnel cerrado' $iconOff
    $notify.ShowBalloonTip(4000, 'Video Redes', $Message, 'Info')
    $state.exitAt = (Get-Date).AddSeconds(4)
}

function Get-TunnelProcess {
    $saved = Get-Content $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not ($saved -match '^\d{1,9}$')) { return }  # -notmatch no detecta un archivo ausente
    Get-Process -Id $saved -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -like 'python*' }
}

# La URL de una ejecución anterior no cuenta: tiene que ser posterior al proceso.
function Test-Open($Process) {
    $url = Get-Item $urlFile -ErrorAction SilentlyContinue
    return ($url -and $url.Length -gt 0 -and $url.LastWriteTime -ge $Process.StartTime)
}

function Start-Shutdown {
    # Se anota al empezar: mientras tanto podría abrirse otro túnel.
    $state.target = [int](Get-TunnelProcess).Id
    $off.Enabled = $false
    Show-State 'apagando...' $iconOff
    $script = Join-Path $PSScriptRoot 'stop-tunnel.ps1'
    $state.stopping = Start-Process -PassThru -WindowStyle Hidden -FilePath (Get-Process -Id $PID).Path `
        -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$script`" -Port $Port"
    [void]$state.stopping.Handle  # sin esto, ExitCode queda vacío
}

function Update-Tray {
    if ($state.exitAt) {
        if ((Get-Date) -gt $state.exitAt) { [System.Windows.Forms.Application]::Exit() }
        return
    }
    if ($state.stopping) {
        if (-not $state.stopping.HasExited) { return }
        $closed = $state.stopping.ExitCode -eq 0
        $state.stopping = $null
        if ($closed) { Close-Tray 'El túnel se apagó.'; return }
        $state.failed = $state.target
        $off.Enabled = $true
        Show-State 'no se pudo confirmar el apagado' $iconOpen
        $notify.ShowBalloonTip(8000, 'Video Redes', 'No se pudo confirmar el apagado: el túnel puede seguir abierto. Prueba otra vez.', 'Warning')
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
        if (Test-Open $process) { Show-State 'túnel abierto' $iconOpen } else { Show-State 'abriendo el túnel...' $iconOff }
    } elseif ($state.seen) {
        Close-Tray 'El túnel se cerró.'
    } elseif ((Get-Date) -gt $state.deadline) {
        Close-Tray 'El túnel no llegó a abrirse.'
    }
}

$off.Add_Click({ $state.rechecked = $false; Start-Shutdown })

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 1000
$timer.Add_Tick({ Update-Tray })

try {
    Show-State 'abriendo el túnel...' $iconOff
    $notify.Visible = $true
    Update-Tray
    $timer.Start()
    [System.Windows.Forms.Application]::Run()
} finally {
    $notify.Visible = $false
    $notify.Dispose()
    $mutex.ReleaseMutex()
}
