# Tests DJ-Suite-Setup.exe for real on Windows (GitHub Actions runs this on every pull request).
#   installer\test-installer.ps1 -Setup dist\DJ-Suite-Setup.exe
# Installs into a temporary folder, the way DJ Suite's Update button runs it (silently), then:
# the installed DJ Suite.exe answers; a second run while a tool is running stops without touching
# it; with the tool closed it updates in place and keeps the tool's settings; uninstalling removes
# DJ Suite but keeps those settings. No Python is needed on the computer (DJ Suite.exe has it).
param([Parameter(Mandatory)] [string] $Setup)
$ErrorActionPreference = "Stop"

$dir = Join-Path $env:RUNNER_TEMP "DJ Suite test"
if (-not $env:RUNNER_TEMP) { $dir = Join-Path $env:TEMP "DJ Suite test" }
$logs = Split-Path $dir
$exe = Join-Path $dir "DJ Suite.exe"

function Run-Setup([string] $log) {
    $p = Start-Process $Setup -PassThru -Wait -ArgumentList @(
        "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCLOSEAPPLICATIONS",
        "/DIR=`"$dir`"", "/LOG=`"$logs\$log`"")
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
foreach ($f in "DJ Suite.exe", "_internal\base_library.zip", "djsuite.py", "suite_update.py", "shell.html", "icon.ico",
               "segue\ai_dj\app.py", "fxbox\hub.py", "queset\main.py", "queset\assets\web.html", "unins000.exe") {
    Must (Test-Path (Join-Path $dir $f)) "installed $f"
}
foreach ($f in "installer", ".git", ".github", "dist", "DJ Suite.bat", "fxbox\fxbox hub.bat", "queset\run_queset.bat") {
    Must (-not (Test-Path (Join-Path $dir $f))) "didn't ship $f"
}
$lnk = Join-Path ([Environment]::GetFolderPath("Programs")) "DJ Suite.lnk"
Must (Test-Path $lnk) "Start menu shortcut"
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
Write-Host "shortcut: $($s.TargetPath) $($s.Arguments)"
Must ($s.TargetPath -like "*\DJ Suite.exe") "shortcut opens DJ Suite.exe"
Must (Test-Path (Join-Path ([Environment]::GetFolderPath("Desktop")) "DJ Suite.lnk")) "Desktop shortcut"

# 2. The installed DJ Suite runs, and its updater is on (it's not a developer copy)
$env:DJSUITE_NO_POPUP = "1"  # a problem goes to the log, not a message box nobody can press
$suite = Start-Process $exe -PassThru -ArgumentList @("--no-window", "--no-autostart", "--port", "8792")
$st = $null
foreach ($i in 1..90) {  # the first start of a new exe: Windows Defender looks at it first
    Start-Sleep 1
    try { $st = Invoke-RestMethod http://127.0.0.1:8792/api/status -TimeoutSec 3; break } catch { }
}
if (-not $st) {
    Write-Host "suite exited: $($suite.HasExited) code $($suite.ExitCode)"
    Get-Content (Join-Path $env:APPDATA "DJ Suite\djsuite.log") -Tail 30 -ErrorAction SilentlyContinue | Write-Host
    Get-ChildItem (Join-Path $env:APPDATA "DJ Suite\logs") -ErrorAction SilentlyContinue | ForEach-Object { Get-Content $_.FullName -Tail 30 | Write-Host }
}
Stop-Process $suite -Force -ErrorAction SilentlyContinue
Must ($st -and $st.app -eq "djsuite") "installed suite answers"
Write-Host "version $($st.version), update state $($st.update.state)"
Must ($st.update.state -ne "off") "updater is on in an installed copy"

# 3. A tool runs from DJ Suite's folder: the setup must stop and leave it alone
Set-Content (Join-Path $dir "fxbox\settings.json") '{"mine": true}'
# (DJ Suite.exe acting as Python, the way it runs fxbox: its command line names fxbox's hub.py)
$tool = Start-Process $exe -PassThru -ArgumentList @("-c", "`"import time; time.sleep(600)`"", "`"$dir\fxbox\hub.py`"")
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
