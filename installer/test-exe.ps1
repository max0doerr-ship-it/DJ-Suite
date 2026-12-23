# Tests Setwing.exe for real on Windows (GitHub Actions runs this on every pull request), from the
# staged folder installer\build.ps1 makes:   installer\test-exe.ps1 -App "out\Setwing"
#  1. Setwing.exe starts Segue and fxbox inside itself: every tool is a Setwing.exe helper, and no
#     Python of the computer is used.
#  2. QueSet's page runs inside it too, and analyses a track (its worker processes are Setwing.exe).
#  3. A crashed tool comes back by itself; the other tools are left alone.
#     Live's own window opens in front of Serato and closes with it, without touching Segue.
#  4. The suite crashing leaves the tools running.
#  5. Setwing's own window opens (with Serato closed, closing it closes the tools with it).
# Both builds are tested: Beta has no FX, so its checks use Segue and QueSet, and it must carry nothing of FX.
param([Parameter(Mandatory)] [string] $App)
$ErrorActionPreference = "Stop"
# On a copy: running it leaves settings and logs in its folder, and that folder is what ships
$copy = Join-Path ($env:RUNNER_TEMP ?? $env:TEMP) "dj-suite-app"
if (Test-Path $copy) { Remove-Item -Recurse -Force $copy }
Copy-Item -Recurse (Resolve-Path $App).Path $copy
$App = (Resolve-Path $copy).Path
$exe = Join-Path $App "Setwing.exe"
$edition = (Get-Content (Join-Path $App "edition.txt") -Raw).Trim()
$fx = $edition -eq "dev"
$name = if ($fx) { "Setwing Dev" } else { "Setwing Beta" }
$folder = if ($fx) { "DJ Suite Dev" } else { "Setwing Beta" }  # in %APPDATA% (edition.py)
$other = if ($fx) { "beta" } else { "dev" }
$env:APPDATA = Join-Path $env:RUNNER_TEMP "dj-suite-appdata"
if (-not $env:RUNNER_TEMP) { $env:APPDATA = Join-Path $env:TEMP "dj-suite-appdata" }
New-Item -ItemType Directory -Force $env:APPDATA | Out-Null
$env:DJSUITE_NO_POPUP = "1"
$env:DJSUITE_CRASH_DSN = "http://test@127.0.0.1:9/1"  # nobody there: a test never reaches the real one

