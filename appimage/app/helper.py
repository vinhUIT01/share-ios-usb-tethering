#!/usr/bin/env python3
"""Root helper for iOS USB reverse tethering (Share iPhone AppImage).

Runs as root, launched once by the desktop or CLI (directly, via pkexec or sudo).
Protocol: JSON lines on stdin (commands) and stdout (events).

Commands:  {"cmd": "start"|"restart"|"stop"|"status"|"quit",
            "uplink": "auto"|<iface>, "tailscale": true|false}
Events:    {"event": "log", "msg": str}
           {"event": "state", "state": IDLE|STARTING|RUNNING|STOPPING|ERROR,
            "iface": str|None, "aux": str|None, "client_ip": str|None,
            "uplink": str|None, "tailscale": bool}

EOF on stdin (GUI crashed / was killed) triggers full cleanup, per Neon.
All system state touched here is snapshotted and restored on cleanup.
"""
from __future__ import annotations

import argparse
import fcntl
import ipaddress
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

GW_IP = "10.42.0.1"
SUBNET = "10.42.0.0/24"
DHCP_RANGE = "10.42.0.10,10.42.0.254,255.255.255.0,1h"
DNS_SERVERS = "1.1.1.1,8.8.8.8"
CHAINS = ("IOS_TETHER_IN", "IOS_TETHER_FWD", "IOS_TETHER_NAT", "IOS_TETHER_MANGLE")
NM_CONF = Path("/run/NetworkManager/conf.d/99-ios-tether.conf")
USBMUXD_SOCKET = Path("/var/run/usbmuxd")
APPLE_VENDOR = "05ac"

Emit = Callable[[dict[str, Any]], None]


def stdout_emit(obj: dict[str, Any]) -> None:
    # The client may have closed both pipe ends. Dropping a diagnostic must
    # never interrupt host restoration or cause an exit-time flush error.
    try:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())


@dataclass
class Snapshot:
    ip_forward: str | None = None
    usbmuxd_was_active: bool = False
    socket_was_active: bool = False
    tailscale_allow_lan: bool | None = None
    lockdown_uid: int | None = None
    lockdown_gid: int | None = None
    taken: bool = False


