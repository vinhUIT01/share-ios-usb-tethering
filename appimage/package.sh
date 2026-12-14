#!/bin/bash
# Assemble AppDir and build Share-iPhone-x86_64.AppImage
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"
APPDIR="$ROOT/AppDir"
OUT="$ROOT/Share-iPhone-x86_64.AppImage"
PATCHELF="$ROOT/buildtools/root/usr/bin/patchelf"
[ -x "$PATCHELF" ] || PATCHELF="$(command -v patchelf)"

rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/backend/bin" "$APPDIR/usr/backend/lib" \
         "$APPDIR/usr/share/ios-tether" "$APPDIR/usr/share/doc/share-iphone"

# --- backend binaries + bundled iPhone libraries (isolated, RUNPATH) ---
cp "$ROOT/stage/usr/sbin/usbmuxd" "$APPDIR/usr/backend/bin/usbmuxd"
cp "$ROOT/stage/usr/bin/dnsmasq" "$APPDIR/usr/backend/bin/dnsmasq"
for lib in "$ROOT"/stage/usr/lib/*.so*; do
  name="$(basename "$lib")"
  case "$name" in *.la) continue ;; esac
  if [ -L "$lib" ]; then
    ln -s "$(readlink "$lib")" "$APPDIR/usr/backend/lib/$name"
  else
    cp "$lib" "$APPDIR/usr/backend/lib/$name"
  fi
done
# Drop unversioned dev symlinks (libfoo.so) and C++ plist (unused).
find "$APPDIR/usr/backend/lib" -maxdepth 1 -name '*.so' -delete
rm -f "$APPDIR"/usr/backend/lib/libplist++*
for bin in "$APPDIR"/usr/backend/bin/*; do
  "$PATCHELF" --set-rpath '$ORIGIN/../lib' "$bin"
  strip "$bin"
done
for lib in "$APPDIR"/usr/backend/lib/*.so.*.*; do
  [ -f "$lib" ] && [ ! -L "$lib" ] || continue
  "$PATCHELF" --set-rpath '$ORIGIN' "$lib"
  strip "$lib"
done

# --- Python (python-build-standalone, trimmed) ---
mkdir -p "$ROOT/buildtools/pbs-extract"
if [ ! -d "$ROOT/buildtools/pbs-extract/python" ]; then
  tar --no-same-owner -xzf "$ROOT/buildtools/pbs-stripped.tar.gz" \
      -C "$ROOT/buildtools/pbs-extract"
fi
cp -rp --no-preserve=ownership "$ROOT/buildtools/pbs-extract/python" "$APPDIR/usr/python"
PY="$APPDIR/usr/python"
rm -rf "$PY/include" "$PY/share/man" "$PY/share/terminfo" \
       "$PY/lib/python3.12/test" "$PY/lib/python3.12/idlelib" \
       "$PY/lib/python3.12/lib2to3" "$PY/lib/python3.12/ensurepip" \
       "$PY/lib/python3.12/pydoc_data" "$PY/lib/python3.12/site-packages" \
       "$PY/lib/python3.12/config-3.12-x86_64-linux-gnu" \
       "$PY/lib/itcl4.2.4" "$PY/lib/tcl8.6/demos" "$PY/lib/tk8.6/demos"
rm -f "$PY"/bin/pip* "$PY"/bin/idle* "$PY"/bin/2to3* "$PY"/bin/pydoc* \
      "$PY"/bin/python3-config "$PY"/bin/python3.12-config \
      "$PY"/lib/libpython*.so* "$PY"/lib/*.a
find "$PY" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$PY" -name '*.a' -delete
# NOTE: never strip the python-build-standalone binary/libs: strip breaks
# its relocatable ELF layout ("no version information available", symbol
# lookup error). Verified live 2026-12-12.

# --- app code ---
cp "$ROOT/app/app.py" "$ROOT/app/helper.py" "$APPDIR/usr/share/ios-tether/"

# --- licenses / versions ---
for proj in libplist libimobiledevice-glue libusbmuxd libtatsu libimobiledevice usbmuxd libusb; do
  for f in "$ROOT/src/$proj"/COPYING* "$ROOT/src/$proj"/LICENSE*; do
    [ -f "$f" ] && cp "$f" "$APPDIR/usr/share/doc/share-iphone/$proj-$(basename "$f")"
  done
done
cp "$ROOT/src/dnsmasq-2.91/COPYING" "$APPDIR/usr/share/doc/share-iphone/dnsmasq-COPYING" 2>/dev/null || true
{
  cat "$ROOT/logs/versions.txt"
  echo "libusb $(git -C "$ROOT/src/libusb" log -1 --format='%h %cs %s')"
  echo "dnsmasq 2.91 (thekelleys.org.uk tarball, minimal COPTS)"
  echo "python-build-standalone cpython-3.12.12+20251209 install_only_stripped"
  echo "built with zig cc -target x86_64-linux-gnu.2.35 (glibc floor)"
} > "$APPDIR/usr/share/doc/share-iphone/VERSIONS.txt"

# --- AppRun / desktop / icon ---
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
set -eu
APPDIR="$(dirname "$(readlink -f "$0")")"
export APPDIR
exec "$APPDIR/usr/python/bin/python3" "$APPDIR/usr/share/ios-tether/app.py" "$@"
EOF
chmod +x "$APPDIR/AppRun"
cat > "$APPDIR/share-iphone.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Share iPhone
Comment=Share internet to iPhone over USB (reverse tethering)
Exec=AppRun
Icon=share-iphone
Categories=Network;
Terminal=false
EOF
python3 "$ROOT/make-icon.py" "$APPDIR/share-iphone.png"
cp "$APPDIR/share-iphone.png" "$APPDIR/.DirIcon"

chmod -R a+rX "$APPDIR"

# --- packaging self-check: never ship a broken Python/backend again ---
PYTHONDONTWRITEBYTECODE=1 "$PY/bin/python3" --version
PYTHONDONTWRITEBYTECODE=1 "$PY/bin/python3" -c "import tkinter, tkinter.ttk, ssl, json, subprocess, queue; print('tk', tkinter.TkVersion)"
"$APPDIR/usr/backend/bin/usbmuxd" --help >/dev/null
"$APPDIR/usr/backend/bin/dnsmasq" --version >/dev/null
echo "self-check OK"
echo "AppDir size: $(du -sh "$APPDIR" | cut -f1)"
ARCH=x86_64 "$ROOT/buildtools/squashfs-root/AppRun" \
  --no-appstream "$APPDIR" "$OUT"
chmod +x "$OUT"
ls -lh "$OUT"
sha256sum "$OUT"
