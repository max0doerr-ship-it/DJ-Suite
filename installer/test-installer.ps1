# Tests Setwing-Dev-Setup.exe or Setwing-Beta-Setup.exe for real on Windows (GitHub Actions runs this on every pull request).
#   installer\test-installer.ps1 -Setup dist\Setwing-Beta-Setup.exe
# Installs into a temporary folder, the way Setwing's Update button runs it (silently), then:
# the installed Setwing.exe answers; a second run while a tool is running stops without touching
# it; with the tool closed it updates in place and keeps the tool's settings; uninstalling removes
# Setwing but keeps those settings. No Python is needed on the computer (Setwing.exe has it).
param([Parameter(Mandatory)] [string] $Setup)
$ErrorActionPreference = "Stop"
$fx = (Split-Path $Setup -Leaf) -like "*-Dev-*"
$name = if ($fx) { "Setwing Dev" } else { "Setwing Beta" }
$folder = if ($fx) { "DJ Suite Dev" } else { "Setwing Beta" }  # in %APPDATA% (edition.py)

$dir = Join-Path $env:RUNNER_TEMP "Setwing test"
if (-not $env:RUNNER_TEMP) { $dir = Join-Path $env:TEMP "Setwing test" }
$logs = Split-Path $dir
$exe = Join-Path $dir "Setwing.exe"

