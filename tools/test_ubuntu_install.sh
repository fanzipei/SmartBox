#!/bin/bash
# Test an installed package on a disposable Ubuntu desktop session.
set -euo pipefail
export HOME="$(mktemp -d)"
export XDG_RUNTIME_DIR="$(mktemp -d)"
export XDG_DATA_HOME="$HOME/.local/share"
export LIBGL_ALWAYS_SOFTWARE=1
export PYTHONPATH="$PWD/build/engine"
export SMARTBOX_TEST_KEYRING=1
mkdir -p "$XDG_DATA_HOME"
printf 'temporary-test-password' | gnome-keyring-daemon --unlock --components=secrets
python -B tools/bench_release.py
python -B tools/check_release.py /opt/smartbox/worker
python -B tools/test_mac_launch.py /usr/bin/smartbox
