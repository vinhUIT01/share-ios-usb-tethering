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
