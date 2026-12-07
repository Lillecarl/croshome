# CS2 on the "CS2 FPS BENCHMARK DUST2" Workshop map (3240880604), recorded
# by PresentMon. Runs as the logged-in user, in a session where Steam is
# signed in. Leaves console.log (the map's "[VProf] FPS: Avg=..., P1=..."
# line) and presentmon.csv in -Out.
param(
    [Parameter(Mandatory)] [string] $Out,
    [string] $PresentMon = 'C:\ProgramData\vmagent\tools\PresentMon.exe',
    [int] $LaunchLimit = 180,
    [int] $RunLimit = 600
)
$ErrorActionPreference = 'Stop'
$steam = 'C:\Program Files (x86)\Steam\steam.exe'
$game = 'C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\csgo'
$log = Join-Path $game 'console.log'

function Until([scriptblock] $Done, [int] $Limit, [string] $What) {
    # Neither Steam nor CS2 announces a state; the files and processes are all there is.
    $end = (Get-Date).AddSeconds($Limit)
    while (-not (& $Done)) {
        if ((Get-Date) -gt $end) { throw "timed out after $Limit s waiting for $What" }
        Start-Sleep -Seconds 2
    }
}

New-Item -ItemType Directory -Force $Out | Out-Null
Get-Process cs2 -ErrorAction SilentlyContinue | Stop-Process -Force
Remove-Item $log -ErrorAction SilentlyContinue

# The addon plays on de_dust2 (its addoninfo), whose custom cfg sets the
# teams and then loads benchmark_mainmap. With the ID alone CS2 looks for
# maps\3240880604.vpk; with benchmark_mainmap the cfg never runs and CS2
# says "all teams are full".
& $steam -applaunch 730 -novid -condebug -console +map_workshop 3240880604 de_dust2
Until { Get-Process cs2 -ErrorAction SilentlyContinue } $LaunchLimit 'cs2.exe'

$pm = Start-Process $PresentMon -PassThru -WindowStyle Hidden -ArgumentList @(
    '--process_name', 'cs2.exe', '--output_file', (Join-Path $Out 'presentmon.csv'),
    '--v2_metrics', '--no_console_stats', '--stop_existing_session'
)
try {
    Until { (Test-Path $log) -and (Select-String -Path $log -Pattern '\[VProf\] FPS:' -Quiet) } $RunLimit 'the [VProf] result'
} finally {
    & $PresentMon --terminate_existing_session | Out-Null
    $pm | Wait-Process -Timeout 30 -ErrorAction SilentlyContinue
    Get-Process cs2 -ErrorAction SilentlyContinue | Stop-Process -Force
    if (Test-Path $log) { Copy-Item $log (Join-Path $Out 'console.log') }
}
(Select-String -Path (Join-Path $Out 'console.log') -Pattern '\[VProf\] FPS:').Line
