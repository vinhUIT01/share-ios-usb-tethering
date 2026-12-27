# Share iPhone • Codex status

## Resume here

Muse merged #1–#7 into main at `2e33daf`. Read the new handoff at `de583c2`. The earlier [hardware checklist](appimage/TEST-REPORT.md#checklist-nghiệm-thu-trên-máy-thật) still applies.

8. **Headless authorization** on `codex/headless-auth` from `de583c2`. Reproduced the Debian failure on the previous AppImage with no pkexec. Non-root requests unconditionally launched pkexec. Keep dry-run and root direct. Look up pkexec and use terminal sudo only for CLI when pkexec is absent. Keep JSON on the pipes and the password on the terminal. A denied request must never retry elevation through another tool. Check simulated PATHs, a real tty prompt with a stub in screen, GUI guidance and the full verification gate.
   Local gate passed with 41 tests, including 8 new authorization tests. The CLI waits for the authenticated helper’s initial IDLE before sending Start. Cancelling the simulated sudo prompt delivered no commands. Verified CLI, screen under all three locales plus a sudo stub on /dev/tty, Xvfb GUI, 20 cycles with stable FD/thread counts and a bounded 50k log flood. Image 16,431,453 bytes, GLIBC max 2.35, local SHA256 `2ae8f22c77c221044420376ac80bbf50a68cbbbc636517a1f71d41adc1dfeaef`. No real password, polkit session or iPhone available. Next check both CI runs on #8.

9. **Release** after #8. Build and verify the tag before publishing the matching executable, SHA256 and notes. Verify both assets anonymously. Preserve Muse's merge authority.

## Historical build from #7

