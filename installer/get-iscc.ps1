# Prints the path of an Inno Setup compiler (ISCC.exe) new enough for Setup's dark look (6.6+).
# Uses the installed Inno Setup 6 when it is new enough, otherwise unpacks Inno Setup from its
# NuGet package (Tools.InnoSetup) into installer\.iscc. Used by the release and test workflows:
#   $iscc = installer\get-iscc.ps1
param([string]$Version = "6.7.1")
$ErrorActionPreference = "Stop"

$installed = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (Test-Path $installed) {
  $v = [version](Get-Item $installed).VersionInfo.ProductVersion.Split(" ")[0]
  if ($v -ge [version]"6.6.0") { return $installed }
  Write-Host "Inno Setup $v is too old for Setup's dark look: using $Version from NuGet"
}

$dir = Join-Path $PSScriptRoot ".iscc"
$iscc = Join-Path $dir "tools\ISCC.exe"
if (!(Test-Path $iscc)) {
  $pkg = Join-Path $env:TEMP "tools.innosetup.$Version.nupkg"
  Invoke-WebRequest "https://api.nuget.org/v3-flatcontainer/tools.innosetup/$Version/tools.innosetup.$Version.nupkg" -OutFile $pkg
  Expand-Archive $pkg -DestinationPath $dir -Force
}
return $iscc
