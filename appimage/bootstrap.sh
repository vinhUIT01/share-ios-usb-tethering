#!/bin/bash
# Run on Ubuntu 22.04 or with an equivalent glibc 2.35 toolchain.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p buildtools/downloads logs src
root=$PWD
fetch() {
  if [[ ! -f $1 ]]; then
    echo "Fetching $1"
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
uruntime=https://github.com/VHSgunzo/uruntime/releases/download/v0.8.5
fetch uruntime-appimage-dwarfs-x86_64 "$uruntime/uruntime-appimage-dwarfs-x86_64"
fetch uruntime-lite "$uruntime/uruntime-appimage-dwarfs-lite-x86_64"
fetch helper.tar 'https://github.com/pkgforge-dev/Anylinux-sharun/releases/download/3.12.1/sharun%2Bhelper-libs-x86_64.tar'
fetch Anylinux-sharun-LICENSE https://raw.githubusercontent.com/pkgforge-dev/Anylinux-sharun/3.12.1/LICENSE
fetch uruntime-LICENSE https://raw.githubusercontent.com/VHSgunzo/uruntime/v0.8.5/LICENSE
fetch libc6_2.35-0ubuntu3.20_amd64.deb https://archive.ubuntu.com/ubuntu/pool/main/g/glibc/libc6_2.35-0ubuntu3.20_amd64.deb
mkdir -p xft
while read -r path hash; do
  fetch "xft/${path##*/}" "https://archive.ubuntu.com/ubuntu/$path"
  echo "$hash  xft/${path##*/}" | sha256sum -c -
done < "$root/xft-packages.txt"
sha256sum -c "$root/sources.sha256"
for name in libplist libimobiledevice-glue libusbmuxd libtatsu libimobiledevice usbmuxd libusb dnsmasq-2.91; do
  dir="$root/src/$name"
  mkdir -p "$dir"
  tar --strip-components=1 -xzf "$name.tar.gz" -C "$dir"
done
chmod +x uruntime-appimage-dwarfs-x86_64
cd "$root"
./build-libusb.sh
./build-stack.sh
./build-dnsmasq.sh
./package.sh
