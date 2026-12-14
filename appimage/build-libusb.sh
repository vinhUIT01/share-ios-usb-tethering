#!/bin/bash
# Build libusb WITH udev hotplug into stage/ (glibc 2.35 floor via zig cc).
# v1/v2 used --disable-udev: netlink hotplug under dropped-privilege
# usbmux user missed iPhone re-enumeration after Mode 3 switch (2026-12-12).
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"
export PATH="$ROOT/buildtools/root/usr/bin:$PATH"
export PERL5LIB="$ROOT/buildtools/root/usr/share/autoconf:$ROOT/buildtools/root/usr/share/automake-1.16${PERL5LIB:+:$PERL5LIB}"
export ACLOCAL_PATH="$ROOT/buildtools/root/usr/share/aclocal"
export autom4te_perllibdir="$ROOT/buildtools/root/usr/share/autoconf"
export AUTOCONF="$ROOT/buildtools/root/usr/bin/autoconf"
export AUTOHEADER="$ROOT/buildtools/root/usr/bin/autoheader"
export AUTOM4TE="$ROOT/buildtools/root/usr/bin/autom4te"
export ACLOCAL="$ROOT/buildtools/root/usr/bin/aclocal-1.16 -I $ROOT/buildtools/root/usr/share/aclocal"
export LIBTOOLIZE="$ROOT/buildtools/root/usr/bin/libtoolize"
export AUTOMAKE="$ROOT/buildtools/root/usr/bin/automake-1.16"
export CC="$ROOT/buildtools/bin/zcc"
export AR="$ROOT/buildtools/bin/zar"
export RANLIB="$ROOT/buildtools/bin/zranlib"
export CFLAGS="-O2 -g -std=gnu11"
export PKG_CONFIG_PATH="$ROOT/buildtools/root/usr/lib/x86_64-linux-gnu/pkgconfig:/usr/lib/x86_64-linux-gnu/pkgconfig"
cd src/libusb
git clean -fdx -q
cp -f "$ROOT/buildtools/root/usr/share/misc/config.guess" "$ROOT/buildtools/root/usr/share/misc/config.sub" . 2>/dev/null || true
NOCONFIGURE=1 ./autogen.sh >"$ROOT/logs/libusb-autogen.log" 2>&1
./configure --prefix=/usr --libdir=/usr/lib --disable-static --enable-udev \
    >"$ROOT/logs/libusb-configure.log" 2>&1
grep -q '#define HAVE_LIBUDEV 1' config.h || { echo "HAVE_LIBUDEV not enabled"; exit 1; }
make -j"$(nproc)" >"$ROOT/logs/libusb-make.log" 2>&1
make install DESTDIR="$ROOT/stage" >"$ROOT/logs/libusb-install.log" 2>&1
sed -i -e "s|libdir='/usr/lib'|libdir='$ROOT/stage/usr/lib'|" "$ROOT"/stage/usr/lib/libusb-1.0.la 2>/dev/null || true
echo "OK libusb (udev)"
ldd "$ROOT/stage/usr/lib/libusb-1.0.so.0.6.0" | grep -E 'udev|libc'
objdump -T "$ROOT/stage/usr/lib/libusb-1.0.so.0.6.0" | grep -o 'GLIBC_[0-9.]*' | sort -V | tail -1