@dataclass
class Runner:
    """Runs host commands. Dry-run records instead of executing (tests)."""

    dry_run: bool = False
    log: Callable[[str], None] = lambda msg: None
    recorded: list[list[str]] = field(default_factory=list)

    def run(
        self,
        argv: list[str],
        timeout: float = 15.0,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if self.dry_run:
            self.recorded.append(list(argv))
            if len(self.recorded) > 1000:
                del self.recorded[:500]
            return subprocess.CompletedProcess(argv, 0, stdout=self._fake_stdout(argv), stderr="")
        try:
            return subprocess.run(
                argv, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
                timeout=timeout, env=env, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.log(f"Lệnh lỗi {argv[0]}: {exc}")
            return subprocess.CompletedProcess(argv, 127, stdout="", stderr=str(exc))

    def _fake_stdout(self, argv: list[str]) -> str:
        joined = " ".join(argv)
        if "sysctl" in argv[0] and "ip_forward" in joined:
            return "0\n"
        if "is-active" in argv:
            return "active\n"
        if "GENERAL.STATE" in argv:
            return "30 (disconnected)\n"
        if "route" in argv:
            return "default via 192.168.1.1 dev wlp0s20f3 proto dhcp metric 600\n"
        if "tailscale" in argv[0] and "status" in argv:
            return "100.1.2.3 host user linux active; exit node\n"
        if "debug" in argv:
            return '{"ExitNodeAllowLANAccess": false}\n'
        if "addr" in argv and "show" in argv:
            return f"enxFAKE UP {GW_IP}/24\n"
        return ""

    def ok(self, argv: list[str], timeout: float = 15.0) -> bool:
        return self.run(argv, timeout=timeout).returncode == 0


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def find_iphone_ifaces(sysfs_net: Path = Path("/sys/class/net")) -> tuple[str | None, str | None]:
    """Return (real, aux) CDC-NCM interfaces of an Apple USB device.

    Dynamic sysfs detection (Neon): driver cdc_ncm, idVendor 05ac,
    bConfigurationValue 5, bInterfaceNumber 02 = real data, 04 = aux.
    Never hardcode bus/port (changes with the USB socket used).
    """
    devices: dict[Path, dict[str, str]] = {}
    try:
        entries = sorted(sysfs_net.iterdir())
    except OSError:
        return None, None
    for entry in entries:
        device = entry / "device"
        if not device.exists():
            continue
        driver_link = device / "driver"
        try:
            driver = Path(os.readlink(driver_link)).name if driver_link.is_symlink() else ""
        except OSError:
            driver = ""
        if driver != "cdc_ncm":
            continue
        iface_num = _read_text(device / "bInterfaceNumber")
        # idVendor / bConfigurationValue live on the parent USB device.
        vendor = ""
        config = ""
        try:
            resolved = device.resolve(strict=True)
        except (OSError, RuntimeError):
            continue  # Unplug between listing the link and resolving it.
        for parent in (resolved, resolved.parent, resolved.parent.parent):
            vendor = _read_text(parent / "idVendor")
            if vendor:
                config = _read_text(parent / "bConfigurationValue")
                break
        if vendor.lower() != APPLE_VENDOR:
            continue
        if config != "5":
            continue
        if iface_num in ("02", "04"):
            devices.setdefault(parent, {})[iface_num] = entry.name
    # Pair both functions on one physical device. An unrelated Apple device
    # must never become unmanaged because of directory iteration order.
    for pair in devices.values():
        if "02" in pair:
            return pair["02"], pair.get("04")
    return None, None


def parse_lease_ip(lease_text: str, base: int | None = None) -> str | None:
    """Return an unexpired dnsmasq lease in the selected DHCP pool."""
    for line in lease_text.splitlines():
        parts = line.split()
        if len(parts) < 3 or not parts[0].isdecimal():
            continue
        if parts[0] != "0" and int(parts[0]) <= time.time():
            continue
        match = re.fullmatch(r"10\.(4[2-9])\.0\.([1-9]\d{0,2})", parts[2])
        if match and (base is None or int(match[1]) == base) and 10 <= int(match[2]) <= 254:
            return parts[2]
    return None


def choose_subnet_base(addr_text: str, route_text: str) -> int:
    """Skip overlapping routes, including broader prefixes but not default."""
    networks = []
    for word in (addr_text + " " + route_text).split():
        if "." not in word:
            continue
        try:
            net = ipaddress.IPv4Network(word, strict=False)
        except ValueError:
            continue
        if net.prefixlen:
            networks.append(net)
    for base in range(42, 50):
        candidate = ipaddress.IPv4Network(f"10.{base}.0.0/24")
        if not any(candidate.overlaps(net) for net in networks):
            return base
    raise _StartAborted("Không còn subnet trống trong dải 10.42–10.49.0.0/24.")


def parse_default_uplink(route_text: str, exclude: set[str]) -> str | None:
    for line in route_text.splitlines():
        parts = line.split()
        if parts[:1] == ["default"] and "dev" in parts[:-1]:
            dev = parts[parts.index("dev") + 1]
            if dev not in exclude:
                return dev
    return None


class Helper:
    def __init__(
        self,
        backend_dir: Path,
        runtime_dir: Path,
        emit: Emit = stdout_emit,
        dry_run: bool = False,
    ) -> None:
        self.backend_dir = backend_dir
        self.runtime_dir = runtime_dir
        self._emit = emit
        self.dry_run = dry_run
        self.runner = Runner(dry_run=dry_run, log=self.log)
        self.state = "IDLE"
        self.iface: str | None = None
        self.aux: str | None = None
        self.client_ip: str | None = None
        self.uplink: str | None = None
        self.tailscale_on = False
        self.snapshot = Snapshot()
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._worker: threading.Thread | None = None
        self._readers: list[threading.Thread] = []
        self._usbmuxd: subprocess.Popen[bytes] | None = None
        self._dnsmasq: subprocess.Popen[bytes] | None = None
        self._changed_tailscale = False
        self._masked_usbmuxd = False
        self._usbmuxd_started = False
        self._gateway_added = False
        self._nm_conf_written = False
        self._nm_changed: list[str] = []
        self._chains_created = False
        self._subnet_base = 42

    @property
    def gw_ip(self) -> str:
        return f"10.{self._subnet_base}.0.1"

    @property
    def subnet(self) -> str:
        return f"10.{self._subnet_base}.0.0/24"

    # -- events ---------------------------------------------------------
    def emit(self, obj: dict[str, Any]) -> None:
        with self._lock:
            self._emit(obj)

    def log(self, msg: str) -> None:
        self.emit({"event": "log", "msg": msg})

    def set_state(self, state: str) -> None:
        self.state = state
        self._report_state()

    def _report_state(self) -> None:
        self.emit(
            {
                "event": "state",
                "state": self.state,
                "iface": self.iface,
                "aux": self.aux,
                "client_ip": self.client_ip,
                "uplink": self.uplink,
                "tailscale": self.tailscale_on,
            }
        )

    # -- command dispatch ------------------------------------------------
    def handle(self, cmd: dict[str, Any]) -> bool:
        """Handle one command. Return False when the helper should exit."""
        name = str(cmd.get("cmd", ""))
        if name == "status":
            self._report_state()
            return True
        if name not in ("start", "restart", "stop", "quit"):
            self.log(f"Lệnh không rõ: {name!r}")
            return True

        # One worker owns startup, monitoring AND its finally cleanup. Never
        # clear its cancellation flag or reuse the snapshot before it exits.
        if self._worker is not None:
            self._cancel.set()
            self._worker.join()
            self._worker = None
        if name in ("stop", "quit"):
            self.set_state("IDLE")
            return name == "stop"

        self._cancel.clear()
        self._worker = threading.Thread(
            target=self._run_session,
            args=(str(cmd.get("uplink") or "auto"), bool(cmd.get("tailscale", True))),
        )
        self._worker.start()
        return True

    def _pause(self, seconds: float) -> None:
        if self._cancel.wait(seconds):
            raise _StartAborted("Đã hủy phiên chia sẻ.")

    def _run_session(self, uplink: str, tailscale: bool) -> None:
        self.set_state("STARTING")
        try:
            # A second GUI/CLI must not clear the first one's host rules.
            lock = None if self.dry_run else Path("/run/ios-tether.lock").open("a")
            with lock if lock else nullcontext():
                if lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError as exc:
                        raise _StartAborted("Một phiên chia sẻ khác đang chạy.") from exc
                self.take_snapshot()
                try:
                    self._pause(0)
                    self._remove_chains()  # stale jumps after an interrupted run
                    self._do_start(uplink, tailscale)
                    self._pause(0)
                    self.set_state("RUNNING")
                    self._monitor_loop()
                finally:
                    self.set_state("STOPPING")
                    self.cleanup()
        except _StartAborted as exc:
            self.log(str(exc))
        except Exception as exc:
            self.log(f"Lỗi nội bộ: {exc!r}")
        if not self._cancel.is_set():
            self.set_state("ERROR")

    # -- snapshot ---------------------------------------------------------
    def take_snapshot(self) -> None:
        if self.snapshot.taken:
            return
        snap = Snapshot(taken=True)
        out = self.runner.run(["sysctl", "-n", "net.ipv4.ip_forward"]).stdout.strip()
        if out not in ("0", "1"):
            raise _StartAborted("Không đọc được net.ipv4.ip_forward.")
        snap.ip_forward = out
        snap.usbmuxd_was_active = (
            self.runner.run(["systemctl", "is-active", "usbmuxd.service"]).stdout.strip()
            == "active"
        )
        snap.socket_was_active = (
            self.runner.run(["systemctl", "is-active", "usbmuxd.socket"]).stdout.strip()
            == "active"
        )
        prefs = ""
        if self.dry_run or shutil.which("tailscale"):
            prefs = self.runner.run(["tailscale", "debug", "prefs"]).stdout
        try:
            value = json.loads(prefs).get("ExitNodeAllowLANAccess")
            if isinstance(value, bool):
                snap.tailscale_allow_lan = value
        except (ValueError, AttributeError):
            snap.tailscale_allow_lan = None
        try:
            st = Path("/var/lib/lockdown").stat()
            snap.lockdown_uid, snap.lockdown_gid = st.st_uid, st.st_gid
        except OSError:
            pass
        self.snapshot = snap
        self.log(
            f"Snapshot: ip_forward={snap.ip_forward} "
            f"usbmuxd_active={snap.usbmuxd_was_active} "
            f"tailscale_allow_lan={snap.tailscale_allow_lan}"
        )

    # -- start ------------------------------------------------------------
    @staticmethod
    def _find_apple_initial_device(
        sysfs: Path = Path("/sys/bus/usb/devices"),
    ) -> Path | None:
        """Apple device still in initial mode (<=4 configs, no config 5)."""
        try:
            entries = sorted(sysfs.iterdir())
        except OSError:
            return None
        for entry in entries:
            if _read_text(entry / "idVendor") != APPLE_VENDOR:
                continue
            try:
                configs = int(_read_text(entry / "bNumConfigurations") or "0")
            except ValueError:
                continue
            if 0 < configs <= 4:
                return entry
        return None

    @staticmethod
    def _apple_usb_summary(sysfs: Path = Path("/sys/bus/usb/devices")) -> str:
        found: list[str] = []
        try:
            entries = sorted(sysfs.iterdir())
        except OSError:
            return "không đọc được sysfs"
        for entry in entries:
            if _read_text(entry / "idVendor") != "05ac":
                continue
            found.append(
                f"{entry.name} pid={_read_text(entry / 'idProduct') or '?'} "
                f"config={_read_text(entry / 'bConfigurationValue') or '?'} "
                f"configs={_read_text(entry / 'bNumConfigurations') or '?'}"
            )
        return "; ".join(found) if found else "không thấy thiết bị Apple nào"

    def _do_start(self, uplink_choice: str, want_tailscale: bool) -> None:
        r = self.runner
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.runtime_dir, 0o700)
        except OSError:
            pass

        # 1. Stop system usbmuxd and keep udev from restarting it (Neon).
        self.log("Mask + stop usbmuxd hệ thống (runtime)...")
        self._masked_usbmuxd = True  # mask can partially succeed
        if not r.ok(["systemctl", "mask", "--runtime", "usbmuxd.service", "usbmuxd.socket"]):
            raise _StartAborted("Không thể mask usbmuxd hệ thống.")
        # The socket unit is absent on some hosts. Check the service separately.
        socket_stopped = r.ok(["systemctl", "stop", "usbmuxd.socket"])
        if not socket_stopped and self.snapshot.socket_was_active:
            raise _StartAborted("Không thể dừng usbmuxd.socket hệ thống.")
        stopped = r.ok(["systemctl", "stop", "usbmuxd.service"])
        if not stopped and self.snapshot.usbmuxd_was_active:
            raise _StartAborted("Không thể dừng usbmuxd hệ thống.")
        # Limit recovery to our own staged binaries, never arbitrary dnsmasq.
        r.run(["pkill", "-f", r"^/.*/ios-tether-[0-9]+-[^/]+/backend/bin/(usbmuxd|dnsmasq) "])
        self._pause(0.01 if self.dry_run else 1.0)
        self._remove_socket()

        # 2. Bundled usbmuxd in CDC-NCM device mode 3.
        usbmuxd_bin = self.backend_dir / "bin" / "usbmuxd"
        # Run as root, exactly like Morton's proven manual script.
        # v1/v2 dropped to -U usbmux with a no-udev libusb: netlink
        # hotplug then missed the iPhone re-enumerating after the Mode 3
        # switch, so config 5 / cdc_ncm never came up and charging died
        # (live failure 2026-12-12). Lockdown ownership is restored to
        # the captured uid and gid instead.
        argv = [str(usbmuxd_bin), "-f", "-v", "-P", str(self.runtime_dir / "usbmuxd.pid")]
        self.log(f"Chạy usbmuxd đóng gói (Mode 3): {' '.join(argv)}")
        self._usbmuxd = self._spawn_child(
            argv,
            self.runtime_dir / "usbmuxd.log",
            env={**os.environ, "USBMUXD_DEFAULT_DEVICE_MODE": "3"},
        )

        self._usbmuxd_started = True
        r.run(["modprobe", "cdc_ncm"])  # best-effort, Neon cycle 2

        # 3. Wait for the real CDC-NCM interface.
        self.log(
            "Cắm iPhone vào (mở khóa, tắt Wi-Fi + dữ liệu di động). "
            "Nếu cắm sẵn từ trước mà chờ lâu, rút cáp ra cắm lại. "
            "Đang chờ interface :5.2..."
        )
        self._wait_for_iphone()
        assert self.iface is not None
        self.log(f"Interface thật: {self.iface} | phụ: {self.aux or 'không có'}")
        iface = self.iface

        # 4. Keep NetworkManager away from both interfaces.
        self._unmanage_interfaces()

        # 5. Gateway address (auto-rotate subnet if 10.42.0.0/24 taken).
        if not self.dry_run:
            addr = r.run(["ip", "-br", "addr"])
            route = r.run(["ip", "route"])
            if addr.returncode or route.returncode:
                raise _StartAborted("Không thể kiểm tra subnet đang sử dụng.")
            self._subnet_base = choose_subnet_base(addr.stdout, route.stdout)
            if self._subnet_base != 42:
                self.log(f"Subnet 10.42.0.0/24 đã bị chiếm, xoay sang {self.subnet}.")
        r.run(["ip", "link", "set", iface, "up"])
        if not r.ok(["ip", "addr", "add", f"{self.gw_ip}/24", "dev", iface]):
            raise _StartAborted(f"Không cấp được {self.gw_ip}/24 cho {iface}.")
        self._gateway_added = True
        self.log(f"{iface} = {self.gw_ip}/24")

        # 6. Uplink + forwarding + NAT chains.
        self.uplink = self._detect_uplink(uplink_choice)
        if not self.uplink:
            raise _StartAborted("Không tìm thấy uplink (default route).")
        self.tailscale_on = bool(
            want_tailscale and (self.dry_run or Path("/sys/class/net/tailscale0").exists())
        )
        self.log(f"Uplink: {self.uplink} | tailscale0: {'có' if self.tailscale_on else 'không'}")
        if not r.ok(["sysctl", "-w", "net.ipv4.ip_forward=1"]):
            raise _StartAborted("Không bật được IP forwarding.")
        if self.tailscale_on and self.snapshot.tailscale_allow_lan is False:
            status = r.run(["tailscale", "status"]).stdout
            if "exit node" in status and r.ok(
                ["tailscale", "set", "--exit-node-allow-lan-access=true"]
            ):
                self._changed_tailscale = True
        self._setup_iptables(iface)

        # 7. Bundled dnsmasq, then flap the link (no cable replug) for DHCP.
        lease = self.runtime_dir / "dnsmasq.leases"
        dnsmasq_bin = self.backend_dir / "bin" / "dnsmasq"
        argv = [
            str(dnsmasq_bin),
            "--no-daemon",
            "--user=root",
            "--port=0",
            "--conf-file=/dev/null",
            f"--interface={iface}",
            "--bind-interfaces",
            "--except-interface=lo",
            f"--listen-address={self.gw_ip}",
            "--no-resolv",
            "--no-hosts",
            "--log-dhcp",
            f"--dhcp-range=10.{self._subnet_base}.0.10,10.{self._subnet_base}.0.254,255.255.255.0,1h",
            f"--dhcp-option=6,{DNS_SERVERS}",
            f"--dhcp-leasefile={lease}",
            f"--pid-file={self.runtime_dir / 'dnsmasq.pid'}",
        ]
        self.log("Chạy dnsmasq đóng gói...")
        self._dnsmasq = self._spawn_child(argv, self.runtime_dir / "dnsmasq.log")
        self._pause(0.01 if self.dry_run else 2.0)
        if not self.dry_run and self._dnsmasq is not None and self._dnsmasq.poll() is not None:
            raise _StartAborted("dnsmasq đóng gói đã thoát sớm (log ở trên).")
        self._flap(iface)
        self.log("Đang chờ iPhone xin DHCP...")

    def _wait_for_iphone(self) -> None:
        wait_started = time.monotonic()
        deadline = wait_started + (2.0 if self.dry_run else 90.0)
        last_diag = 0.0
        prompted = False
        while True:
            if self._cancel.is_set():
                raise _StartAborted("Đã hủy khi chờ iPhone.")
            if self.dry_run:
                self.iface, self.aux = "enxFAKE0000002", "enxFAKE0000004"
                break
            self.iface, self.aux = find_iphone_ifaces()
            if self.iface:
                break
            if self._usbmuxd is not None and self._usbmuxd.poll() is not None:
                raise _StartAborted("usbmuxd đóng gói đã thoát sớm (log ở trên).")
            now = time.monotonic()
            # Device plugged in before Start sits in config 4 and vendor
            # GET_MODE times out (live log 2026-12-12); the proven manual
            # script replugs after usbmuxd starts. Only prompt for a physical replug.
            if not prompted and now - wait_started >= 3.0:
                device = self._find_apple_initial_device()
                if device is not None:
                    prompted = True
                    self.emit({"event": "replug"})
                    # Neon cycle 3: authorized toggle is NO-GO (no udev
                    # add/remove, EP0 may be hung). Physical replug only.
                    self.log(
                        f"iPhone còn initial mode ({device.name}): "
                        "mở khóa máy rồi RÚT CÁP RA CẮM LẠI ngay lúc này."
                    )
            if now - last_diag >= 5.0:
                last_diag = now
                self.log(f"Đang chờ cdc_ncm... Apple USB: {self._apple_usb_summary()}")
            if now > deadline:
                dmesg = self.runner.run(["dmesg", "--time-format", "iso"]).stdout
                hits = [ln for ln in dmesg.splitlines()
                        if "cdc_ncm" in ln or "05ac" in ln or "usb " in ln.lower()]
                for ln in hits[-5:]:
                    self.log(f"[dmesg] {ln.strip()}")
                raise _StartAborted(
                    "90 giây chưa thấy interface cdc_ncm của iPhone "
                    "(kiểm tra cáp/Trust, lsusb -t phải thấy Driver=cdc_ncm)."
                )
            self._pause(0.5)

    def _detect_uplink(self, choice: str) -> str | None:
        if choice and choice != "auto":
            if (choice in ("lo", "tailscale0", self.iface, self.aux)
                    or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,14}", choice)
                    or (not self.dry_run and not (Path("/sys/class/net") / choice).exists())):
                raise _StartAborted("Uplink không hợp lệ hoặc đã bị ngắt.")
            return choice
        out = self.runner.run(["ip", "route", "show", "default"]).stdout
        exclude = {"tailscale0", self.iface or "", self.aux or ""}
        return parse_default_uplink(out, exclude)

    def _unmanage_interfaces(self) -> None:
        if not self.iface:
            return
        if not self.dry_run and shutil.which("nmcli") is None:
            self.log("Không có NetworkManager (nmcli), bỏ qua bước NM.")
            return
        names = [self.iface] + ([self.aux] if self.aux else [])
        # Query before reload. NM_DEVICE_STATE_UNMANAGED = 10 in every locale.
        # Avoid overriding a user's unmanaged policy on either USB function.
        change = []
        for name in names:
            result = self.runner.run(["nmcli", "-g", "GENERAL.STATE", "device", "show", name])
            state = result.stdout.strip().partition(" ")[0]
            if result.returncode == 0 and state.isdecimal() and int(state) > 10:
                change.append(name)
        self._write_nm_conf(names)
        self.runner.run(["nmcli", "general", "reload"])
        for name in change:
            if self.runner.ok(["nmcli", "device", "set", name, "managed", "no"]):
                self._nm_changed.append(name)

    def _write_nm_conf(self, names: list[str]) -> None:
        if self.dry_run:
            self._nm_conf_written = True
            return
        content = "[keyfile]\nunmanaged-devices=" + ";".join(
            f"interface-name:{n}" for n in names
        ) + "\n"
        try:
            NM_CONF.parent.mkdir(parents=True, exist_ok=True)
            NM_CONF.write_text(content, encoding="utf-8")
            self._nm_conf_written = True
        except OSError as exc:
            self.log(f"Không ghi được NM conf runtime: {exc} (vẫn dùng nmcli managed no)")

    def _setup_iptables(self, iface: str) -> None:
        r = self.runner
        self._chains_created = True
        for chain in CHAINS:
            table = "nat" if chain.endswith("_NAT") else "mangle" if chain.endswith("_MANGLE") else "filter"
            if not r.ok(["iptables", "-t", table, "-N", chain]):
                raise _StartAborted(f"Không tạo được iptables chain {chain}.")
        rules: list[list[str]] = [
            ["iptables", "-A", "IOS_TETHER_IN", "-i", iface, "-p", "udp", "--dport", "67", "-j", "ACCEPT"],
            ["iptables", "-A", "IOS_TETHER_IN", "-i", iface, "-p", "udp", "--dport", "53", "-j", "ACCEPT"],
            ["iptables", "-A", "IOS_TETHER_IN", "-i", iface, "-p", "tcp", "--dport", "53", "-j", "ACCEPT"],
            ["iptables", "-A", "IOS_TETHER_IN", "-i", iface, "-p", "icmp", "-j", "ACCEPT"],
            ["iptables", "-A", "IOS_TETHER_FWD", "-i", iface, "-j", "ACCEPT"],
            ["iptables", "-A", "IOS_TETHER_FWD", "-o", iface, "-m", "conntrack",
             "--ctstate", "RELATED,ESTABLISHED", "-j", "ACCEPT"],
        ]
        uplinks = [self.uplink or ""] + (["tailscale0"] if self.tailscale_on else [])
        for up in uplinks:
            if not up:
                continue
            rules.append(["iptables", "-t", "nat", "-A", "IOS_TETHER_NAT",
                          "-s", self.subnet, "-o", up, "-j", "MASQUERADE"])
            rules.append(["iptables", "-t", "mangle", "-A", "IOS_TETHER_MANGLE",
                          "-o", up, "-p", "tcp", "--tcp-flags", "SYN,RST", "SYN",
                          "-j", "TCPMSS", "--clamp-mss-to-pmtu"])
        for rule in rules:
            if not r.ok(rule):
                raise _StartAborted(f"Không đặt được quy tắc {' '.join(rule)}.")
        jumps = [
            ["iptables", "-I", "INPUT", "1", "-j", "IOS_TETHER_IN"],
            ["iptables", "-I", "FORWARD", "1", "-j", "IOS_TETHER_FWD"],
            ["iptables", "-t", "nat", "-I", "POSTROUTING", "1", "-j", "IOS_TETHER_NAT"],
            ["iptables", "-t", "mangle", "-I", "FORWARD", "1", "-j", "IOS_TETHER_MANGLE"],
        ]
        for jump in jumps:
            if not r.ok(jump):
                raise _StartAborted(f"Không thêm được jump {jump[-1]}.")

    def _flap(self, iface: str) -> None:
        self.runner.run(["ip", "link", "set", iface, "down"])
        self._pause(0.01 if self.dry_run else 2.0)
        self.runner.run(["ip", "link", "set", iface, "up"])
        # The interface can lose its address across the flap (proven live).
        self._ensure_gateway_ip(iface)

    def _ensure_gateway_ip(self, iface: str) -> None:
        out = self.runner.run(["ip", "-br", "addr", "show", iface]).stdout
        if f"{self.gw_ip}/24" not in out.split():
            self.runner.run(["ip", "addr", "add", f"{self.gw_ip}/24", "dev", iface])

    def _spawn_child(
        self, argv: list[str], log_path: Path, env: dict[str, str] | None = None
    ) -> subprocess.Popen[bytes] | None:
        if self.dry_run:
            self.log(f"[dry-run] spawn {' '.join(argv)}")
            return None
        proc = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=env, start_new_session=True,
        )

        def forward() -> None:
            assert proc.stdout is not None
            with proc.stdout as stream:
                # Read whole lines across split UTF-8 writes. Bound malformed
                # lines and avoid accumulating session-long log files on disk.
                for raw in iter(lambda: stream.readline(8192), b""):
                    line = raw.decode("utf-8", "replace").strip()
                    if line and "libusb: debug" not in line.lower():
                        self.log(f"[{log_path.stem}] {line}")

        reader = threading.Thread(target=forward, daemon=True)
        reader.start()
        self._readers.append(reader)
        return proc

    # -- monitor ------------------------------------------------------------
    def _monitor_loop(self) -> None:
        flap_at = time.monotonic() + 20.0
        flapped = False
        missing = 0
        while self.state == "RUNNING" and not self._cancel.is_set():
            if self._cancel.wait(0.05 if self.dry_run else 2.0):
                break
            if self.dry_run:
                if self.client_ip is None:
                    self.client_ip = "10.42.0.26"
                    self.log(f"THÀNH CÔNG: iPhone nhận IP {self.client_ip} [dry-run]")
                    self.set_state("RUNNING")
                continue
            for name, proc in (("usbmuxd", self._usbmuxd), ("dnsmasq", self._dnsmasq)):
                if proc is not None and proc.poll() is not None:
                    raise _StartAborted(f"{name} đã thoát (rc={proc.returncode}).")
            if self.iface:
                if not (Path("/sys/class/net") / self.iface).exists():
                    missing += 1
                    if self.client_ip:
                        self.client_ip = None
                        self._report_state()
                    if missing >= 3:
                        raise _StartAborted("Mất kết nối USB. Cắm lại iPhone rồi bấm Start.")
                    continue
                missing = 0
                self._ensure_gateway_ip(self.iface)
            lease = _read_text(self.runtime_dir / "dnsmasq.leases")
            ip = parse_lease_ip(lease, self._subnet_base)
            if ip != self.client_ip:
                self.client_ip = ip
                if ip:
                    self.log(f"THÀNH CÔNG: iPhone nhận IP {ip}. Mở Safari thử google.com.")
                self.set_state("RUNNING")
            if self.client_ip is None and not flapped and time.monotonic() > flap_at:
                flapped = True
                if self.iface:
                    self.log("Chưa có DHCPACK sau 20s, flap link lần 2...")
                    self._flap(self.iface)

    # -- stop / cleanup -------------------------------------------------------
    def _remove_socket(self) -> None:
        if not self.dry_run:
            for socket in (USBMUXD_SOCKET, Path("/run/usbmuxd.pid")):
                try:
                    socket.unlink(missing_ok=True)
                except OSError as exc:
                    self.log(f"Không xóa được {socket}: {exc}")

    def _remove_chains(self) -> None:
        r = self.runner
        jumps = [
            ["iptables", "-D", "INPUT", "-j", "IOS_TETHER_IN"],
            ["iptables", "-D", "FORWARD", "-j", "IOS_TETHER_FWD"],
            ["iptables", "-t", "nat", "-D", "POSTROUTING", "-j", "IOS_TETHER_NAT"],
            ["iptables", "-t", "mangle", "-D", "FORWARD", "-j", "IOS_TETHER_MANGLE"],
        ]
        for jump in jumps:
            for _ in range(5):
                if not r.ok(jump):
                    break
        for chain in CHAINS:
            table = "nat" if chain.endswith("_NAT") else "mangle" if chain.endswith("_MANGLE") else "filter"
            r.run(["iptables", "-t", table, "-F", chain])
            r.run(["iptables", "-t", table, "-X", chain])
        self._chains_created = False

    def cleanup(self) -> None:
        """Idempotent full cleanup, only after the monitor has stopped."""
        r = self.runner
        # 1. Children.
        for proc in (self._dnsmasq, self._usbmuxd):
            try:
                self._terminate(proc)
            except (OSError, subprocess.TimeoutExpired) as exc:
                self.log(f"Không dừng được tiến trình: {exc}")
        for reader in self._readers:
            reader.join(timeout=2)
        self._readers.clear()
        self._dnsmasq = None
        self._usbmuxd = None
        if not self.dry_run:
            for name in ("usbmuxd.pid", "dnsmasq.pid", "dnsmasq.leases"):
                try:
                    (self.runtime_dir / name).unlink(missing_ok=True)
                except OSError:
                    pass
        if self._usbmuxd_started:
            self._remove_socket()
            self._usbmuxd_started = False
        if self._chains_created:
            self._remove_chains()
        # 3. ip_forward snapshot.
        if self.snapshot.taken and self.snapshot.ip_forward is not None:
            r.run(["sysctl", "-w", f"net.ipv4.ip_forward={self.snapshot.ip_forward}"])
        # 4. Interface IP + NetworkManager.
        if self.iface and self._gateway_added:
            self._gateway_added = False
            r.run(["ip", "addr", "del", f"{self.gw_ip}/24", "dev", self.iface])
            r.run(["ip", "link", "set", self.iface, "down"])
        if self._nm_conf_written and not self.dry_run:
            try:
                NM_CONF.unlink(missing_ok=True)
            except OSError:
                pass
        if self._nm_conf_written or self._nm_changed:
            r.run(["nmcli", "general", "reload"])
        self._nm_conf_written = False
        for name in self._nm_changed:
            r.run(["nmcli", "device", "set", name, "managed", "yes"])
        self._nm_changed.clear()
        # 5. Tailscale snapshot.
        if self._changed_tailscale and self.snapshot.tailscale_allow_lan is not None:
            val = "true" if self.snapshot.tailscale_allow_lan else "false"
            r.run(["tailscale", "set", f"--exit-node-allow-lan-access={val}"])
        self._changed_tailscale = False
        # Never guess pairing ownership on a host without a snapshot.
        if self.snapshot.lockdown_uid is not None and self.snapshot.lockdown_gid is not None:
            r.run(["chown", "-R", f"{self.snapshot.lockdown_uid}:{self.snapshot.lockdown_gid}",
                   "/var/lib/lockdown"])
        if self._masked_usbmuxd:
            r.run(["systemctl", "unmask", "--runtime", "usbmuxd.service", "usbmuxd.socket"])
            self._masked_usbmuxd = False
            if self.snapshot.socket_was_active:
                r.run(["systemctl", "start", "usbmuxd.socket"])
            if self.snapshot.usbmuxd_was_active:
                r.run(["systemctl", "start", "usbmuxd.service"])
            r.run(["udevadm", "trigger", "--subsystem-match=usb",
                       "--attr-match=idVendor=05ac"])
        self.iface = None
        self.aux = None
        self.client_ip = None
        self.uplink = None
        self.tailscale_on = False
        self.snapshot = Snapshot()

    @staticmethod
    def _terminate(proc: subprocess.Popen[bytes] | None) -> None:
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            proc.terminate()
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (OSError, ProcessLookupError):
                proc.kill()
            proc.wait(timeout=2.0)


