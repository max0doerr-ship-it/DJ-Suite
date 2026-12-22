# TEMPORARY: the real DJ Suite Dev 0.6.0 (the build Max tests) updated the way its Update button does it
param([string] $Old, [string] $New)
$ErrorActionPreference = "Stop"
function Must([bool] $ok, [string] $what) { if (-not $ok) { throw "FAILED: $what" }; Write-Host "ok: $what" }
function Up([int] $port) { foreach ($i in 1..90) { Start-Sleep 1; try { return Invoke-RestMethod "http://127.0.0.1:$port/api/status" -TimeoutSec 3 } catch { } } }
$env:DJSUITE_NO_POPUP = "1"; $env:DJSUITE_CRASH_DSN = "http://test@127.0.0.1:9/1"
$here = Join-Path $env:LOCALAPPDATA "Programs\DJ Suite Dev"; $data = Join-Path $env:APPDATA "DJ Suite Dev"
Start-Process $Old -Wait -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES"
Must (Test-Path "$here\DJ Suite.exe") "0.6.0 is installed"
$p = Start-Process "$here\DJ Suite.exe" -PassThru -ArgumentList "--no-window", "--port", "8790"
$s = Up 8790
Must ($s.version -eq "0.6.0" -and $s.name -eq "DJ Suite Dev") "0.6.0 runs"
Start-Sleep 20
Get-Process "DJ Suite" | Stop-Process -Force; Start-Sleep 3
$before = @(Get-ChildItem $data -Recurse -File | Where-Object { $_.FullName -notmatch "log" } | ForEach-Object FullName)
$before | Write-Host
Set-Content "$data\settings.json" '{"mine": 1}'
New-Item -ItemType Directory -Force "$here\segue\sets", "$data\updates", "$data\QueSet" | Out-Null
Set-Content "$here\segue\sets\friday.segue-set.json" '{"keep": 1}'
Set-Content "$here\fxbox\settings.json" '{"pads": 1}'
Set-Content "$data\QueSet\written.json" '{}'
$setup = "$data\updates\DJ-Suite-Dev-Setup-0.6.1.exe"
Copy-Item $New $setup
Set-Content "$data\updates\pending.json" (@{ version = "0.6.1"; file = "DJ-Suite-Dev-Setup-0.6.1.exe"; sha256 = (Get-FileHash $setup).Hash.ToLower() } | ConvertTo-Json)
$p = Start-Process $setup -PassThru -ArgumentList "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCLOSEAPPLICATIONS", "`"/DIR=$here`"", "`"/PYTHONW=$here\DJ Suite.exe`"", "/RELAUNCH=1", "`"/LOG=$data\updates\install.log`""
$p.WaitForExit(300000) | Out-Null
Get-Content "$data\updates\install.log" -Tail 15 | Write-Host
Must ($p.ExitCode -eq 0) "the update installs"
$s = Up 8770
Must ($s.version -eq "0.6.1" -and $s.name -eq "Setwing Dev") "Setwing Dev opened again by itself"
Must (-not (Test-Path "$here\DJ Suite.exe") -and (Test-Path "$here\Setwing.exe")) "in the same folder, without the old program"
Must ((Get-Content "$data\settings.json" -Raw) -match "mine" -and (Test-Path "$here\segue\sets\friday.segue-set.json") -and (Get-Content "$here\fxbox\settings.json" -Raw) -match "pads" -and (Test-Path "$data\QueSet\written.json")) "settings, sets, pads and cue history are there"
Must (-not (Test-Path (Join-Path $env:APPDATA "Setwing Dev"))) "no second settings folder"
$apps = @(Get-ItemProperty HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\* | Where-Object { $_.DisplayName -match "DJ Suite|Setwing" } | ForEach-Object DisplayName)
Must ($apps.Count -eq 1 -and $apps[0] -eq "Setwing Dev") "Windows lists one app: $apps"
$l = @("Programs", "Desktop" | ForEach-Object { Get-ChildItem ([Environment]::GetFolderPath($_)) -Filter *.lnk } | Where-Object { $_.Name -match "DJ Suite|Setwing" } | ForEach-Object Name)
Must ($l.Count -eq 2 -and -not ($l -match "DJ Suite")) "shortcuts: $l"
Get-Process Setwing | Stop-Process -Force; Start-Sleep 3
Start-Process "$here\unins000.exe" -Wait -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES"
Start-Sleep 15
Must (-not (Test-Path "$here\djsuite.py")) "and it uninstalls"
