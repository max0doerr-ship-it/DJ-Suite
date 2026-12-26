#!/usr/bin/env bash
# Puts Setwing together on a Mac, like build.ps1 does on Windows:
#   installer/build-mac.sh dev|beta   ->   dist-mac/Setwing-Dev-mac-arm64.dmg (or -x86_64, or Beta)
# It is made for the kind of Mac it runs on: Apple chip (arm64) or Intel (x86_64).
# The app is signed "ad hoc", so not with an Apple developer account: the first time, macOS only opens it
# after "Open Anyway" in its settings (the text file in the download says how).
set -euo pipefail
cd "$(dirname "$0")/.."
export DJSUITE_BUILD="${1:?dev or beta}"
case "$DJSUITE_BUILD" in dev) name="Setwing Dev" ;; beta) name="Setwing Beta" ;; *) echo "dev or beta"; exit 2 ;; esac
out="dist-mac"; app="build/dist/$name.app"; res="$app/Contents/Resources/setwing"

needs=(-r queset/requirements.txt)
[ "$DJSUITE_BUILD" = beta ] || needs+=(-r fxbox/requirements.txt)
python -m pip install --disable-pip-version-check -q pyinstaller pywebview pillow "${needs[@]}"
python installer/exe_deps.py --check   # every library the tools import is packed
python -m PyInstaller --noconfirm --clean --distpath build/dist --workpath build/work installer/dj-suite.spec

# The window's files, and the parts' code, which runs from a copy outside the app (mac.py)
mkdir -p "$res/parts"
cp shell.html logo.png icon.ico "$res/"
[ "$DJSUITE_BUILD" = beta ] || cp logo-dev.png icon-dev.ico "$res/"
printf '%s\n' "$DJSUITE_BUILD" > "$res/edition.txt"
parts=(segue queset djsuite.py edition.py mac.py crash_reports.py suite_update.py)
[ "$DJSUITE_BUILD" = beta ] || parts+=(fxbox)
git archive HEAD "${parts[@]}" | tar -x -C "$res/parts"
(cd "$res/parts" && rm -rf segue/tests segue/tools queset/tests queset/tools && find . -name '*.bat' -delete)
printf '%s %s\n' "$(git rev-parse HEAD)" "$(date -u +%Y%m%d%H%M%S)" > "$res/parts/build.txt"

codesign --force --deep --sign - "$app"
codesign --verify --deep --strict "$app"

rm -rf "$out" build/dmg; mkdir -p "$out" build/dmg
ditto "$app" "build/dmg/$name.app"
ln -s /Applications build/dmg/Applications
sed "s/@NAME@/$name/g" installer/mac-first-time.txt > "build/dmg/Open me first.txt"
dmg="$out/${name// /-}-mac-$(uname -m).dmg"
for try in 1 2 3; do  # hdiutil sometimes says "Resource busy"
  hdiutil create -volname "$name" -srcfolder build/dmg -ov -format UDZO "$dmg" && break
  [ "$try" = 3 ] && exit 1; sleep 5
done
ls -lh "$out"
