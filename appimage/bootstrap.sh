#!/bin/bash
# Run on Ubuntu 22.04 or with an equivalent glibc 2.35 toolchain.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p buildtools/downloads logs src
root=$PWD
fetch() {
  if [[ ! -f $1 ]]; then
    curl --retry 3 -fsSL "$2" -o "$1.part"
    mv "$1.part" "$1"
  fi
}

cd buildtools/downloads
: > "$root/logs/versions.txt"
for pair in libplist:978fe42 libimobiledevice-glue:864943c libusbmuxd:9e277ff \
            libtatsu:5d31f58 libimobiledevice:0d84d1c usbmuxd:78a75a3 libusb:2958bdb; do
  name=${pair%:*}
  ref=${pair#*:}
  org=libimobiledevice
  if [[ "$name" == libusb ]]; then org=libusb; fi
  fetch "$name.tar.gz" "https://codeload.github.com/$org/$name/tar.gz/$ref"
  echo "$name $ref" >> "$root/logs/versions.txt"
done
fetch dnsmasq-2.91.tar.gz https://deb.debian.org/debian/pool/main/d/dnsmasq/dnsmasq_2.91.orig.tar.gz
fetch pbs-stripped.tar.gz 'https://github.com/astral-sh/python-build-standalone/releases/download/20251209/cpython-3.12.12%2B20251209-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz'
fetch appimagetool https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
fetch runtime https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64
sha256sum -c "$root/sources.sha256"
for name in libplist libimobiledevice-glue libusbmuxd libtatsu libimobiledevice usbmuxd libusb dnsmasq-2.91; do
  dir="$root/src/$name"
  mkdir -p "$dir"
  tar --strip-components=1 -xzf "$name.tar.gz" -C "$dir"
done
chmod +x appimagetool runtime
cd ..
downloads/appimagetool --appimage-extract >/dev/null
cd ..
./build-libusb.sh
./build-stack.sh
./build-dnsmasq.sh
./package.sh
