# HANDOFF — Share iOS USB Tethering (Codex phase, 2026-12-22)

You are GPT in Codex cloud. Muse is project secretary: Muse reviews/merges
your PRs, demo-tests builds, watches limits, and reports to Morton (owner,
final approver). Work in this repo only: `vinhUIT01/share-ios-usb-tethering`.
The GitHub connector in GPT is already connected — use it as-is, do not
reconnect or widen access. Secrets only in gitignored `.env` / GitHub
Actions secrets; `.env.example` placeholders only; never commit keystores,
tokens, personal info, machine names, tailnet IPs. If a signing/test key is
ever needed, Morton authorized the current test key via Actions secrets —
but this AppImage normally needs no signing at all; do not invent one.

## What this project is

Linux → iPhone USB reverse tethering (Apple CDC-NCM mode 3,
`USBMUXD_DEFAULT_DEVICE_MODE=3`) packaged as one AppImage: Tkinter GUI
(Start/Restart/Kill) + headless `--cli`, bundled usbmuxd/libimobiledevice
stack/libusb(udev)/dnsmasq/Python via RUNPATH, root helper via pkexec
staged out of the FUSE mount, EOF watchdog cleanup. Current release v3.6
works on real hardware (IdeaPad GUI + Debian 12 headless CLI). Read
`README.md`, `appimage/TEST-REPORT.md`, `appimage/NEON-DECISIONS.md`,
`GUIDE-FINAL.md` before planning.

## Morton's requirements for this phase

1. **UI rewrite, simple and clean, native Linux look.** Replace the dated
   Tkinter/clam look with a clean modern native-Linux interface (evaluate
   GTK4/libadwaita vs Qt vs improved Tk within AppImage constraints;
   justify the choice in the plan — bundle size, Wayland/X11, headless
   fallback, glibc floor 2.35). One compact window: status badges
   (Service / iPhone USB / Client IP / Uplink+Tailscale), uplink picker,
   Tailscale toggle, Start/Restart/Kill. No clutter.
2. **Debug log in its own section** (separate tab/panel/dialog, not mixed
   into the main view): monospace, autoscroll, copy-log, ring-buffer cap
   (2,000 lines) preserved, `[usbmuxd]`/`[dnsmasq]` child logs included,
   libusb debug spam filtered.
3. **Fix Vietnamese font/garbage characters in `--cli` under GNU screen**
   on a headless server. Observed: mojibake (`�`, broken diacritics) in
   screen sessions despite UTF-8 stdout reconfigure. Diagnose properly:
   locale (`LANG`/`LC_ALL` unset or C), screen encoding (`screen -U`,
   `defutf8`), `TERM`, Python stdout encoding, helper JSON-lines encoding,
   child-process output decoding. Fix in code where possible (force UTF-8
   end-to-end, ASCII-safe fallback/`--ascii` or `NO_COLOR`-style option if
   needed), document the correct screen invocation in README. Verify with
   a real `screen` session in your environment: capture output bytes and
   assert Vietnamese text round-trips; also test `LANG=C` and no-locale.
4. **Stability pass on current features** (see invariants; hunt races,
   leaks, orphan children, stale state, error paths).

## Invariants — do not regress (all proven on real hardware)

- Bundled usbmuxd runs **as root, no `-U`**, `-f -v`, mode 3 env set inside
  the helper after pkexec; never `-u/-z/--systemd` (SIGUSR1 trap on
  re-enumeration). libusb built **with udev**; never bundle `libudev.so.1`
  (host library, AppImage excludelist). GLIBC symbols ≤ 2.35.
- System usbmuxd runtime-masked + stopped during session, unmasked and
  restarted on cleanup; udev trigger for Apple vendor on restore.
  `/var/lib/lockdown` ownership restored to snapshot uid:gid (not
  hardcoded `usbmux`); stale `/run/usbmuxd` + `/run/usbmuxd.pid` removed.
- Staging: backend+Python extracted from `$APPIMAGE` via
  `--appimage-extract` (one pattern per call), never copied from the FUSE
  mount at Start time (Errno 103); eager staging at GUI open; stage dir
  0700, removed on shutdown; exec smoke checks before pkexec.
- Dynamic sysfs interface detection only (driver `cdc_ncm`, vendor `05ac`,
  config 5, interface `02` real / `04` aux), resolving symlinks before
  walking parents; never hardcode bus/port or interface name.
- iPhone plugged in before Start may sit in config 4 with a hung EP0
  (GET_MODE + lang ID timeout): physical replug while waiting is the fix;
  log must prompt for it after ~3 s in initial mode. **No** authorized
  toggle, **no** blind SET_MODE fallback (both reviewed NO-GO).
- NetworkManager optional: no `nmcli` (headless Debian) must not error.
  When present: runtime unmanaged conf + `managed no`, restored after.
- Subnet auto-rotate 10.42–10.49.0.0/24 by scanning `ip addr`/`ip route`;
  gateway/NAT/DHCP range/lease parsing follow the chosen subnet.
  dnsmasq: `--user=root --port=0 --bind-interfaces
  --listen-address=<gw> --except-interface=lo`, explicit client DNS
  1.1.1.1,8.8.8.8; child log tail surfaced to GUI/CLI on early exit.
