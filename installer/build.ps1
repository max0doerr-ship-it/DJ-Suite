# Puts DJ Suite together on Windows: builds DJ Suite.exe (installer/dj-suite.spec) and stages the
# finished "DJ Suite" folder that the setup and the zip are made from. The release and the tests
# both run this, so what is tested is what ships.
#   installer\build.ps1 [-Out out]   ->   out\DJ Suite\DJ Suite.exe, djsuite.py, segue\, fxbox\, queset\ ...
param([string] $Out = "out")
$ErrorActionPreference = "Stop"

python -m pip install --disable-pip-version-check -q pyinstaller pywebview -r queset/requirements.txt -r fxbox/requirements.txt
if ($LASTEXITCODE) { exit $LASTEXITCODE }
python installer/exe_deps.py --check   # every library the tools import is packed
if ($LASTEXITCODE) { exit $LASTEXITCODE }
python -m PyInstaller --noconfirm --clean --distpath build\dist --workpath build\work installer\dj-suite.spec
if ($LASTEXITCODE) { exit $LASTEXITCODE }

$stage = Join-Path $Out "DJ Suite"
if (Test-Path $Out) { Remove-Item -Recurse -Force $Out }
git archive --format=zip --prefix="DJ Suite/" -o base.zip HEAD
Expand-Archive base.zip -DestinationPath $Out
Remove-Item base.zip
# Only DJ Suite.exe starts things now: the old launchers and developer files don't ship
foreach ($f in ".github", "installer", "tests", "djsuite_exe.py", "DJ Suite.bat", "queset\tests", "queset\tools",
               "queset\run_queset.bat", "queset\build_exe.bat", "segue\tests", "segue\tools",
               "fxbox\fxbox hub.bat", "fxbox\fxbox hub (show errors).bat", "fxbox\install.bat", "fxbox\start-demo.bat",
               "robot") {
    $p = Join-Path $stage $f
    if (Test-Path $p) { Remove-Item -Recurse -Force $p }
}
Copy-Item -Recurse -Force "build\dist\DJ Suite\*" $stage
Write-Host "Staged $stage"
Get-ChildItem $stage | Format-Table Name, Length -AutoSize | Out-String | Write-Host
