# Gets a GitHub Windows machine ready for the robot DJ: a virtual MIDI cable (for the LPD8 it plays
# and for fxbox's own port), a full-size screen, and an Edge that doesn't greet anyone.
$ErrorActionPreference = "Stop"
python -m pip install --disable-pip-version-check -q -r robot/requirements.txt -r fxbox/requirements.txt -r queset/requirements.txt
if ($LASTEXITCODE) { exit $LASTEXITCODE }

$tmp = Join-Path $env:RUNNER_TEMP "loopmidi"
New-Item -ItemType Directory -Force $tmp | Out-Null
foreach ($try in 1..3) {
    try {
        Invoke-WebRequest https://www.tobias-erichsen.de/wp-content/uploads/2020/01/loopMIDISetup_1_0_16_27.zip -OutFile "$tmp\loopmidi.zip"
        break
    } catch { if ($try -eq 3) { throw }; Start-Sleep 10 }
}
Expand-Archive "$tmp\loopmidi.zip" "$tmp\setup" -Force
$setup = (Get-ChildItem "$tmp\setup" -Recurse -Filter *.exe)[0].FullName
$sig = Get-AuthenticodeSignature $setup
Write-Host "loopMIDI: $($sig.Status) $($sig.SignerCertificate.Subject)"
if ($sig.Status -ne "Valid") { throw "loopMIDI's setup isn't signed properly" }
$p = Start-Process $setup -ArgumentList "/quiet", "/norestart" -PassThru
if (-not $p.WaitForExit(120000)) { throw "loopMIDI's setup hangs" }
if (-not (Test-Path "$env:WINDIR\System32\teVirtualMIDI64.dll")) { throw "loopMIDI's driver isn't there (exit $($p.ExitCode))" }

$edge = "HKLM:\SOFTWARE\Policies\Microsoft\Edge"
New-Item $edge -Force | Out-Null
Set-ItemProperty $edge HideFirstRunExperience 1 -Type DWord
Set-ItemProperty $edge DefaultBrowserSettingEnabled 0 -Type DWord
Set-DisplayResolution -Width 1920 -Height 1080 -Force