class _StartAborted(Exception):
    pass


def main(argv: list[str] | None = None) -> int:
    # pkexec may clear LC_* and PYTHON* even when the client uses UTF-8.
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        configure = getattr(stream, "reconfigure", None)
        if configure:
            configure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="iOS tether root helper")
    parser.add_argument("--backend", required=True, help="backend dir with bin/usbmuxd, bin/dnsmasq")
    parser.add_argument("--runtime", required=True, help="writable runtime dir (0700)")
    parser.add_argument("--dry-run", action="store_true", help="record commands, change nothing")
    args = parser.parse_args(argv)
    dry = bool(args.dry_run or os.environ.get("IOS_TETHER_HELPER_DRY_RUN") == "1")
    if not dry and os.geteuid() != 0:
        stdout_emit({"event": "log", "msg": "Helper cần quyền root. Hãy dùng pkexec hoặc sudo."})
        return 2
    # The CLI owns terminal interrupts. It sends quit or closes the pipe.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    helper = Helper(Path(args.backend), Path(args.runtime), dry_run=dry)

    def terminate(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate)
    helper.log("Helper sẵn sàng." + (" [dry-run]" if dry else ""))
    helper.set_state("IDLE")
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                cmd = json.loads(line)
            except ValueError:
                helper.log(f"JSON không hợp lệ: {line[:120]}")
                continue
            if not isinstance(cmd, dict):
                helper.log("Lệnh phải là một đối tượng JSON.")
                continue
            if not helper.handle(cmd):
                return 0
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        # Even if the GUI closed both pipes, finish the same serialized path.
        if helper._worker is not None:
            helper.handle({"cmd": "quit"})
        # A killed client cannot remove its own stage. Only remove a private
        # stage containing this exact running script, never a supplied runtime.
        stage = Path(__file__).resolve().parent
        if (re.fullmatch(r"ios-tether-[0-9]+-[a-z0-9_]+", stage.name)
                and helper.runtime_dir == stage / "run"
                and helper.backend_dir == stage / "backend"
                and not (stage.stat().st_mode & 0o077)):
            shutil.rmtree(stage, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
