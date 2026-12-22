# Share iPhone — USB Reverse Tethering (Linux → iPhone)

Share a Linux machine's internet connection to an iPhone over USB using
Apple CDC-NCM mode 3 (`USBMUXD_DEFAULT_DEVICE_MODE=3`), packaged as a
single AppImage with GUI and headless CLI. Useful when the iPhone's
Wi-Fi is faulty and mobile data should not be consumed.

Bundled, isolated from system drivers: usbmuxd, libimobiledevice stack,
libusb (udev), dnsmasq, Python/Tkinter. The system usbmuxd is
runtime-masked during a session and restored on stop; NetworkManager is
optional (headless Debian without NM works).

## Usage

```bash
chmod +x Share-iPhone-x86_64.AppImage
./Share-iPhone-x86_64.AppImage            # GUI: Start / Restart / Kill
./Share-iPhone-x86_64.AppImage --cli      # headless terminal, Ctrl+C stops
./Share-iPhone-x86_64.AppImage --cli --uplink wlp0s20f3 --no-tailscale
sudo ./Share-iPhone-x86_64.AppImage --cli # pure terminal, no polkit popup
```

Plug in the unlocked iPhone; if it was plugged in before Start and the
log asks, unplug/replug once while waiting (mode switch needs a fresh
enumeration). The subnet auto-rotates within 10.42–10.49.0.0/24 if taken.

## Layout

- `appimage/app/app.py` — Tkinter GUI + `--cli` headless mode
- `appimage/app/helper.py` — root helper (pkexec, JSON-lines protocol)
- `appimage/build-*.sh`, `appimage/package.sh` — build stack + AppImage
- `appimage/tests/` — unit / dry-run / GUI Xvfb tests
- `share-iphone.sh`, `GUIDE-FINAL.md` — proven manual baseline

## Secrets

No API keys or passwords are needed. Local overrides go in `.env`
(gitignored, see `.env.example`); CI secrets belong in GitHub Secrets.

## Build and verify

Use a clean x86-64 Ubuntu 22.04 checkout with Python 3.12, GCC/G++ and
the tools in the Actions workflow. Run as a regular user.

```bash
./appimage/bootstrap.sh
./appimage/verify.sh
cd appimage && sha256sum -c Share-iPhone-x86_64.AppImage.sha256
```

Bootstrap checks the downloaded source and tool archives against
`appimage/sources.sha256`. If a continuous AppImage tool changes, review
the upstream release before updating its checksum. The scripts never
install drivers. For Python-only edits rerun `./appimage/package.sh`
then `./appimage/verify.sh`. Tests use a private screen socket directory,
Xvfb, the extracted Python and simulated networking.
