"""Check the extracted image, including Python extensions and backend libraries."""
import os
import re
import subprocess
from pathlib import Path

root = Path(os.environ["APPDIR"])
backend = root / "usr/backend"


def inspect(tool: str, option: str, path: Path) -> bytes:
    result = subprocess.run([tool, option, path], capture_output=True, check=True,
                            env={**os.environ, "LC_ALL": "C"})
    # Binutils can report malformed ELF metadata and still return zero.
    assert not result.stderr, (path, result.stderr)
    return result.stdout


# Jammy's readelf 2.38 mistakes program headers for sections in sharun,
# which has no section table. Check the actual load requirements instead.
launchers = {root / name for name in (
    "AppRun", "dash", "usr/python/bin/python3", "usr/python/bin/dnsmasq",
)}
for launcher in [Path(os.environ["APPIMAGE"]), *launchers]:
    headers = inspect("objdump", "-p", launcher)
    assert re.search(rb"^\s*LOAD\s", headers, re.M), launcher
    assert not re.search(rb"^\s*(INTERP|DYNAMIC|NEEDED)\s", headers, re.M), launcher
print("Checked static launchers including uruntime, sharun and dash")

versions = set()
count = 0
for path in root.rglob("*"):
    assert not path.name.startswith("libudev.so"), path
    if path.is_symlink():
        assert path.exists(), path
        continue
    if not path.is_file():
        continue
    with path.open("rb") as f:
        if f.read(4) != b"\x7fELF":
            continue
    count += 1
    if path in launchers:
        continue
    info = inspect("readelf", "-WdV", path)
    for version in re.findall(rb"GLIBC_([0-9.]+)", info):
        number = tuple(map(int, version.split(b".")))
        assert number <= (2, 35), (path, number)
        versions.add(number)
    if backend in path.parents:
        expected = b"$ORIGIN" if path.parent.name == "lib" else b"$ORIGIN/../lib"
        assert b"RUNPATH" in info and b"[" + expected + b"]" in info, path
        if path.name.startswith("libusb-1.0"):
            assert b"libudev.so.1" in info
deps = subprocess.check_output(["ldd", backend / "bin/usbmuxd"], text=True)
assert "not found" not in deps and "libudev.so.1 => /" in deps, deps
for library in ("libusb-1.0", "libplist-", "libimobiledevice-", "libusbmuxd-"):
    assert any(str(backend) in line and library in line for line in deps.splitlines()), deps
print(f"{count} ELF files, GLIBC max {'.'.join(map(str, max(versions)))}, RUNPATH and udev OK")
# sharun must use the private loader even if the host happens to have Tk.
subprocess.run([root / "usr/python/bin/python3", "-c", """
from pathlib import Path
import sys
import tkinter
lib = Path(sys.prefix) / "lib"
maps = Path("/proc/self/maps").read_text()
for name in ["libc.so.6", "libtk8.6.so", "libtcl8.6.so", "ld-linux-x86-64.so.2"]:
    assert str(lib / name) in maps, name
print("Python, glibc and Tk loaded from image")
"""], check=True)
