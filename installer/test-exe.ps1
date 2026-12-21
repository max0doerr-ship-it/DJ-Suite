# Tests DJ Suite.exe for real on Windows (GitHub Actions runs this on every pull request), from the
# staged folder installer\build.ps1 makes:   installer\test-exe.ps1 -App "out\DJ Suite"
#  1. DJ Suite.exe starts Segue and fxbox inside itself: every tool is a DJ Suite.exe helper, and no
#     Python of the computer is used.
#  2. QueSet's page runs inside it too, and analyses a track (its worker processes are DJ Suite.exe).
#  3. A crashed tool comes back by itself; the other tools are left alone.
#  4. The suite crashing leaves the tools running.
#  5. DJ Suite's own window opens (with Serato closed, closing it closes the tools with it).
param([Parameter(Mandatory)] [string] $App)
$ErrorActionPreference = "Stop"
$App = (Resolve-Path $App).Path
$exe = Join-Path $App "DJ Suite.exe"
$env:APPDATA = Join-Path $env:RUNNER_TEMP "dj-suite-appdata"
if (-not $env:RUNNER_TEMP) { $env:APPDATA = Join-Path $env:TEMP "dj-suite-appdata" }
New-Item -ItemType Directory -Force $env:APPDATA | Out-Null
$env:DJSUITE_NO_POPUP = "1"

function Must([bool] $ok, [string] $what) {
    if (-not $ok) {
        Get-ChildItem (Join-Path $env:APPDATA "DJ Suite") -Recurse -Filter *.log -ErrorAction SilentlyContinue |
            ForEach-Object { Write-Host "--- $($_.FullName)"; Get-Content $_.FullName -Tail 40 | Write-Host }
        throw "FAILED: $what"
    }
    Write-Host "ok: $what"
}
function Get-Json([string] $url) {
    try { return Invoke-RestMethod $url -TimeoutSec 3 } catch { return $null }
}
function Post-Json([string] $url, $body) {
    return Invoke-RestMethod $url -Method Post -ContentType "application/json" -Body ($body | ConvertTo-Json -Compress) -TimeoutSec 10
}
function Wait-For([scriptblock] $cond, [int] $seconds) {
    foreach ($i in 1..$seconds) { if (& $cond) { return $true }; Start-Sleep 1 }
    return $false
}
function Helpers() {
    Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -eq $exe }
}
function Status([int] $port = 8790) { Get-Json "http://127.0.0.1:$port/api/status" }
function Port-Open([int] $port) {
    $c = New-Object Net.Sockets.TcpClient
    try { $c.Connect("127.0.0.1", $port); return $true } catch { return $false } finally { $c.Close() }
}
function Stop-All() {
    Helpers | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep 2
}

# 1. Segue and fxbox start inside DJ Suite.exe
$suite = Start-Process $exe -PassThru -ArgumentList @("--no-window", "--port", "8790")
Must (Wait-For { (Status) -ne $null } 60) "DJ Suite.exe answers"
Must (Wait-For { $s = Status; $s.segue.state -eq "running" -and $s.fxbox.state -eq "running" } 120) "Segue and fxbox run"
$h = Helpers
$h | ForEach-Object { Write-Host "  helper $($_.ProcessId): $($_.CommandLine)" }
Must (@($h | Where-Object { $_.CommandLine -like "*hub.py*" }).Count -eq 1) "fxbox is a DJ Suite.exe helper"
Must (@($h | Where-Object { $_.CommandLine -like "*-m ai_dj*" }).Count -eq 1) "Segue is a DJ Suite.exe helper"
$py = Get-CimInstance Win32_Process | Where-Object { $_.Name -like "python*" -and $_.CommandLine -like "*$App*" }
Must (-not $py) "no Python of the computer runs a tool"

