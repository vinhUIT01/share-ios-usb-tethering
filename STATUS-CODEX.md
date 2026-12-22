# Share iPhone • Codex status

## Resume here

Base `698712a` (v3.6). Read the handoff, README, test report, Neon decisions and manual baseline. Reviewed the code. PR #1 carries the plan, build and Actions workflow. Chunk 2 on `codex/cli-utf8` verified locally, ready for stacked PR against `codex/plan-build`. Resume on `codex/stability` from `codex/cli-utf8`. Start with the concurrent cleanup and broken-pipe paths in helper.py. Muse reviews and merges each PR in stack order after checks pass. No signing, credentials or hardware required for dry-run tests.

## Design and review order

1. **Plan and build checks.** Restore a documented bootstrap for the pinned backend, udev-enabled libusb, Python and AppImage tooling. Audit every extracted ELF against GLIBC 2.35, backend RUNPATH and host libudev. Keep the Python tree unstripped. Run the bundled Python and backend before packing and after extraction. Add a read-only Actions job if allowed.
2. **Terminal.** Trace bytes from child output through helper JSON, pipes and CLI to GNU screen. Compare raw bytes and the screen window under UTF-8, C and absent locales. Make UTF-8 explicit even with Python UTF-8 mode disabled. Offer an ASCII option for older terminals and document fresh sessions and reattachment.
3. **Lifecycle and networking.** Serialize cancellation, restart, EOF and shutdown. Join monitors and reap children before releasing the stage. Keep one helper across Kill. Test failed starts, stale leases, optional NM, occupied subnets and restoration. Remove the dormant authorized writer. Keep physical replug guidance after three seconds. Keep mode 3 in the root helper, usbmuxd -f -v without privilege drop, dynamic resolved sysfs detection, snapshot ownership, systemd/udev restore, DHCP-only root dnsmasq, custom chain jumps, both uplinks and forwarding/Tailscale snapshots. Extract one pattern at a time before pkexec and never copy from live FUSE.
4. **Window and debug log.** One compact connection view with four status values, a short next action, uplink and Tailscale options, Start/Restart/Kill. Separate debug view with read-only fixed-width text, autoscroll, Copy Log and a 2,000-line bound. Surface both child streams and filter libusb debug. Verify actual state transitions, keyboard use and cleanup under Xvfb. Update README, measured test report and hardware checklist.

## Toolkit decision

Use the existing Python/Tk runtime with a fresh Linux-style ttk layout, system named fonts, native window decoration and keyboard navigation. Drop clam. Keep the CLI independent of GUI initialization. Tk adds no toolkit payload to the existing ~17 MB image and no new ELF dependencies. It uses X11 or XWayland, so a Wayland-only session without XWayland needs the CLI. This is a Linux-style UI, not native Wayland support.

GTK4/libadwaita would give GNOME styling and native Wayland/X11 but adds PyGObject, introspection data, schemas and GTK/Adwaita libraries. Depending on host versions weakens portability. Qt 6 also offers both display backends but needs a binding, Qt libraries, platform and theme plugins. Both increase bundle size and require auditing extra libraries on the 2.35 floor. Neither benefits the headless path.

## Gate for each chunk

Run ruff, strict mypy, Bandit (no medium/high), ShellCheck warning, all unit tests, foreground CLI without DISPLAY, real GNU screen byte checks, Xvfb Start → DHCP → Restart → Kill → close, EOF, 20 cycles measuring RSS/FD/threads and a 50k log flood. Record extracted self-check, GLIBC maximum, size and SHA256. Dry runs simulate network and phone. Real polkit, mode switching, charging and Trust, DHCP timing, NAT and Tailscale, replug, sustained traffic and host restoration require an iPhone and a dedicated host.


## Local verification ledger

1. Build and design • `appimage/verify.sh` passed including all 13 tests, GUI, CLI, screen, static checks and extracted self-check. Cycles 5 → 20 combined client/helper RSS 54,956 → 54,992 KiB, FD 10 → 10, threads 3 → 3. Image 17,263,096 bytes, SHA256 `f190be20daf9c0cca74bacabcf965430a13bd4cc79cc5db260d1a0375eee0735`, 15 ELF files, GLIBC 2.34. Built with local Ubuntu 22.04 sysroot. No USB bus available. A C-locale screen without -U corrupted a UTF-8 probe on reattachment despite an intact raw log. With -U the real dry-run CLI passed both raw-log and attached PTY assertions for all three locales.

2. CLI • updated encoding, ASCII output and invocation notes. All 16 tests and full local gate passed. Cycle RSS 55,004 → 55,052 KiB, FD 10 → 10, threads 3 → 3. All three UTF-8 screen cases matched the raw bytes and displayed text. Foreground ASCII and UTF-8 SIGTERM checks passed. Image 17,263,096 bytes, GLIBC 2.34, SHA256 `1782b83228e305d726c760896cceb9515dc753048397eb3eef455acca6a29e0e`.