Use the [image and checksum ZIP](https://github.com/vinhUIT01/share-ios-usb-tethering/actions/runs/51015835979/artifacts/17529157747) from the [#7 pull request run](https://github.com/vinhUIT01/share-ios-usb-tethering/actions/runs/51015835979) at `f098158`. After extracting the ZIP, run `sha256sum -c Share-iPhone-x86_64.AppImage.sha256` and `chmod +x Share-iPhone-x86_64.AppImage`. This image is 16,431,361 bytes. Its SHA256 is `c2d882d143ce9b76918c60b4e5337e35a44cbb35676c58eff64c9228853ac1a6`. Other builds can have different digests. Always use the matching checksum.

Downloaded the Actions artifact and verified both the archive digest and the image checksum. Confirmed that all three Python sources match the checkout. Rechecked the static launchers, 41 extracted ELFs (GLIBC ceiling 2.35), host libudev, GNU screen bytes in all three locales, SIGTERM, and the full GUI dry run on a second system without /dev/fuse. The image extracted automatically, reached a simulated lease, displayed Vietnamese in Debug log, restarted, stopped and removed its temporary directories on close. CI also started the frontend with `--help` on Alpine and Debian bullseye. [Compatibility limits](appimage/ANYLINUX.md) still apply to actual USB use.

## Design and review order

1. **Plan and build checks.** Restore a documented bootstrap for the pinned backend, udev-enabled libusb, Python and AppImage tooling. Audit every extracted ELF against GLIBC 2.35, backend RUNPATH and host libudev. Keep the Python tree unstripped. Run the bundled Python and backend before packing and after extraction. Add a read-only Actions job if allowed.
2. **Terminal.** Trace bytes from child output through helper JSON, pipes and CLI to GNU screen. Compare raw bytes and the screen window under UTF-8, C and absent locales. Make UTF-8 explicit even with Python UTF-8 mode disabled. Offer an ASCII option for older terminals and document fresh sessions and reattachment.
3. **AnyLinux amendment.** Adopt sharun, static dash, uruntime and DwarFS. Keep the host loader for usbmuxd. See [measured compatibility limits](appimage/ANYLINUX.md).
4. **Lifecycle and networking.** Serialize cancellation, restart, EOF and shutdown. Join monitors and reap children before releasing the stage. Keep one helper across Kill. Test failed starts, stale leases, optional NM, occupied subnets and restoration. Remove the dormant authorized writer. Keep physical replug guidance after three seconds. Keep mode 3 in the root helper, usbmuxd -f -v without privilege drop, dynamic resolved sysfs detection, snapshot ownership, systemd/udev restore, DHCP-only root dnsmasq, custom chain jumps, both uplinks and forwarding/Tailscale snapshots. Extract one pattern at a time before pkexec and never copy from live FUSE.
5. **Window and debug log.** One compact connection view with four status values, a short next action, uplink and Tailscale options, Start/Restart/Kill. Separate debug view with read-only fixed-width text, autoscroll, Copy Log and a 2,000-line bound. Surface both child streams and filter libusb debug. Verify actual state transitions, keyboard use and cleanup under Xvfb. Update README, measured test report and hardware checklist.
6. **Additional lifecycle verification.** Exercise the real staged Python and backend with no inherited loader or AppImage variables and a different working directory. Prove Ctrl+C during staging cannot start an elevated helper afterwards, explicitly test the three-second replug prompt, and handle disappearing devices and malformed sysfs paths.
7. **Host restore.** Snapshot service and socket activation independently. Stop the socket before touching its pathname, and start it before the service during restoration. Query NetworkManager device state before writing the temporary unmanaged configuration. Preserve pre-existing unmanaged devices and exercise rollback with an absent socket, failed socket stop and failed NAT setup.

## Toolkit decision

Use the existing Python/Tk runtime with a fresh Linux-style ttk layout, system named fonts, native window decoration and keyboard navigation. Drop clam. Keep the CLI independent of GUI initialization. The original Tk was built without Xft. Xvfb showed escaped Vietnamese. We replaced its Tk library and matching scripts with the Ubuntu 22.04 Xft build and included its dependency libraries. DwarFS still keeps the image smaller than the previous build. It uses X11 or XWayland, so a Wayland-only session without XWayland needs the CLI. This is a Linux-style UI, not native Wayland support.

GTK4/libadwaita would give GNOME styling and native Wayland/X11 but adds PyGObject, introspection data, schemas and GTK/Adwaita libraries. Depending on host versions weakens portability. Qt 6 also offers both display backends but needs a binding, Qt libraries, platform and theme plugins. Both increase bundle size and require auditing extra libraries on the 2.35 floor. Neither benefits the headless path.

## Gate for each chunk

Run ruff, strict mypy, Bandit (no medium/high), ShellCheck warning, all unit tests, foreground CLI without DISPLAY, real GNU screen byte checks, Xvfb Start → DHCP → Restart → Kill → close, EOF, 20 cycles measuring RSS/FD/threads and a 50k log flood. Record extracted self-check, GLIBC maximum, size and SHA256. Dry runs simulate network and phone. Real polkit, mode switching, charging and Trust, DHCP timing, NAT and Tailscale, replug, sustained traffic and host restoration require an iPhone and a dedicated host.


## Local verification ledger

1. Build and design • `appimage/verify.sh` passed including all 13 tests, GUI, CLI, screen, static checks and extracted self-check. Cycles 5 → 20 combined client/helper RSS 54,956 → 54,992 KiB, FD 10 → 10, threads 3 → 3. Image 17,263,096 bytes, SHA256 `f190be20daf9c0cca74bacabcf965430a13bd4cc79cc5db260d1a0375eee0735`, 15 ELF files, GLIBC 2.34. Built with local Ubuntu 22.04 sysroot. No USB bus available. A C-locale screen without -U corrupted a UTF-8 probe on reattachment despite an intact raw log. With -U the real dry-run CLI passed both raw-log and attached PTY assertions for all three locales.

2. CLI • updated encoding, ASCII output and invocation notes. All 16 tests and full local gate passed. Cycle RSS 55,004 → 55,052 KiB, FD 10 → 10, threads 3 → 3. All three UTF-8 screen cases matched the raw bytes and displayed text. Foreground ASCII and UTF-8 SIGTERM checks passed. Image 17,263,096 bytes, GLIBC 2.34, SHA256 `1782b83228e305d726c760896cceb9515dc753048397eb3eef455acca6a29e0e`.

3. AnyLinux • full local gate passed, 16 tests, cycles 57,840 → 57,892 KiB, FD 10 → 10, threads 3 → 3. Actual AppImage auto-extracted with no /dev/fuse and unavailable user namespace mapping. Three real screen sessions passed including Ctrl+C cleanup. Forced extraction with SIGTERM also passed. 16,282,886 bytes, 26 ELF files, GLIBC max 2.35, SHA256 `bcf7f5c3d1a37417a483c822dd67addf5f0ede667ddc8fcd7d7ce0cf677febcc`. Host libudev requires GLIBC 2.38 here so the USB process must retain the host loader. CI includes Alpine and Debian bullseye frontend starts. No claim of end-to-end musl tethering or verified namespace mounting.

4. Stability • 25 tests and complete local gate passed, including real SIGKILL of Xvfb GUI and both pipes closed. The helper exited with status 0, the stage disappeared, and the supervisor reaped the helper. Single session worker owns setup, monitoring and cleanup. Added host session lock, scoped stale-child recovery, child log streaming, firewall error rollback, lease filtering and subnet overlap checks. Cycles 57,492 → 57,504 KiB, FD 10 → 10, threads 3 → 3. Image 16,353,630 bytes, GLIBC 2.35, SHA256 `7ff698f79cbcab9bd5eb68e0b40a8a69cbb4219598d9b2c012875bac14f02aab`.

5. Window • separate debug view, Xft, keyboard and clipboard checks. Local verification passed. 25 tests plus GUI, crash and screen demos, 12 Python files under strict mypy. GUI 20 cycles with RSS +8 KiB, 10 FD and 3 threads, 50k lines with no RSS growth from 10k to 50k. Image 16,416,333 bytes, 41 ELF files, GLIBC 2.35, SHA256 `0b2b1a4cfcf944ee20be62284b7fd234f23e898fb18ae6391394da448feacd18`. Use the matched checksum from each Actions artifact for that build.

6. Session checks • all 30 tests and the full local gate passed. Includes SIGINT during staging, a minimal PATH and LANG=C from /, cancellation while waiting, late replug prompts, multiple USB devices, and sustained unplug detection. tmux 3.5a also showed the correct UTF-8 dry-run lease and cleaned up on Ctrl+C. Final client and helper RSS was 59,188 → 59,196 KiB. GUI 38,384 → 38,388 KiB, FD 10 → 10, threads 3 → 3, 50k log flood flat after 10k. 16,418,445 bytes, 41 ELF files, GLIBC 2.35, local SHA256 `a68af77df2a93be2af0ef930fe89b13a2177a901ca2a24e52f5553dc6fa25af5`. The CI build has its own checksum.

**ELF verification follow-up in #6** — Jammy readelf 2.38 misinterprets the three sectionless sharun copies and exits zero with diagnostics. Reproduced locally. The audit now checks their load segments plus dash and uruntime with objdump, rejecting any interpreter or dynamic section. All other ELFs go through readelf with stderr checked. Verified on both Jammy and Debian binutils. Also ran the complete image under Xvfb without FUSE, opening Debug log during simulated sharing, restarting, stopping and closing.

7. Host restore • 33 tests passed. Distinguish the active service from the optional socket and restore only the device management overrides we made. Tested partial start failure, mixed NM states, and full packaged GUI without FUSE. Combined client/helper RSS 58,920 → 58,944 KiB. GUI RSS 39,444 → 39,448 KiB, FD 10 → 10, threads 3 → 3. The last 40k of 50k log entries added 0 KiB RSS. 16,417,305 bytes, 41 ELF files, GLIBC max 2.35, local SHA256 `3e9ae4d5a3e5676df3990e30c3f576e91779f92b8f910380d4014b9c0cd0e813`.

## Reproduce

From a clean checkout follow the README build section. In the original Cloud checkout with the existing build tools, run `cd appimage && . buildtools/env && ./package.sh && ./verify.sh`. Local artifacts and logs are ignored by Git. No real iPhone, FUSE namespace mount, external SSH host, polkit agent or live firewall changes were available for testing.
