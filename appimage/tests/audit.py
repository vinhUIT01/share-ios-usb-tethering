"""Check the extracted image, including Python extensions and backend libraries."""
import os
import re
import subprocess
from pathlib import Path

root = Path(os.environ["APPDIR"])
backend = root / "usr/backend"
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
    info = subprocess.check_output(["readelf", "-WdV", path])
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
