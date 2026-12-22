#!/bin/bash
# Run against the packaged interpreter and staged backend. No root required.
set -euo pipefail
cd "$(dirname "$0")"
image=Share-iPhone-x86_64.AppImage
sha256sum -c "$image.sha256"
stat -c '%s bytes' "$image"
export APPIMAGE="$PWD/$image"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
(cd "$work" && "$APPIMAGE" --appimage-extract >/dev/null)
export APPDIR="$work/AppDir" PYTHONDONTWRITEBYTECODE=1
py="$APPDIR/usr/python/bin/python3"
ruff check app tests make-icon.py
mypy --strict app tests make-icon.py
bandit -r app -ll
shellcheck -S warning ./*.sh ../share-iphone.sh "$APPDIR/AppRun.sh"
python3 tests/audit.py
"$py" -c 'import tkinter, tkinter.ttk, ssl, json, subprocess, queue; print("Tk", tkinter.TkVersion)'
"$APPDIR/usr/backend/bin/usbmuxd" --help >/dev/null
"$APPDIR/usr/backend/bin/dnsmasq" --version >/dev/null
env -u DISPLAY "$APPDIR/AppRun" --help
timeout 120 "$py" -m unittest discover tests -v
timeout 90 xvfb-run -a "$py" tests/test_gui_xvfb.py
timeout 45 xvfb-run -a "$py" tests/gui_crash.py
timeout 120 "$py" tests/cli_screen.py
