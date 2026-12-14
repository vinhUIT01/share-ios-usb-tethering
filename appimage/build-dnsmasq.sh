#!/bin/bash
# Build minimal dnsmasq 2.91 with zig cc (glibc 2.35 floor) into stage/usr/bin
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"
cd src/dnsmasq-2.91
make clean >/dev/null 2>&1 || true
make -j"$(nproc)" CC="$ROOT/buildtools/bin/zcc" \
  COPTS="-DNO_TFTP -DNO_DHCP6 -DNO_SCRIPT -DNO_AUTH -DNO_IPSET -DNO_LOOP -DNO_DUMPFILE -DNO_INOTIFY" \
  >"$ROOT/logs/dnsmasq-make.log" 2>&1
mkdir -p "$ROOT/stage/usr/bin"
cp src/dnsmasq "$ROOT/stage/usr/bin/dnsmasq"
"$ROOT/stage/usr/bin/dnsmasq" --version | head -1
