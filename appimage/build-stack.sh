#!/bin/bash
# Build iPhone connection stack from source into stage/ (prefix=/usr, DESTDIR=stage)
# Bundled later into AppImage; nothing installed systemwide on Morton's laptop.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"
STAGE="$ROOT/stage"
SRC="$ROOT/src"
export PKG_CONFIG_PATH="$STAGE/usr/lib/pkgconfig:$STAGE/usr/lib/x86_64-linux-gnu/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
export CFLAGS="-O2 -g -std=gnu11 -I$STAGE/usr/include -I$STAGE/usr/include/libusb-1.0"
export LDFLAGS="-L$STAGE/usr/lib -Wl,-rpath-link,$STAGE/usr/lib"
mkdir -p "$STAGE" logs

build() {
  local name="$1"; shift
  echo "===== BUILD $name ====="
  cd "$SRC/$name"
  # Upstream git-version-gen requires a version in source archives.
  awk '/^Version / {print $2; exit}' NEWS > .tarball-version
  NOCONFIGURE=1 ./autogen.sh >"$ROOT/logs/$name-autogen.log" 2>&1
  ./configure --prefix=/usr --libdir=/usr/lib --disable-static "$@" \
      >"$ROOT/logs/$name-configure.log" 2>&1
  make -j"$(nproc)" >"$ROOT/logs/$name-make.log" 2>&1
  make install DESTDIR="$STAGE" >"$ROOT/logs/$name-install.log" 2>&1
  # .la files record libdir=/usr/lib; point them at stage for later builds
  sed -i -e "s|libdir='/usr/lib'|libdir='$STAGE/usr/lib'|" -e "s| /usr/lib/lib| $STAGE/usr/lib/lib|g" "$STAGE"/usr/lib/*.la 2>/dev/null || true
  echo "OK $name"
}


build libplist --without-cython
build libimobiledevice-glue
build libusbmuxd --without-cython
build libtatsu
build libimobiledevice --without-cython
build usbmuxd --without-systemd --with-udev=no

echo "===== STAGE CONTENTS ====="
find "$STAGE/usr" -maxdepth 3 \( -name '*.so*' -o -name 'usbmuxd' -o -name 'iproxy' \) | sort
echo "===== ldd usbmuxd (stage libs first) ====="
LD_LIBRARY_PATH="$STAGE/usr/lib" ldd "$STAGE/usr/sbin/usbmuxd" || LD_LIBRARY_PATH="$STAGE/usr/lib" ldd "$STAGE/usr/bin/usbmuxd"
