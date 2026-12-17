# Tests DJ-Suite-Setup.exe for real on Windows (GitHub Actions runs this on every pull request).
#   installer\test-installer.ps1 -Setup dist\DJ-Suite-Setup.exe
# Installs into a temporary folder, the way DJ Suite's Update button runs it (silently), then:
# the installed suite answers; a second run while a tool is running stops without touching it;
# with the tool closed it updates in place and keeps the tool's settings; uninstalling removes
# DJ Suite but keeps those settings.
param([Parameter(Mandatory)] [string] $Setup)
$ErrorActionPreference = "Stop"

$dir = Join-Path $env:RUNNER_TEMP "DJ Suite test"
if (-not $env:RUNNER_TEMP) { $dir = Join-Path $env:TEMP "DJ Suite test" }
$logs = Split-Path $dir
$py = (Get-Command pythonw).Source
$python = (Get-Command python).Source

function Run-Setup([string] $log) {
    $p = Start-Process $Setup -PassThru -Wait -ArgumentList @(
        "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCLOSEAPPLICATIONS",
        "/DIR=`"$dir`"", "/PYTHONW=`"$py`"", "/LOG=`"$logs\$log`"")
    Write-Host "--- $log (exit $($p.ExitCode))"
    Get-Content "$logs\$log" -Tail 25 | Write-Host
    return $p.ExitCode
}
function Must([bool] $ok, [string] $what) {
    if (-not $ok) { throw "FAILED: $what" }
    Write-Host "ok: $what"
}

# 1. A fresh install
$code = Run-Setup "setup-1.log"
Must ($code -eq 0) "setup installs"
foreach ($f in "djsuite.py", "suite_update.py", "shell.html", "icon.ico", "DJ Suite.bat",
               "segue\ai_dj\app.py", "fxbox\hub.py", "queset\main.py", "unins000.exe") {
    Must (Test-Path (Join-Path $dir $f)) "installed $f"
}
foreach ($f in "installer", ".git", ".github", "dist") {
    Must (-not (Test-Path (Join-Path $dir $f))) "didn't ship $f"
}
$lnk = Join-Path ([Environment]::GetFolderPath("Programs")) "DJ Suite.lnk"
Must (Test-Path $lnk) "Start menu shortcut"
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
Write-Host "shortcut: $($s.TargetPath) $($s.Arguments)"
Must ($s.TargetPath -like "*pythonw.exe") "shortcut opens DJ Suite with pythonw (no console window)"
Must ($s.Arguments -like "*djsuite.py*") "shortcut runs djsuite.py"
Must (Test-Path (Join-Path ([Environment]::GetFolderPath("Desktop")) "DJ Suite.lnk")) "Desktop shortcut"
& $python -c "import numpy, scipy, mido, aalink"
Must ($LASTEXITCODE -eq 0) "setup installed fxbox's Python parts"

# 2. The installed DJ Suite runs, and its updater is on (it's not a developer copy)
$suite = Start-Process $python -PassThru -ArgumentList @("`"$dir\djsuite.py`"", "--no-window", "--no-autostart", "--port", "8790")
$st = $null
foreach ($i in 1..30) {
    Start-Sleep 1
    try { $st = Invoke-RestMethod http://127.0.0.1:8790/api/status -TimeoutSec 3; break } catch { }
}
Stop-Process $suite -Force
Must ($st -and $st.app -eq "djsuite") "installed suite answers"
Write-Host "version $($st.version), update state $($st.update.state)"
Must ($st.update.state -ne "off") "updater is on in an installed copy"

# 3. A tool runs from DJ Suite's folder: the setup must stop and leave it alone
Set-Content (Join-Path $dir "fxbox\settings.json") '{"mine": true}'
$tool = Start-Process $python -PassThru -WindowStyle Hidden -ArgumentList @("-c", "`"import time; time.sleep(600)`"", "`"$dir\fxbox\hub.py`"")
Start-Sleep 2
$code = Run-Setup "setup-2.log"
Must ($code -ne 0) "setup refuses while fxbox runs (exit $code)"
Must (-not $tool.HasExited) "setup left the running tool alone"
Must ((Get-Content "$logs\setup-2.log" -Raw) -match "folder: fxbox") "setup says fxbox is running"
Stop-Process $tool -Force
Start-Sleep 1

# 4. Nothing running: it updates in place and keeps the tool's own settings
$code = Run-Setup "setup-3.log"
Must ($code -eq 0) "setup updates in place"
Must ((Get-Content (Join-Path $dir "fxbox\settings.json") -Raw) -match "mine") "fxbox's settings survived the update"

# 5. Uninstall: DJ Suite goes, the settings stay
$u = Start-Process (Join-Path $dir "unins000.exe") -PassThru -Wait -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"
foreach ($i in 1..60) {  # the uninstaller finishes in a copy of itself
    if (-not (Test-Path (Join-Path $dir "djsuite.py"))) { break }
    Start-Sleep 1
}
Must (-not (Test-Path (Join-Path $dir "djsuite.py"))) "uninstall removes DJ Suite"
Must (-not (Test-Path $lnk)) "uninstall removes the Start menu shortcut"
Must (Test-Path (Join-Path $dir "fxbox\settings.json")) "uninstall keeps fxbox's settings"
Write-Host "All installer checks passed."
