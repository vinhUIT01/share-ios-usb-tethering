# Packaging assessment • 2026-12-22

Followed the [AnyLinux reference](https://github.com/pkgforge-dev/Anylinux-AppImages)
and tested the pinned [uruntime launch policies](https://github.com/VHSgunzo/uruntime/blob/v0.8.5/docs/CONFIGURATION.md)
and [sharun](https://github.com/pkgforge-dev/Anylinux-sharun/tree/3.12.1).

- Use uruntime 0.8.5 lite with DwarFS. Its embedded defaults try FUSE,
  can retry mounting using namespaces, then allow extraction for files up
  to 350 MiB. A namespace cannot manufacture a missing /dev/fuse. The
  build host lacked that device and denied UID mapping. Ordinary launch
  printed “Trying to extract and run...” and succeeded. Forced extraction
  is also tested. Namespace mounting and polkit still need a suitable host.
  Do not map a user to namespace root for sharing. The helper must change
  host networking. Use explicit extract-and-run if escalation fails.
- Run a static sharun AppRun and static dash. Use sharun again in the
  relocated Python tree for Python, Tk and dnsmasq. Only the Python
  directory contains the private glibc loader. No global LD_LIBRARY_PATH,
  no Python strip, no preload hooks. Verify the actual mapped paths and
  symbol versions. Scope of the old-glibc and Alpine CI checks is --help.
  sharun's compatibility tracer on very old kernels may set no_new_privs,
  which also precludes setuid pkexec.
- Keep host libudev for libusb. Forcing the bundled 2.35 loader onto
  usbmuxd on Debian 13 failed with missing GLIBC_2.36 and GLIBC_2.38
  required by host libudev.so.1, plus GLIBC_2.38 for libcrypto and libcap.
  With the host loader, usbmuxd --help passes and ldd resolves our own
  USB libraries through RUNPATH. Bundling libudev violates the hardware
  contract. Full tethering also depends on system networking services,
  sysfs, /run, pairing state and privileges. It cannot be FHS-independent
  or guaranteed on pure musl. The GLIBC ceiling applies to shipped ELFs.
- Eagerly stage from the image file, one --appimage-extract pattern per
  call. The old usr/python/* matched zero regular files in the DwarFS
  trial. usr/python/** extracted the complete tree including .bin and
  lib.path. Move all three trees together before smoke checks. Preserve
  the dnsmasq symlink into the private tree. Never read a live FUSE mount
  to recover from a failed extraction.
- A real terminal sends Ctrl+C to the foreground process group. During
  extraction that originally killed the supervisor with “Application
  supervisor exited without a status”. Give the foreground CLI its own
  terminal group and return control after shutdown. Test the actual image
  in screen, both raw log and attached PTY, and wait for the asynchronous
  cleanup. Check SIGTERM separately.
- Build comparison on the same toolchain, including the extra loader and
  licenses, was 17,263,096 bytes with conventional SquashFS and 16,282,886
  bytes with DwarFS. The verifier prints the exact size for each rebuild.
