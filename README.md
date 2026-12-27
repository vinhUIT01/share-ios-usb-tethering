# Share iPhone — USB Reverse Tethering (Linux → iPhone)

Share a Linux machine's internet connection to an iPhone over USB using
Apple CDC-NCM mode 3 (`USBMUXD_DEFAULT_DEVICE_MODE=3`), packaged as a
single AppImage with GUI and headless CLI. Useful when the iPhone's
Wi-Fi is faulty and mobile data should not be consumed.

Bundled, isolated from system drivers: usbmuxd, libimobiledevice stack,
libusb (udev), dnsmasq, Python/Tkinter. The system usbmuxd is
runtime-masked during a session and restored on stop; NetworkManager is
optional (headless Debian without NM works).

## Download

Get `Share-iPhone-x86_64.AppImage` and its matching `.sha256` from
[GitHub Releases](https://github.com/vinhUIT01/share-ios-usb-tethering/releases/latest).
Place both in the same directory and run
`sha256sum -c Share-iPhone-x86_64.AppImage.sha256` before launching.

## Usage

```bash
chmod +x Share-iPhone-x86_64.AppImage
./Share-iPhone-x86_64.AppImage            # GUI: Start / Restart / Kill
./Share-iPhone-x86_64.AppImage --cli      # headless terminal, Ctrl+C stops
./Share-iPhone-x86_64.AppImage --cli --uplink wlp0s20f3 --no-tailscale
sudo ./Share-iPhone-x86_64.AppImage --cli # explicitly start as root
```

Plug in the unlocked iPhone; if it was plugged in before Start and the
log asks, unplug/replug once while waiting (mode switch needs a fresh
enumeration). The subnet auto-rotates within 10.42–10.49.0.0/24 if taken.

## Privileges on headless Linux

Start the CLI from a terminal. As root it runs the staged helper directly.
Otherwise it looks for `pkexec` first. If `pkexec` is missing, the CLI
uses `sudo` in the foreground terminal. Answer the password prompt there.
The application never reads a password on its helper control pipe.
Cancelling an authorization request ends that attempt.

When connecting over SSH, use `ssh -t` to allocate a terminal. Inside GNU
screen, start the command while attached so you can respond to the prompt.
If both tools are missing, have an administrator install and configure
sudo, then run `sudo ./Share-iPhone-x86_64.AppImage --cli`. For the desktop
install pkexec and a polkit authentication agent, or use the terminal CLI.
The demo with `IOS_TETHER_DRY_RUN=1` always runs without requesting privileges.

## Desktop

Choose **Auto** for the default route or pick an uplink. Set Tailscale
LAN access before Start. Restart applies any changes. Kill restores
the network and leaves the helper available for the next Start. Closing
the window exits the helper. Only the helper requests elevation.

**Debug log** opens a separate view. Ctrl+L switches views and Escape
returns to the connection. Turn off Autoscroll to inspect earlier
lines. Copy Log copies the most recent 2,000 lines including usbmuxd
and dnsmasq diagnostics. Review device IDs and addresses before sharing.
The main view keeps the physical replug prompt visible.

For a demo without touching the host network, set
`IOS_TETHER_DRY_RUN=1` before the executable. The simulated lease
is 10.42.0.26. The GUI and CLI still exercise extraction, startup,
the helper protocol and shutdown.

## Vietnamese over SSH and GNU screen

Use a UTF-8 terminal with Vietnamese glyphs (for example DejaVu Sans Mono).
On the server, start a **new** screen session. The C.UTF-8 locale is
available on Debian 12 and Ubuntu 22.04. Check with `locale charmap`.

```bash
export LANG=C.UTF-8 LC_ALL=C.UTF-8
screen -U -S iphone
# Inside screen, run the foreground CLI
./Share-iPhone-x86_64.AppImage --cli
```

Detach with Ctrl+A then D. Reattach from a UTF-8 terminal with
`LC_ALL=C.UTF-8 screen -U -r iphone`. Stop sharing with Ctrl+C inside
the session. For new windows you can set `defutf8 on` in `~/.screenrc`.
If a configuration explicitly disables UTF-8, use
`screen -c /dev/null -U -S iphone` for a clean session. Reattaching
cannot recover text already decoded incorrectly in an old window.

The CLI prints UTF-8 even in the C locale. The helper uses UTF-8 pipes
and JSON escapes, and command output is decoded as UTF-8. GNU screen
also needs UTF-8 at both the window and display ends. A raw screen log
can be intact while the attached display shows mojibake. Changing
`TERM` alone only describes terminal capabilities. If accents are
missing despite correct bytes, check the font on the SSH client.
For a legacy terminal, run
`./Share-iPhone-x86_64.AppImage --cli --ascii` for unaccented logs.

## Layout

- `appimage/app/window.py` — desktop connection and debug views
- `appimage/app/app.py` — foreground CLI and helper client
- `appimage/app/helper.py` — root helper (pkexec, terminal sudo or direct, JSON-lines protocol)
- `appimage/build-*.sh`, `appimage/package.sh` — build stack + AppImage
- `appimage/tests/` — unit / dry-run / GUI Xvfb tests
- `share-iphone.sh`, `GUIDE-FINAL.md` — proven manual baseline

## Secrets

No API keys or passwords are needed. Local overrides go in `.env`
(gitignored, see `.env.example`); CI secrets belong in GitHub Secrets.

## AnyLinux packaging and compatibility

The static uruntime launcher tries FUSE, can retry a mount in a user
namespace when possible, and extracts automatically when mounting fails.
Use an executable, writable `TMPDIR`. To force extraction (also useful
if a user namespace interferes with polkit), run
`./Share-iPhone-x86_64.AppImage --appimage-extract-and-run --cli`.
The runtime removes the payload after exit and may retain an empty
coordination lock file.

DwarFS contains sharun, static dash, a private glibc 2.35 loader for
Python, Tk and dnsmasq, and the USB backend. Starting the frontend and
reading `--help` do not require a host Python, glibc or /bin/sh.
The desktop needs an X11 display or XWayland and installed fonts. Use `--cli` over SSH.

**Actual tethering still needs a compatible host.** On the USB side we
use the system loader, libudev, OpenSSL 3 and their dependencies. Use a
glibc Linux host such as Ubuntu 22.04 or Debian 12 with cdc_ncm, systemd,
udev, iproute2, iptables, sysctl and pkexec (or sudo for the CLI).
NetworkManager and Tailscale are optional. A musl or old-glibc launch
test only covers the frontend. See [packaging decisions](appimage/ANYLINUX.md).

## Build and verify

Use a clean x86-64 Ubuntu 22.04 checkout with Python 3.12, GCC/G++ and
the tools in the Actions workflow. Run as a regular user.

```bash
./appimage/bootstrap.sh
./appimage/verify.sh
cd appimage && sha256sum -c Share-iPhone-x86_64.AppImage.sha256
```

Bootstrap checks the downloaded source and tool archives against
`appimage/sources.sha256` and `appimage/xft-packages.txt`. Review upstream
releases before changing any checksum. The scripts never
install drivers. For Python-only edits rerun `./appimage/package.sh`
then `./appimage/verify.sh`. Tests use a private screen socket directory,
Xvfb, the extracted Python and simulated networking.

## Publishing

Update [RELEASE-NOTES.md](RELEASE-NOTES.md) for the new version. Push a
stable version tag such as `v3.7` or `v3.7.1` at the reviewed commit.
After verification, Actions downloads the build from that run, checks
its checksum and creates or updates the GitHub Release. Only the release
job on version tag pushes requests write access. A rerun replaces both
assets and refreshes the notes with the build's SHA256.
