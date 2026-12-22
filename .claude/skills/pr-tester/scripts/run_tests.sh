#!/usr/bin/env bash
# Runs the four test suites of a DJ Suite checkout side by side (Linux). Run setup.sh first.
# Usage: run_tests.sh [checkout] [suite|segue|fxbox|queset ...]   (default: this checkout, all four)
# Full output of each is in $TMPDIR/dj-suite-tests/<part>.log. Exit 0: all passed.
set -uo pipefail
root="$(cd "${1:-$(dirname "$0")/../../../..}" && pwd)"; shift || true
[ $# -gt 0 ] || set -- suite segue fxbox queset
py="${DJSUITE_PY:-$HOME/.dj-suite-venv/bin/python}"
logs="${TMPDIR:-/tmp}/dj-suite-tests/$(basename "$root")"; mkdir -p "$logs"
run() {
  case "$1" in
    suite)  cd "$root" && "$py" -m pytest -q tests ;;
    segue)  cd "$root/segue" && "$py" -m unittest discover -s tests -t . ;;
    fxbox)  cd "$root/fxbox" && "$py" tests.py ;;
    queset) cd "$root/queset" && xvfb-run -a "$py" -m pytest -q tests ;;
    *) echo "unknown part: $1"; return 2 ;;
  esac
}
declare -A pids
for part in "$@"; do run "$part" >"$logs/$part.log" 2>&1 & pids[$part]=$!; done
failed=0
for part in "$@"; do
  if wait "${pids[$part]}"; then echo "ok   $part: $(tail -n 1 "$logs/$part.log")"
  else failed=1; echo "FAIL $part, see $logs/$part.log"; tail -n 15 "$logs/$part.log"; fi
done
exit $failed
