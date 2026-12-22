# Takes pictures of a setup's pages the way Max sees them (Welcome, Installing,
# Finished), to check the setup's look without a Windows computer at hand. GitHub Actions runs it
# after the installer test and keeps the pictures as the run's "setup-screenshots" download.
#   installer\screenshot-setup.ps1 -Setup dist\DJ-Suite-Beta-Setup.exe -Out setup-screenshots
# Installs into a temporary folder and uninstalls again afterwards.
param([Parameter(Mandatory)] [string] $Setup, [string] $Out = "setup-screenshots")
$ErrorActionPreference = "Stop"
$name = if ((Split-Path $Setup -Leaf) -like "*-Dev-*") { "DJ Suite Dev" } else { "DJ Suite Beta" }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class Win {
    public delegate bool EnumProc(IntPtr h, IntPtr p);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc f, IntPtr p);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr h, int a, out RECT r, int size);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr h, EnumProc f, IntPtr p);
    public static bool HasButton(IntPtr w, string text) {
        bool found = false;
        EnumChildWindows(w, (h, p) => {
            var s = new StringBuilder(256);
            GetWindowText(h, s, 256);
            if (IsWindowVisible(h) && s.ToString() == text) { found = true; return false; }
            return true;
        }, IntPtr.Zero);
        return found;
    }
    public static IntPtr Find(string title) {
        IntPtr found = IntPtr.Zero;
        EnumWindows((h, p) => {
            var s = new StringBuilder(256);
            GetWindowText(h, s, 256);
            if (IsWindowVisible(h) && s.ToString() == title) { found = h; return false; }
            return true;
        }, IntPtr.Zero);
        return found;
    }
}
"@

$dir = Join-Path ($env:RUNNER_TEMP ?? $env:TEMP) "DJ Suite screenshots"
New-Item -ItemType Directory -Force $Out | Out-Null

function Wizard([int] $seconds = 30) {
    for ($i = 0; $i -lt $seconds * 4; $i++) {
        $h = [Win]::Find("$name Setup")
        if ($h -ne [IntPtr]::Zero) { return $h }
        Start-Sleep -Milliseconds 250
    }
    throw "Setup's window didn't appear"
}
function Shot([IntPtr] $h, [string] $name) {
    [Win]::SetForegroundWindow($h) | Out-Null
    Start-Sleep -Milliseconds 700
    $r = New-Object Win+RECT
    [Win]::DwmGetWindowAttribute($h, 9, [ref] $r, 16) | Out-Null  # frame without the shadow
    $w = $r.Right - $r.Left; $hh = $r.Bottom - $r.Top
    $bmp = New-Object System.Drawing.Bitmap $w, $hh
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($r.Left, $r.Top, 0, 0, $bmp.Size)
    $bmp.Save((Join-Path $Out "$name.png"), [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose(); $bmp.Dispose()
    Write-Host "saved $name.png ($w x $hh)"
    if ($env:SETUP_SHOTS_TO_LOG) {  # for checking the pictures where the download isn't reachable
        Write-Host "PNG-BASE64 $name $([Convert]::ToBase64String([IO.File]::ReadAllBytes((Join-Path $Out "$name.png"))))"
    }
}
function Press([IntPtr] $h, [string] $keys) {
    [Win]::SetForegroundWindow($h) | Out-Null
    Start-Sleep -Milliseconds 300
    [System.Windows.Forms.SendKeys]::SendWait($keys)
}

$p = Start-Process $Setup -PassThru -ArgumentList @("/DIR=`"$dir`"", "/NOCLOSEAPPLICATIONS")
try {
    $h = Wizard
    Shot $h "1-welcome"
    Press $h "{ENTER}"                                   # Install
    for ($i = 0; $i -lt 20 -and -not (Test-Path (Join-Path $dir "DJ Suite.exe")); $i++) { Start-Sleep -Milliseconds 250 }
    Shot (Wizard) "2-installing"
    $h = Wizard
    for ($i = 0; $i -lt 480 -and -not [Win]::HasButton($h, "&Finish"); $i++) { Start-Sleep -Milliseconds 500 }
    Start-Sleep -Seconds 1
    Shot $h "3-finished"
    Press $h "{ENTER}"                                   # Finish (opens DJ Suite, closed below)
    $p.WaitForExit(30000) | Out-Null
} finally {
    if (!$p.HasExited) { $p.Kill() }
    Get-Process "DJ Suite" -ErrorAction SilentlyContinue | Stop-Process -Force
    $un = Join-Path $dir "unins000.exe"
    Start-Sleep -Seconds 2
    if (Test-Path $un) { Start-Process $un -Wait -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES" }
}