- Custom iptables chains `IOS_TETHER_*`, head-inserted jumps, NAT + MSS
  clamp for uplink and `tailscale0`; `ip_forward` snapshot/restore (never
  hardcode 0); Tailscale exit-node LAN-access snapshot/restore.
- Helper: one long-lived root helper, password once, JSON-lines protocol,
  EOF watchdog full cleanup, idempotent startup cleanup, Kill = stop +
  restore (helper stays for next Start), window close = quit + cleanup.
- Never strip python-build-standalone binaries (corrupts them); packaging
  self-check must run bundled Python + backend before appimagetool.
- CLI: `--cli` foreground, no DISPLAY, Ctrl+C/SIGTERM cleanup, `--uplink`,
  `--no-tailscale`, `--help`; works under `screen`/`tmux`/ssh.

## Working loop (Morton's standing checks)

Loop **plan → design → execute → verify** per chunk. Planning at the
highest model/thinking available; execution thinking matched to the chunk.
Each chunk = one PR (stacked PRs OK), CI green before Muse merges.

Verify every chunk, no exceptions:
- Static: `ruff check`, `mypy --strict`, `bandit -r` (0 Medium/High),
  `shellcheck -S warning` on all shell scripts.
- Unit/integration: existing suite (13 tests) + new tests for your changes;
  dry-run Start→RUNNING→Restart→Kill; GUI test under Xvfb (or headless
  equivalent for the new UI toolkit); CLI dry-run without DISPLAY.
- Leak checks: 20 Start/Restart/Kill cycles, RSS/FD/thread counts return
  to baseline; 50k log lines do not grow RSS linearly.
- Encoding: screen-session byte-level Vietnamese round-trip (req. 3).
- Build: AppImage builds in your environment or GitHub Actions; extracted
  AppImage self-check passes; report size + sha256 + GLIBC max.
- Demo: run the real flow end-to-end in your environment (dry-run mode is
  acceptable where hardware is absent — say plainly what could not be
  demoed: real iPhone mode switch, DHCP, NAT need Morton's hardware).

GitHub Actions: add CI workflow (static + unit + CLI dry-run + AppImage
build artifact) if the connector permits workflow writes; if blocked,
say so in STATUS and keep the workflow file ready in the PR description.

## Limits, status, resume

Work until the current usage limit is exhausted. Keep a `STATUS-CODEX.md`
in the repo updated per chunk: done / in-flight PR / next step / exact
resume point. If you hit the limit mid-chunk, leave STATUS accurate;
Muse watches for limit renewal and will tell you to resume from STATUS.
Do not ask Morton questions; escalate only critical/blocking via Muse in
the PR/STATUS. Final deliverable: merged main, green CI, AppImage
artifact + sha256, updated README/TEST-REPORT, hardware test checklist
for Morton.

## Amendment 2026-12-22 (Morton): AnyLinux AppImage standard

Reference the AnyLinux AppImages standard for packaging: sharun +
uruntime + DwarFS. Goals: bundle all dependencies, no host libc
dependence, runs on very old and musl distros, FUSE if available else
namespace fallback else extract-and-run with cleanup (0 requirements
beyond writable TMPDIR), no FHS dependence, smaller size. Evaluate
migrating this AppImage to sharun/uruntime in the plan/design chunk,
explicitly checking interactions with our invariants: pkexec root helper
staging out of the mount (root cannot read FUSE without allow_root),
`--appimage-extract` staging path, bundled libusb+udev with host
libudev, GUI toolkit libs, CLI under screen/ssh. Adopt it if it does not
regress those; if a part cannot migrate, document why with evidence and
adopt the rest (e.g. uruntime fallback) — do not silently keep the
traditional linuxdeploy-style assumptions. Verify the built artifact
runs with FUSE unavailable (extract/namespace path) in CI/demo.
## Amendment 2026-12-27 (Morton, real-hardware bug): pkexec missing + GitHub Release

On headless Debian (no polkit), `./Share-iPhone-x86_64.AppImage --cli`
dies with `Lỗi: [Errno 2] No such file or directory: 'pkexec'`. Fix now:
privilege escalation must self-heal — if already root run helper
directly; else prefer pkexec when present, fall back to `sudo` (terminal
password prompt, works in screen/ssh), else print a clear Vietnamese
error telling the user to rerun with sudo. Never crash with raw Errno.
Apply to GUI path too where sensible (GUI without pkexec should explain,
not traceback). Add tests simulating missing pkexec (PATH without it,
sudo present/absent, already-root) and verify CLI dry-run in each case.

Also: GitHub Releases page is empty — the AppImage only exists as an
Actions artifact. Publish a proper GitHub Release (tag, e.g. v3.7 or
next version) with the AppImage + .sha256 attached, release notes
summarising changes and hardware checklist. Wire CI so tagged builds
create/update the release automatically if connector/workflow
permissions allow; if workflow writes are blocked, state it in STATUS
and Muse will create the release. Verify the release page shows the
assets downloadable without Actions access.
