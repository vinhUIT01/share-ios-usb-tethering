#!/bin/bash
# Assemble AppDir and build Share-iPhone-x86_64.AppImage
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"
APPDIR="$ROOT/AppDir"
OUT="$ROOT/Share-iPhone-x86_64.AppImage"
tools="$ROOT/buildtools/downloads"
(cd "$tools" && sha256sum -c "$ROOT/sources.sha256")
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
  tar --no-same-owner -xzf "$ROOT/buildtools/downloads/pbs-stripped.tar.gz" \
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

# Isolate the bundled loader from usbmuxd, which must use host libudev.
# Keep the real Python ELF byte-identical. Only the entry points use sharun.
docs="$APPDIR/usr/share/doc/share-iphone"
dpkg-deb -x "$tools/libc6_2.35-0ubuntu3.20_amd64.deb" "$ROOT/buildtools/glibc"
cp "$ROOT"/buildtools/glibc/lib/x86_64-linux-gnu/{ld-linux-x86-64.so.2,libc.so.6,libdl.so.2,libpthread.so.0,libutil.so.1,librt.so.1,libm.so.6} "$PY/lib/"
cp "$ROOT/buildtools/glibc/usr/share/doc/libc6/copyright" "$docs/glibc-copyright"
cp "$tools"/*-LICENSE "$docs/"

# The standalone Tk build uses X core fonts. On a minimal X server it
# displays Vietnamese as literal backslash escapes. Use Tk 8.6 with Xft
# and its matching scripts and libraries, without touching the Python ELF.
ui=$(mktemp -d)
trap 'rm -rf "$ui"' EXIT
while read -r path hash; do
  deb="$tools/xft/${path##*/}"
  echo "$hash  $deb" | sha256sum -c -
  dpkg-deb -x "$deb" "$ui"
done < "$ROOT/xft-packages.txt"
for license in "$ui"/usr/share/doc/*/copyright; do
  cp -L "$license" "$docs/$(basename "$(dirname "$license")")-copyright"
done
rm -rf "$PY/lib/tk8.6"
cp -a "$ui/usr/share/tcltk/tk8.6" "$PY/lib/"
cp -a "$ui"/{lib,usr/lib}/x86_64-linux-gnu/*.so* "$PY/lib/"
rm -f "$PY"/lib/{libbrotlienc,libexpatw}.so* \
      "$PY"/lib/python3.12/lib-dynload/{_ctypes_test,_crypt,_dbm}*.so

tar -xf "$tools/helper.tar" -C "$APPDIR" sharun dash dash-COPYING
mv "$APPDIR/dash-COPYING" "$docs/"
mv "$APPDIR/sharun" "$APPDIR/AppRun"
mkdir "$PY/.bin"
mv "$PY/bin/python3.12" "$PY/.bin/python3"
unlink "$PY/bin/python3"
cp "$APPDIR/AppRun" "$PY/bin/python3"
ln -s python3 "$PY/bin/python3.12"
printf '+\n' > "$PY/lib/lib.path"
mv "$APPDIR/usr/backend/bin/dnsmasq" "$PY/.bin/dnsmasq"
cp "$APPDIR/AppRun" "$PY/bin/dnsmasq"
ln -s ../../python/bin/dnsmasq "$APPDIR/usr/backend/bin/dnsmasq"

# --- app code ---
cp "$ROOT/app/window.py" "$ROOT/app/app.py" "$ROOT/app/helper.py" "$APPDIR/usr/share/ios-tether/"

# --- licenses / versions ---
for proj in libplist libimobiledevice-glue libusbmuxd libtatsu libimobiledevice usbmuxd libusb; do
  for f in "$ROOT/src/$proj"/COPYING* "$ROOT/src/$proj"/LICENSE*; do
    [ -f "$f" ] && cp "$f" "$APPDIR/usr/share/doc/share-iphone/$proj-$(basename "$f")"
  done
done
cp "$ROOT/src/dnsmasq-2.91/COPYING" "$APPDIR/usr/share/doc/share-iphone/dnsmasq-COPYING" 2>/dev/null || true
{
  cat "$ROOT/logs/versions.txt"
  echo "Tk 8.6.12 (Ubuntu 22.04 Xft)"
  echo "uruntime 0.8.5 DwarFS, AnyLinux sharun 3.12.1, glibc 2.35-0ubuntu3.20"
  echo "dnsmasq 2.91 (Debian upstream tarball, minimal COPTS)"
  echo "python-build-standalone cpython-3.12.12+20251209 install_only_stripped"
} > "$APPDIR/usr/share/doc/share-iphone/VERSIONS.txt"

# --- AppRun / desktop / icon ---
cat > "$APPDIR/AppRun.sh" <<'EOF'
#!/bin/sh
set -eu
export APPDIR="${APPDIR:-$SHARUN_DIR}"
exec "$APPDIR/usr/python/bin/python3" "$APPDIR/usr/share/ios-tether/app.py" "$@"
EOF
chmod +x "$APPDIR"/{AppRun,AppRun.sh,dash} "$PY/bin/"{python3,dnsmasq}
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
# The full runtime supplies mkdwarfs. Only its static lite sibling ships.
"$tools/uruntime-appimage-dwarfs-x86_64" --appimage-mkdwarfs \
  --header "$tools/uruntime-lite" --set-owner 0 --set-group 0 --set-time 0 \
  --no-history --no-create-timestamp -l 8 -C lzma:level=7 -S 24 \
  -f -i "$APPDIR" -o "$OUT"
chmod +x "$OUT"
ls -lh "$OUT"
sha256sum "$(basename "$OUT")" | tee "$OUT.sha256"