function Run-Setup([string] $log, [string] $file = $Setup) {
    $p = Start-Process $file -PassThru -Wait -ArgumentList @(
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
foreach ($f in "Setwing.exe", "_internal\base_library.zip", "djsuite.py", "suite_update.py", "shell.html", "icon.ico",
               "edition.txt", "segue\ai_dj\app.py", "queset\main.py", "queset\assets\web.html", "unins000.exe") {
    Must (Test-Path (Join-Path $dir $f)) "installed $f"
}
Must ((Test-Path (Join-Path $dir "fxbox\hub.py")) -eq $fx) "FX is in Dev only"
Must (@(Get-ChildItem $dir -Recurse | Where-Object { $_.FullName.Substring($dir.Length) -match "aalink|sounddevice|portaudio|midicable|rtmidi" }).Count -gt 0 -eq $fx) "FX's libraries are in Dev only"
foreach ($f in "installer", ".git", ".github", "dist", "Setwing.bat", "fxbox\fxbox hub.bat", "queset\run_queset.bat") {
    Must (-not (Test-Path (Join-Path $dir $f))) "didn't ship $f"
}
$lnk = Join-Path ([Environment]::GetFolderPath("Programs")) "$name.lnk"
Must (Test-Path $lnk) "Start menu shortcut"
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
Write-Host "shortcut: $($s.TargetPath) $($s.Arguments)"
$others = @(Get-ItemProperty HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\* -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like "Setwing*" -or $_.DisplayName -like "DJ Suite*" })
Must ($others.Count -eq 1 -and $others[0].DisplayName -eq $name) "Windows lists it as $name"
Must ($s.TargetPath -like "*\Setwing.exe") "shortcut opens Setwing.exe"
Must (Test-Path (Join-Path ([Environment]::GetFolderPath("Desktop")) "$name.lnk")) "Desktop shortcut"

# 2. The installed Setwing runs, and its updater is on (it's not a developer copy)
$env:DJSUITE_NO_POPUP = "1"  # a problem goes to the log, not a message box nobody can press
$suite = Start-Process $exe -PassThru -ArgumentList @("--no-window", "--no-autostart", "--port", "8792")
$st = $null
foreach ($i in 1..90) {  # the first start of a new exe: Windows Defender looks at it first
    Start-Sleep 1
    try { $st = Invoke-RestMethod http://127.0.0.1:8792/api/status -TimeoutSec 3; break } catch { }
}
if (-not $st) {
    Write-Host "suite exited: $($suite.HasExited) code $($suite.ExitCode)"
    Get-Content (Join-Path $env:APPDATA "$folder\djsuite.log") -Tail 30 -ErrorAction SilentlyContinue | Write-Host
    Get-ChildItem (Join-Path $env:APPDATA "$folder\logs") -ErrorAction SilentlyContinue | ForEach-Object { Get-Content $_.FullName -Tail 30 | Write-Host }
}
Stop-Process $suite -Force -ErrorAction SilentlyContinue
Must ($st -and $st.app -eq "djsuite") "installed suite answers"
Write-Host "version $($st.version), update state $($st.update.state)"
Must ($st.name -eq $name) "it is $name"
Must ($st.update.state -ne "off") "updater is on in an installed copy"

# 3. A tool runs from Setwing's folder: the setup must stop and leave it alone
$part = if ($fx) { "fxbox" } else { "segue" }
$keep = if ($fx) { "fxbox\settings.json" } else { "segue\segue-settings.json" }
$script = if ($fx) { "fxbox\hub.py" } else { "segue\ai_dj\app.py" }
Set-Content (Join-Path $dir $keep) '{"mine": true}'
# (Setwing.exe acting as Python, the way it runs fxbox: its command line names the tool's script)
$tool = Start-Process $exe -PassThru -ArgumentList @("-c", "`"import time; time.sleep(600)`"", "`"$dir\$script`"")
Start-Sleep 2
$code = Run-Setup "setup-2.log"
Must ($code -ne 0) "setup refuses while $part runs (exit $code)"
Must (-not $tool.HasExited) "setup left the running tool alone"
Must ((Get-Content "$logs\setup-2.log" -Raw) -match "folder: $part") "setup says $part is running"
Stop-Process $tool -Force
Start-Sleep 1

# 4. Nothing running: it updates in place and keeps the tool's own settings
$code = Run-Setup "setup-3.log"
Must ($code -eq 0) "setup updates in place"
Must ((Get-Content (Join-Path $dir $keep) -Raw) -match "mine") "$part's settings survived the update"

# 4b. A copy from when the app was called DJ Suite Dev updates to this one: its Update button saves this setup
# under the old name. The old program and shortcuts go, and there's still one app
$oldName = $name -replace "Setwing", "DJ Suite"
$oldSetup = Join-Path $logs "DJ-Suite-$(if ($fx) { 'Dev' } else { 'Beta' })-Setup-9.9.9.exe"
Copy-Item $Setup $oldSetup
Copy-Item $exe (Join-Path $dir "DJ Suite.exe")
$oldLnks = foreach ($where in "Programs", "Desktop") { Join-Path ([Environment]::GetFolderPath($where)) "$oldName.lnk" }
$oldLnks | ForEach-Object { Copy-Item $lnk $_ }
$code = Run-Setup "setup-4.log" $oldSetup
Must ($code -eq 0) "it updates a copy with the old name"
Must (-not (Test-Path (Join-Path $dir "DJ Suite.exe")) -and (Test-Path $exe)) "Setwing.exe took the old program's place"
Must (@($oldLnks | Where-Object { Test-Path $_ }).Count -eq 0 -and (Test-Path $lnk)) "the old shortcuts are gone"
Must ((Get-Content (Join-Path $dir $keep) -Raw) -match "mine") "$part's settings are still there"
Remove-Item $oldSetup

# 5. Uninstall: Setwing goes, the settings stay
$u = Start-Process (Join-Path $dir "unins000.exe") -PassThru -Wait -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"
foreach ($i in 1..60) {  # the uninstaller finishes in a copy of itself
    if (-not (Test-Path (Join-Path $dir "djsuite.py"))) { break }
    Start-Sleep 1
}
Must (-not (Test-Path (Join-Path $dir "djsuite.py"))) "uninstall removes Setwing"
Must (-not (Test-Path $lnk)) "uninstall removes the Start menu shortcut"
Must (Test-Path (Join-Path $dir $keep)) "uninstall keeps $part's settings"
Write-Host "All installer checks passed."
