#!/bin/bash
# Build libusb WITH udev hotplug into stage/ (glibc 2.35 floor).
# v1/v2 used --disable-udev: netlink hotplug under dropped-privilege
# usbmux user missed iPhone re-enumeration after Mode 3 switch (2026-12-12).
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"
mkdir -p logs stage
export CFLAGS="-O2 -g -std=gnu11"
cd src/libusb
NOCONFIGURE=1 ./autogen.sh >"$ROOT/logs/libusb-autogen.log" 2>&1
./configure --prefix=/usr --libdir=/usr/lib --disable-static --enable-udev \
    >"$ROOT/logs/libusb-configure.log" 2>&1
grep -q '#define HAVE_LIBUDEV 1' config.h || { echo "HAVE_LIBUDEV not enabled"; exit 1; }
make -j"$(nproc)" >"$ROOT/logs/libusb-make.log" 2>&1
make install DESTDIR="$ROOT/stage" >"$ROOT/logs/libusb-install.log" 2>&1
sed -i -e "s|libdir='/usr/lib'|libdir='$ROOT/stage/usr/lib'|" "$ROOT"/stage/usr/lib/libusb-1.0.la 2>/dev/null || true
echo "OK libusb (udev)"
ldd "$ROOT/stage/usr/lib/libusb-1.0.so.0" | grep -E 'udev|libc'
objdump -T "$ROOT/stage/usr/lib/libusb-1.0.so.0" | grep -o 'GLIBC_[0-9.]*' | sort -V | tail -1