# 2. QueSet's page, and an analysis in its worker processes
Post-Json "http://127.0.0.1:8790/api/start" @{ tool = "queset" } | Out-Null
Must (Wait-For { (Status).queset.state -eq "running" } 90) "QueSet's page runs"
$wav = Join-Path $env:APPDATA "kick.wav"
python -c "import math, struct, wave; sr=44100; w=wave.open(r'$wav','wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(b''.join(struct.pack('<h', int(20000*math.sin(2*math.pi*60*i/sr)*math.exp(-8*((i/sr*124/60)%1)))) for i in range(sr*40))); w.close()"
Post-Json "http://127.0.0.1:8767/api/add" @{ files = @($wav) } | Out-Null
Post-Json "http://127.0.0.1:8767/api/analyze" @{} | Out-Null
$analyzed = Wait-For { $q = Get-Json "http://127.0.0.1:8767/api/state"; $q -and -not $q.busy -and $q.counts.analyzed -eq 1 } 180
$q = Get-Json "http://127.0.0.1:8767/api/state"
Write-Host "  QueSet: $($q.status) $($q.rows | ConvertTo-Json -Compress)"
Must $analyzed "QueSet analyses a track inside DJ Suite.exe"
Must ($q.counts.failed -eq 0) "the analysis didn't fail"

# 3. fxbox crashes: it comes back, Segue is left alone
$segue = Helpers | Where-Object { $_.CommandLine -like "*-m ai_dj*" }
$fx = Helpers | Where-Object { $_.CommandLine -like "*hub.py*" }
Stop-Process -Id $fx.ProcessId -Force
Must (Wait-For { $s = Status; $s.fxbox.state -eq "running" -and $s.fxbox.note -like "*started it again*" } 90) "a crashed fxbox restarts by itself"
Must ((Get-Process -Id $segue.ProcessId -ErrorAction SilentlyContinue) -ne $null) "Segue wasn't touched"

# 4. The suite itself crashes: the tools keep running
Stop-Process -Id $suite.Id -Force
Start-Sleep 3
Must ((Port-Open 8765) -and (Port-Open 8766)) "the suite crashing leaves fxbox and Segue running"
Stop-All

# 5. DJ Suite's own window, and closing it closes the tools
$wv = $false
foreach ($k in "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
               "HKCU:\Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}") {
    if (Test-Path $k) { $wv = $true }
}
Write-Host "  WebView2 installed: $wv"
$env:DJSUITE_TRACE = "15"  # if it hangs, trace.log shows where
$win = Start-Process $exe -PassThru -ArgumentList @("--port", "8791")
$env:DJSUITE_TRACE = ""
$shown = Wait-For { $p = Get-Process -Id $win.Id -ErrorAction SilentlyContinue; $p -and $p.MainWindowTitle -eq "DJ Suite" } 60
Get-Process -Id $win.Id -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  window: '$($_.MainWindowTitle)' handle $($_.MainWindowHandle)" }
Must (Wait-For { $s = Status 8791; $s -and $s.segue.state -eq "running" -and $s.fxbox.state -eq "running" } 40) "tools run with the window"
if ($wv) {
    Must $shown "DJ Suite.exe opens its own window titled DJ Suite"
    $p = Get-Process -Id $win.Id
    Must ($p.MainWindowHandle -ne 0) "the window belongs to DJ Suite.exe (not a browser)"
    $p.CloseMainWindow() | Out-Null
    Must (Wait-For { $null -eq (Get-Process -Id $win.Id -ErrorAction SilentlyContinue) } 30) "closing the window closes DJ Suite"
    Must (Wait-For { -not (Port-Open 8765) -and -not (Port-Open 8766) } 15) "closing DJ Suite closes fxbox and Segue too"
    Must (@(Helpers).Count -eq 0) "nothing of DJ Suite is left running"
} else {
    Write-Host "::warning::WebView2 isn't on this runner: DJ Suite used Edge's app mode, window test skipped"
}
Stop-All
Write-Host "All DJ Suite.exe checks passed."
