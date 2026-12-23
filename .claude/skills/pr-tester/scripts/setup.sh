#!/usr/bin/env bash
# Prepares a Linux cloud container to run DJ Suite and all its tests. Safe to run again.
# Usage: setup.sh [venv folder]   (default ~/.dj-suite-venv)
set -euo pipefail
repo="$(cd "$(dirname "$0")/../../../.." && pwd)"
venv="${1:-$HOME/.dj-suite-venv}"
sudo=""; [ "$(id -u)" = 0 ] || sudo="sudo"
$sudo apt-get update -qq
$sudo apt-get install -y -qq python3-tk python3.12-venv libportaudio2 xvfb >/dev/null
# 3.12 by name: it's what CI uses and what python3-tk is for (plain python3 can be another one here).
/usr/bin/python3.12 -m venv --clear "$venv"
# python-rtmidi needs ALSA headers; fxbox's page and tests work without it.
"$venv/bin/pip" install -q -r "$repo/queset/requirements.txt" pytest soundfile numpy scipy sounddevice mido aalink
"$venv/bin/python" -c "import tkinter, numpy, scipy, sounddevice, mido, aalink, av, mutagen"
echo "Ready: $venv/bin/python"