function Must([bool] $ok, [string] $what) {
    if (-not $ok) {
        Get-ChildItem (Join-Path $env:APPDATA $folder) -Recurse -Filter *.log -ErrorAction SilentlyContinue |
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

# 0. Only Dev carries FX and the libraries it needs
$fxFiles = @(Get-ChildItem $App -Recurse | Where-Object { $_.FullName.Substring($App.Length) -match "aalink|sounddevice|portaudio|asio(?!n)|rtmidi|mido\b|midicable|\\fxbox" })
$fxFiles | Select-Object -First 8 | ForEach-Object { Write-Host "  $($_.FullName.Substring($App.Length))" }
$code = "import sys`nfor m in ('aalink', 'sounddevice', 'mido', 'rtmidi'):`n    try:`n        __import__(m)`n    except ImportError:`n        continue`n    sys.exit(7)"
$p = Start-Process $exe -PassThru -Wait -ArgumentList @("-c", "`"$code`"")
if ($fx) { Must ($fxFiles.Count -gt 0 -and $p.ExitCode -eq 7) "Dev has FX" }
else { Must ($fxFiles.Count -eq 0 -and $p.ExitCode -eq 0) "nothing of FX is in Beta (its files, nor inside the exe)" }

# 0b. The first start brings the older DJ Suite's settings, and leaves that one as it was. Not while it runs.
$old = Join-Path $env:APPDATA "DJ Suite"
$oldApp = Join-Path $env:LOCALAPPDATA "Programs\DJ Suite"
$madeOldApp = -not (Test-Path $oldApp)
New-Item -ItemType Directory -Force $old, (Join-Path $env:APPDATA "QueSet"), "$oldApp\segue\sets", "$oldApp\fxbox" | Out-Null
Set-Content "$old\settings.json" '{"mine": 1}'
Set-Content (Join-Path $env:APPDATA "QueSet\written.json") '{}'
Set-Content "$oldApp\segue\sets\friday.segue-set.json" '{}'
Set-Content "$oldApp\fxbox\settings.json" '{}'
# (a stand-in for a Segue left behind; DJSUITE_NO_POPUP counts as a No to closing it)
$busyPy = Join-Path $env:APPDATA "busy.py"
Set-Content $busyPy @'
import http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"app": "segue"}')
http.server.HTTPServer(("127.0.0.1", 8766), H).serve_forever()
'@
$busy = Start-Process python -PassThru -ArgumentList "`"$busyPy`""
Must (Wait-For { (Get-Json "http://127.0.0.1:8766/api/whoami") -ne $null } 20) "the stand-in answers"
$p = Start-Process $exe -PassThru -Wait -ArgumentList @("--no-window", "--no-autostart", "--port", "8790")
Stop-Process $busy -Force
Start-Sleep 1
Must ($p.ExitCode -eq 1 -and -not (Test-Path (Join-Path $env:APPDATA "$folder\settings.json"))) "waits for the older DJ Suite to close"

# 1. Segue and fxbox start inside Setwing.exe
$suite = Start-Process $exe -PassThru -ArgumentList @("--no-window", "--port", "8790")
Must (Wait-For { (Status) -ne $null } 60) "Setwing.exe answers"
$own = Join-Path $env:APPDATA $folder
Must ((Test-Path "$own\settings.json") -and (Test-Path "$own\QueSet\written.json") -and
      (Test-Path "$App\segue\sets\friday.segue-set.json") -and ((Test-Path "$App\fxbox\settings.json") -eq $fx)) "the older DJ Suite's settings, sets and cue history came along"
Must ((Test-Path "$old\settings.json") -and (Test-Path "$oldApp\segue\sets\friday.segue-set.json")) "and the older DJ Suite still has them"
if ($madeOldApp) { Remove-Item -Recurse -Force $oldApp }
Must ((Status).edition -eq $edition) "it says it's $name"
function Fx-Ok($s) { if ($fx) { $s.fxbox.state -eq "running" } else { $s.fxbox.state -eq "later" } }
Must (Wait-For { $s = Status; $s.segue.state -eq "running" -and (Fx-Ok $s) } 120) "Segue runs (and fxbox, in Dev)"
$h = Helpers
$h | ForEach-Object { Write-Host "  helper $($_.ProcessId): $($_.CommandLine)" }
Must (@($h | Where-Object { $_.CommandLine -like "*hub.py*" }).Count -eq [int] $fx) "fxbox is a Setwing.exe helper (Dev only)"
Must (@($h | Where-Object { $_.CommandLine -like "*-m ai_dj*" }).Count -eq 1) "Segue is a Setwing.exe helper"
$py = Get-CimInstance Win32_Process | Where-Object { $_.Name -like "python*" -and $_.CommandLine -like "*$App*" }
Must (-not $py) "no Python of the computer runs a tool"

# 1b. The set builder on a phone: turned on next to everything else, it answers on the network with its link only
$phone = Post-Json "http://127.0.0.1:8766/api/phone/on" @{}
Must ($phone.running -and $phone.url) "the set builder on the phone turns on $($phone.error)"
Must ((Invoke-WebRequest $phone.url -TimeoutSec 10).Content -match "<title>") "the phone's link opens the set builder"
$r = Invoke-WebRequest ($phone.url -replace "\?.*", "") -TimeoutSec 10 -SkipHttpErrorCheck
Must ($r.StatusCode -eq 403) "without the link nobody gets in"
Post-Json "http://127.0.0.1:8766/api/phone/off" @{} | Out-Null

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
Must $analyzed "QueSet analyses a track inside Setwing.exe"
Must ($q.counts.failed -eq 0) "the analysis didn't fail"

# 3. A part crashes (fxbox; QueSet in Beta): it comes back, Segue is left alone
$segue = Helpers | Where-Object { $_.CommandLine -like "*-m ai_dj*" }
$part = if ($fx) { "fxbox" } else { "queset" }
$script = if ($fx) { "*hub.py*" } else { "*main.py*--web*" }
$victim = Helpers | Where-Object { $_.CommandLine -like $script } | Select-Object -First 1
Stop-Process -Id $victim.ProcessId -Force
Must (Wait-For { $s = Status; $s.$part.state -eq "running" -and $s.$part.note -like "*started it again*" } 90) "a crashed $part restarts by itself"
Must ((Get-Process -Id $segue.ProcessId -ErrorAction SilentlyContinue) -ne $null) "Segue wasn't touched"
Must (Wait-For { Test-Path "$own\crash-reports\report-*.json" } 15) "a report about that crash waits for the tester's yes"
$report = Get-Content (Get-ChildItem "$own\crash-reports\report-*.json" | Select-Object -First 1).FullName -Raw
Write-Host "  $($report -replace '\s+', ' ')"
Must ($report -match "`"environment`": `"$edition`"" -and $report -notmatch [regex]::Escape($env:USERNAME)) "it says $edition, and nothing about who"
$said = Post-Json "http://127.0.0.1:8790/api/feedback" @{ text = "a test"; contact = "" }
Must ($said.ok -and (Test-Path "$own\feedback\report-*.json")) "feedback is kept to be sent"

# 3a. Live's own window: opens with Serato, in front of it without taking the keyboard, and closes with it.
# A stand-in Serato: a full-screen window with its title, from a program with its name.
Add-Type @'
using System; using System.Runtime.InteropServices; using System.Text;
public static class Win {
    public delegate bool Each(IntPtr h, IntPtr p);
    [DllImport("user32.dll")] public static extern bool EnumWindows(Each f, IntPtr p);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr h, int i);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr h, uint how);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out Rect r);
    [StructLayout(LayoutKind.Sequential)] public struct Rect { public int L, T, R, B; }
    public static IntPtr Find(uint pid, string title) {
        IntPtr found = IntPtr.Zero;
        EnumWindows((h, p) => {
            uint own; GetWindowThreadProcessId(h, out own);
            var s = new StringBuilder(200); GetWindowText(h, s, 200);
            if (own == pid && IsWindowVisible(h) && s.ToString() == title) { found = h; return false; }
            return true;
        }, IntPtr.Zero);
        return found;
    }
    public static bool Above(IntPtr a, IntPtr b) {  // a is somewhere in front of b
        for (IntPtr h = GetWindow(b, 3); h != IntPtr.Zero; h = GetWindow(h, 3)) if (h == a) return true;
        return false;
    }
}
'@
$fake = Join-Path $env:APPDATA "Serato DJ Pro.exe"
$make = Join-Path $env:APPDATA "make-serato.ps1"
Set-Content $make @"
Add-Type -OutputAssembly '$fake' -OutputType WindowsApplication -ReferencedAssemblies System.Windows.Forms, System.Drawing -TypeDefinition @'
using System.Windows.Forms;
class P { static void Main() { Application.Run(new Form { Text = "Serato DJ Pro", FormBorderStyle = FormBorderStyle.None, WindowState = FormWindowState.Maximized, BackColor = System.Drawing.Color.DimGray }); } }
'@
"@
powershell.exe -NoProfile -ExecutionPolicy Bypass -File $make  # Windows' own PowerShell can make an .exe
Must (Test-Path $fake) "there is a stand-in Serato"
function Live-Window() { Helpers | Where-Object { $_.CommandLine -like "*-m ai_dj --window*" } | Select-Object -First 1 }
function Live-Handle() { $l = Live-Window; if ($l) { [Win]::Find($l.ProcessId, "Live") } else { [IntPtr]::Zero } }
if ((Status).live_window.can) {
    Must (-not (Status).live_window.open) "Live has no window of its own without Serato"
    $serato = Start-Process $fake -PassThru
    Must (Wait-For { $serato.Refresh(); $serato.MainWindowHandle -ne 0 -and [Win]::GetForegroundWindow() -eq $serato.MainWindowHandle } 5) "the stand-in Serato has the keyboard"
    Must (Wait-For { (Live-Handle) -ne [IntPtr]::Zero } 60) "Serato opens: Live opens in its own window"
    Start-Sleep 8  # the page loads, and it goes to its corner
    $h = Live-Handle; $serato.Refresh(); $sh = $serato.MainWindowHandle
    Must (([Win]::GetWindowLong($h, -20) -band 8) -ne 0 -and [Win]::Above($h, $sh)) "it is always on top, in front of Serato"
    Must ([Win]::GetForegroundWindow() -eq $sh) "Serato still has the keyboard"
    $r = New-Object Win+Rect; $sr = New-Object Win+Rect
    [Win]::GetWindowRect($h, [ref] $r) | Out-Null; [Win]::GetWindowRect($sh, [ref] $sr) | Out-Null
    Write-Host "  Live: $($r.L),$($r.T) to $($r.R),$($r.B); Serato: $($sr.L),$($sr.T) to $($sr.R),$($sr.B)"
    Must ([Math]::Abs($r.R - $sr.R) -le 12 -and [Math]::Abs($r.B - $sr.B) -le 12) "it sits in Serato's bottom right corner"
    Must ((Status).live_window.open) "Setwing knows it is open"
    Stop-Process $serato -Force
    Must (Wait-For { -not (Live-Window) } 20) "Serato closes: so does Live's window"
    Must ((Post-Json "http://127.0.0.1:8790/api/live-window" @{ open = $true }).open) "Pop out opens it without Serato"
    Must (Wait-For { (Live-Handle) -ne [IntPtr]::Zero } 60) "and there it is"
    Post-Json "http://127.0.0.1:8790/api/live-window" @{ open = $false } | Out-Null
    Must (Wait-For { -not (Live-Window) } 10) "and closes it"
    Must ((Get-Process -Id $segue.ProcessId -ErrorAction SilentlyContinue) -ne $null -and (Status).segue.state -eq "running") "Segue kept running all along"
} else { Write-Host "::warning::WebView2 isn't on this runner: Live's window not tested" }

# 3b. The other build opened meanwhile: it says so, exits, and touches nothing
$twin = Join-Path (Split-Path $env:APPDATA) "dj-suite-other"
Copy-Item -Recurse $App $twin
Set-Content "$twin\edition.txt" $other -Encoding ascii
$p = Start-Process "$twin\Setwing.exe" -PassThru -Wait -ArgumentList @("--no-window", "--port", "8790")
Must ($p.ExitCode -eq 1) "the other build doesn't open next to this one"
$p = Start-Process "$twin\Setwing.exe" -PassThru -Wait -ArgumentList @("--no-window", "--port", "8793")
Must ($p.ExitCode -eq 1) "nor on parts this one still runs"
Must ((Get-Process -Id $segue.ProcessId -ErrorAction SilentlyContinue) -ne $null -and (Status).segue.state -eq "running") "and this one kept running"
Remove-Item -Recurse -Force $twin

# 4. The suite itself crashes: the tools keep running
Stop-Process -Id $suite.Id -Force
Start-Sleep 3
Must (((Port-Open 8765) -eq $fx) -and (Port-Open 8766)) "the suite crashing leaves its parts running"
Stop-All

# 5. Setwing's own window, and closing it closes the tools
$wv = $false
foreach ($k in "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
               "HKCU:\Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}") {
    if (Test-Path $k) { $wv = $true }
}
Write-Host "  WebView2 installed: $wv"
$env:DJSUITE_TRACE = "15"  # if it hangs, trace.log shows where
$win = Start-Process $exe -PassThru -ArgumentList @("--port", "8791")
$env:DJSUITE_TRACE = ""
$shown = Wait-For { $p = Get-Process -Id $win.Id -ErrorAction SilentlyContinue; $p -and $p.MainWindowTitle -eq $name } 60
Get-Process -Id $win.Id -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  window: '$($_.MainWindowTitle)' handle $($_.MainWindowHandle)" }
Must (Wait-For { $s = Status 8791; $s -and $s.segue.state -eq "running" -and (Fx-Ok $s) } 40) "tools run with the window"
if ($wv) {
    Must $shown "Setwing.exe opens its own window titled $name"
    $p = Get-Process -Id $win.Id
    Must ($p.MainWindowHandle -ne 0) "the window belongs to Setwing.exe (not a browser)"
    $p.CloseMainWindow() | Out-Null
    Must (Wait-For { $null -eq (Get-Process -Id $win.Id -ErrorAction SilentlyContinue) } 30) "closing the window closes Setwing"
    Must (Wait-For { -not (Port-Open 8765) -and -not (Port-Open 8766) } 15) "closing Setwing closes fxbox and Segue too"
    Must (@(Helpers).Count -eq 0) "nothing of Setwing is left running"
} else {
    Write-Host "::warning::WebView2 isn't on this runner: Setwing used Edge's app mode, window test skipped"
}
Stop-All
Write-Host "All Setwing.exe checks passed."
