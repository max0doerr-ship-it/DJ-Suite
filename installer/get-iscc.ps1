# Prints the path of the Inno Setup compiler (ISCC.exe) that builds DJ-Suite-Setup.exe.
# Always the same pinned version (6.6+ is needed for Setup's dark look), unpacked from its NuGet
# package (Tools.InnoSetup) into installer\.iscc, so every build looks the same whatever Inno
# Setup the computer has. Used by the release and test workflows:
#   $iscc = installer\get-iscc.ps1
param([string]$Version = "6.7.1")
$ErrorActionPreference = "Stop"

$dir = Join-Path $PSScriptRoot ".iscc\$Version"
$iscc = Join-Path $dir "tools\ISCC.exe"
if (!(Test-Path $iscc)) {
  $pkg = Join-Path ([IO.Path]::GetTempPath()) "tools.innosetup.$Version.nupkg"
  Invoke-WebRequest "https://api.nuget.org/v3-flatcontainer/tools.innosetup/$Version/tools.innosetup.$Version.nupkg" -OutFile $pkg
  Expand-Archive $pkg -DestinationPath $dir -Force
}
return $iscc
