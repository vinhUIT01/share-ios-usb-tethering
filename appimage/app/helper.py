#!/usr/bin/env python3
"""Root helper for iOS USB reverse tethering (Share iPhone AppImage).

Runs as root via pkexec, spawned once by the unprivileged GUI.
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
import json
import os
import pwd
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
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
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


@dataclass
class Snapshot:
    ip_forward: str | None = None
    usbmuxd_was_active: bool = False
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
        self.recorded.append(list(argv))
        if self.dry_run:
            return subprocess.CompletedProcess(argv, 0, stdout=self._fake_stdout(argv), stderr="")
        try:
            return subprocess.run(
                argv, capture_output=True, encoding="utf-8", errors="replace",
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
    real: str | None = None
    aux: str | None = None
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
        resolved = device.resolve()  # symlink: textual .parent is wrong tree
        for parent in (resolved, resolved.parent, resolved.parent.parent):
            vendor = vendor or _read_text(parent / "idVendor")
            config = config or _read_text(parent / "bConfigurationValue")
        if vendor.lower() != APPLE_VENDOR:
            continue
        if config and config != "5":
            continue
        if iface_num == "02":
            real = entry.name
        elif iface_num == "04":
            aux = entry.name
    return real, aux


def parse_lease_ip(lease_text: str) -> str | None:
    """dnsmasq lease line: <expiry> <mac> <ip> <hostname> <client-id>."""
    for line in lease_text.splitlines():
        parts = line.split()
        if len(parts) >= 3 and re.fullmatch(r"10\.(?:4[2-9])\.0\.\d{1,3}", parts[2]):
            return parts[2]
    return None


def choose_subnet_base(addr_text: str, route_text: str) -> int:
    """First free 10.<42..49>.0.0/24 (auto-rotate on conflict)."""
    used = addr_text + "\n" + route_text
    for base in range(42, 50):
        if f"10.{base}." not in used:
            return base
    return 42


def parse_default_uplink(route_text: str, exclude: set[str]) -> str | None:
    for line in route_text.splitlines():
        parts = line.split()
        if parts[:1] == ["default"] and "dev" in parts:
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
        self.emit = emit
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
        self._monitor: threading.Thread | None = None
        self._usbmuxd: subprocess.Popen[bytes] | None = None
        self._dnsmasq: subprocess.Popen[bytes] | None = None
        self._changed_tailscale = False
        self._masked_usbmuxd = False
        self._nm_conf_written = False
        self._chains_created = False
        self._subnet_base = 42

    @property
    def gw_ip(self) -> str:
        return f"10.{self._subnet_base}.0.1"

    @property
    def subnet(self) -> str:
        return f"10.{self._subnet_base}.0.0/24"

    # -- events ---------------------------------------------------------
    def log(self, msg: str) -> None:
        self.emit({"event": "log", "msg": msg})

    def set_state(self, state: str) -> None:
        self.state = state
        self.emit(
            {
                "event": "state",
                "state": state,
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
        if name in ("start", "restart"):
            uplink = str(cmd.get("uplink") or "auto")
            tailscale = bool(cmd.get("tailscale", True))
            self._spawn_worker(lambda: self._start_sequence(uplink, tailscale))
        elif name == "stop":
            self._cancel.set()
            self._spawn_worker(self._stop_sequence)
        elif name == "status":
            self.set_state(self.state)
        elif name == "quit":
            self._cancel.set()
            self.cleanup()
            self.set_state("IDLE")
            return False
        else:
            self.log(f"Lệnh không rõ: {name!r}")
        return True

    def _spawn_worker(self, fn: Callable[[], None]) -> None:
        if self._worker is not None and self._worker.is_alive():
            # Serialize: wait briefly for the previous sequence to notice cancel.
            self._worker.join(timeout=3.0)
        self._worker = threading.Thread(target=self._guard(fn), daemon=True)
        self._worker.start()

    def _guard(self, fn: Callable[[], None]) -> Callable[[], None]:
        def run() -> None:
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 - helper must never die silently
                self.log(f"Lỗi nội bộ: {exc!r}")
                self.cleanup()
                self.set_state("ERROR")

        return run

    # -- snapshot ---------------------------------------------------------
    def take_snapshot(self) -> None:
        if self.snapshot.taken:
            return
        snap = Snapshot(taken=True)
        out = self.runner.run(["sysctl", "-n", "net.ipv4.ip_forward"]).stdout.strip()
        snap.ip_forward = out or None
        snap.usbmuxd_was_active = (
            self.runner.run(["systemctl", "is-active", "usbmuxd.service"]).stdout.strip()
            == "active"
        )
        prefs = self.runner.run(["tailscale", "debug", "prefs"]).stdout
        try:
            snap.tailscale_allow_lan = bool(json.loads(prefs).get("ExitNodeAllowLANAccess"))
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
    def _start_sequence(self, uplink_choice: str, want_tailscale: bool) -> None:
        with self._lock:
            self._cancel.clear()
            self.set_state("STARTING")
            self.take_snapshot()
            self.cleanup(keep_snapshot=True)  # idempotent: clear leftovers first
            self._cancel.clear()
            try:
                self._do_start(uplink_choice, want_tailscale)
            except _StartAborted as exc:
                self.log(str(exc))
                self.cleanup(keep_snapshot=True)
                self.set_state("IDLE" if self._cancel.is_set() else "ERROR")
                return
            self.set_state("RUNNING")
            self._monitor = threading.Thread(target=self._monitor_loop, daemon=True)
            self._monitor.start()

    def _emit_usbmuxd_log(self, offset: int) -> int:
        """Forward new bundled-usbmuxd log lines to the GUI log panel."""
        path = self.runtime_dir / "usbmuxd.log"
        try:
            with path.open("rb") as fh:
                fh.seek(offset)
                data = fh.read()
                new_offset = fh.tell()
        except OSError:
            return offset
        for line in data.decode("utf-8", "replace").splitlines():
            line = line.strip()
            if line and "libusb: debug" not in line:
                self.log(f"[usbmuxd] {line}")
        return new_offset

    def _emit_child_log(self, name: str, path: Path, tail: int = 15) -> None:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return
        for line in lines[-tail:]:
            if line.strip() and "libusb: debug" not in line:
                self.log(f"[{name}] {line.strip()}")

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
            if 0 < configs <= 4 and (entry / "authorized").exists():
                return entry
        return None

    def _toggle_authorized(self, device: Path) -> bool:
        """Software replug: authorized 0 -> 1 (manual script replugs)."""
        try:
            (device / "authorized").write_text("0\n")
            time.sleep(1.0)
            (device / "authorized").write_text("1\n")
            return True
        except OSError as exc:
            self.log(f"Toggle authorized {device.name} lỗi: {exc}")
            return False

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
        r.run(["systemctl", "mask", "--runtime", "usbmuxd.service", "usbmuxd.socket"])
        self._masked_usbmuxd = True
        r.run(["systemctl", "stop", "usbmuxd.service", "usbmuxd.socket"])
        r.run(["pkill", "-f", r"ios-tether-.*/bin/usbmuxd"])
        r.run(["pkill", "-f", r"dnsmasq.*--interface=enx"])
        time.sleep(0.2 if self.dry_run else 1.0)

        # 2. Bundled usbmuxd in CDC-NCM device mode 3.
        usbmuxd_bin = self.backend_dir / "bin" / "usbmuxd"
        # Run as root, exactly like Morton's proven manual script.
        # v1/v2 dropped to -U usbmux with a no-udev libusb: netlink
        # hotplug then missed the iPhone re-enumerating after the Mode 3
        # switch, so config 5 / cdc_ncm never came up and charging died
        # (live failure 2026-12-12). Lockdown ownership is restored to
        # usbmux in cleanup() instead.
        argv = [str(usbmuxd_bin), "-f", "-v", "-P", str(self.runtime_dir / "usbmuxd.pid")]
        self.log(f"Chạy usbmuxd đóng gói (Mode 3): {' '.join(argv)}")
        self._usbmuxd = self._spawn_child(
            argv,
            self.runtime_dir / "usbmuxd.log",
            env={**os.environ, "USBMUXD_DEFAULT_DEVICE_MODE": "3"},
        )

        r.run(["modprobe", "cdc_ncm"])  # best-effort, Neon cycle 2

        # 3. Wait for the real CDC-NCM interface.
        self.log(
            "Cắm iPhone vào (mở khóa, tắt Wi-Fi + dữ liệu di động). "
            "Nếu cắm sẵn từ trước mà chờ lâu, rút cáp ra cắm lại. "
            "Đang chờ interface :5.2..."
        )
        wait_started = time.monotonic()
        deadline = wait_started + (2.0 if self.dry_run else 90.0)
        log_offset = 0
        last_diag = 0.0
        toggled = False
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
                self._emit_usbmuxd_log(log_offset)
                raise _StartAborted("usbmuxd đóng gói đã thoát sớm (log ở trên).")
            now = time.monotonic()
            # Device plugged in before Start sits in config 4 and vendor
            # GET_MODE times out (live log 2026-12-12); the proven manual
            # script replugs after usbmuxd starts. Simulate that once.
            if not toggled and now - wait_started >= 3.0:
                toggled = True
                device = self._find_apple_initial_device()
                if device is not None:
                    # Neon cycle 3: authorized toggle is NO-GO (no udev
                    # add/remove, EP0 may be hung). Physical replug only.
                    self.log(
                        f"iPhone còn initial mode ({device.name}): "
                        "mở khóa máy rồi RÚT CÁP RA CẮM LẠI ngay lúc này."
                    )
            if now - last_diag >= 5.0:
                last_diag = now
                log_offset = self._emit_usbmuxd_log(log_offset)
                self.log(f"Đang chờ cdc_ncm... Apple USB: {self._apple_usb_summary()}")
            if now > deadline:
                self._emit_usbmuxd_log(log_offset)
                dmesg = r.run(["dmesg", "--time-format", "iso"]).stdout
                hits = [ln for ln in dmesg.splitlines()
                        if "cdc_ncm" in ln or "05ac" in ln or "usb " in ln.lower()]
                for ln in hits[-5:]:
                    self.log(f"[dmesg] {ln.strip()}")
                raise _StartAborted(
                    "90 giây chưa thấy interface cdc_ncm của iPhone "
                    "(kiểm tra cáp/Trust, lsusb -t phải thấy Driver=cdc_ncm)."
                )
            time.sleep(0.5)
        self.log(f"Interface thật: {self.iface} | phụ: {self.aux or 'không có'}")
        iface = self.iface

        # 4. Keep NetworkManager away from both interfaces.
        self._write_nm_conf()
        self._nmcli("general", "reload")
        self._nmcli("device", "set", iface, "managed", "no")
        if self.aux:
            self._nmcli("device", "set", self.aux, "managed", "no")

        # 5. Gateway address (auto-rotate subnet if 10.42.0.0/24 taken).
        if not self.dry_run:
            addr_out = r.run(["ip", "-br", "addr"]).stdout
            route_out = r.run(["ip", "route"]).stdout
            self._subnet_base = choose_subnet_base(addr_out, route_out)
            if self._subnet_base != 42:
                self.log(f"Subnet 10.42.0.0/24 đã bị chiếm, xoay sang {self.subnet}.")
        r.run(["ip", "link", "set", iface, "up"])
        r.run(["ip", "addr", "flush", "dev", iface])
        if not r.ok(["ip", "addr", "add", f"{self.gw_ip}/24", "dev", iface]):
            raise _StartAborted(f"Không cấp được {self.gw_ip}/24 cho {iface}.")
        self.log(f"{iface} = {self.gw_ip}/24")

        # 6. Uplink + forwarding + NAT chains.
        self.uplink = self._detect_uplink(uplink_choice)
        if not self.uplink:
            raise _StartAborted("Không tìm thấy uplink (default route).")
        self.tailscale_on = bool(
            want_tailscale and (self.dry_run or Path("/sys/class/net/tailscale0").exists())
        )
        self.log(f"Uplink: {self.uplink} | tailscale0: {'có' if self.tailscale_on else 'không'}")
        r.run(["sysctl", "-w", "net.ipv4.ip_forward=1"])
        if self.tailscale_on:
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
        time.sleep(0.2 if self.dry_run else 2.0)
        if not self.dry_run and self._dnsmasq is not None and self._dnsmasq.poll() is not None:
            self._emit_child_log("dnsmasq", self.runtime_dir / "dnsmasq.log")
            raise _StartAborted("dnsmasq đóng gói đã thoát sớm (log ở trên).")
        self._flap(iface)
        self.log("Đang chờ iPhone xin DHCP...")

    def _detect_uplink(self, choice: str) -> str | None:
        if choice and choice != "auto":
            return choice
        out = self.runner.run(["ip", "route", "show", "default"]).stdout
        exclude = {"tailscale0", self.iface or "", self.aux or ""}
        return parse_default_uplink(out, exclude)

    def _nmcli(self, *args: str) -> None:
        # Headless Debian may have no NetworkManager at all: optional.
        if not self.dry_run and shutil.which("nmcli") is None:
            return
        self.runner.run(["nmcli", *args])

    def _write_nm_conf(self) -> None:
        if not self.dry_run and shutil.which("nmcli") is None:
            self.log("Không có NetworkManager (nmcli), bỏ qua bước NM.")
            return
        if self.dry_run or not self.iface:
            self._nm_conf_written = True
            return
        names = [self.iface] + ([self.aux] if self.aux else [])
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
        for chain in CHAINS:
            table = "nat" if chain.endswith("_NAT") else "mangle" if chain.endswith("_MANGLE") else "filter"
            r.run(["iptables", "-t", table, "-N", chain])
            r.run(["iptables", "-t", table, "-F", chain])
        self._chains_created = True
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
            r.run(rule)
        jumps = [
            ["iptables", "-I", "INPUT", "1", "-j", "IOS_TETHER_IN"],
            ["iptables", "-I", "FORWARD", "1", "-j", "IOS_TETHER_FWD"],
            ["iptables", "-t", "nat", "-I", "POSTROUTING", "1", "-j", "IOS_TETHER_NAT"],
            ["iptables", "-t", "mangle", "-I", "FORWARD", "1", "-j", "IOS_TETHER_MANGLE"],
        ]
        for jump in jumps:
            check = [a if a != "-I" else "-C" for a in jump]
            check = [a for a in check if a != "1"]
            if not r.ok(check):
                r.run(jump)

    def _flap(self, iface: str) -> None:
        self.runner.run(["ip", "link", "set", iface, "down"])
        time.sleep(0.1 if self.dry_run else 2.0)
        self.runner.run(["ip", "link", "set", iface, "up"])
        # The interface can lose its address across the flap (proven live).
        self._ensure_gateway_ip(iface)

    def _ensure_gateway_ip(self, iface: str) -> None:
        out = self.runner.run(["ip", "-br", "addr", "show", iface]).stdout
        if self.gw_ip not in out:
            self.runner.run(["ip", "addr", "add", f"{self.gw_ip}/24", "dev", iface])

    def _spawn_child(
        self, argv: list[str], log_path: Path, env: dict[str, str] | None = None
    ) -> subprocess.Popen[bytes] | None:
        if self.dry_run:
            self.log(f"[dry-run] spawn {' '.join(argv)}")
            return None
        log_file = open(log_path, "ab", buffering=0)  # noqa: SIM115 - child owns fd
        return subprocess.Popen(
            argv, stdout=log_file, stderr=subprocess.STDOUT, env=env,
            start_new_session=True,
        )

    # -- monitor ------------------------------------------------------------
    def _monitor_loop(self) -> None:
        flap_at = time.monotonic() + 20.0
        flapped = False
        while self.state == "RUNNING" and not self._cancel.is_set():
            time.sleep(0.2 if self.dry_run else 2.0)
            if self.state != "RUNNING":
                break
            if self.dry_run:
                if self.client_ip is None:
                    self.client_ip = "10.42.0.26"
                    self.log(f"THÀNH CÔNG: iPhone nhận IP {self.client_ip} [dry-run]")
                    self.set_state("RUNNING")
                continue
            for name, proc in (("usbmuxd", self._usbmuxd), ("dnsmasq", self._dnsmasq)):
                if proc is not None and proc.poll() is not None:
                    self._emit_child_log(name, self.runtime_dir / f"{name}.log")
                    self.log(f"{name} đã thoát (rc={proc.returncode}). Bấm Restart hoặc Kill.")
                    self.set_state("ERROR")
                    return
            if self.iface:
                self._ensure_gateway_ip(self.iface)
            lease = _read_text(self.runtime_dir / "dnsmasq.leases")
            ip = parse_lease_ip(lease)
            if ip and ip != self.client_ip:
                self.client_ip = ip
                self.log(f"THÀNH CÔNG: iPhone nhận IP {ip}. Mở Safari thử google.com.")
                self.set_state("RUNNING")
            if self.client_ip is None and not flapped and time.monotonic() > flap_at:
                flapped = True
                if self.iface:
                    self.log("Chưa có DHCPACK sau 20s, flap link lần 2...")
                    self._flap(self.iface)

    # -- stop / cleanup -------------------------------------------------------
    def _stop_sequence(self) -> None:
        with self._lock:
            if self.state != "IDLE":
                self.set_state("STOPPING")
            self.cleanup()
            self.set_state("IDLE")
            self.log("Đã dừng share, trạng thái hệ thống đã khôi phục.")

    def cleanup(self, keep_snapshot: bool = False) -> None:
        """Idempotent full cleanup + snapshot restore (Neon checklist)."""
        r = self.runner
        # 1. Children.
        for proc in (self._dnsmasq, self._usbmuxd):
            self._terminate(proc)
        self._dnsmasq = None
        self._usbmuxd = None
        if not self.dry_run:
            for name in ("usbmuxd.pid", "dnsmasq.pid", "dnsmasq.leases"):
                try:
                    (self.runtime_dir / name).unlink(missing_ok=True)
                except OSError:
                    pass
            try:
                USBMUXD_SOCKET.unlink(missing_ok=True)
                Path("/run/usbmuxd.pid").unlink(missing_ok=True)
            except OSError:
                pass
        # 2. iptables custom chains.
        if self._chains_created or self.dry_run:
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
        # 3. ip_forward snapshot.
        if self.snapshot.taken and self.snapshot.ip_forward is not None:
            r.run(["sysctl", "-w", f"net.ipv4.ip_forward={self.snapshot.ip_forward}"])
        # 4. Interface IP + NetworkManager.
        if self.iface:
            r.run(["ip", "addr", "del", f"{self.gw_ip}/24", "dev", self.iface])
            r.run(["ip", "link", "set", self.iface, "down"])
        if self._nm_conf_written and not self.dry_run:
            try:
                NM_CONF.unlink(missing_ok=True)
            except OSError:
                pass
        self._nm_conf_written = False
        self._nmcli("general", "reload")
        if self.iface:
            self._nmcli("device", "set", self.iface, "managed", "yes")
        if self.aux:
            self._nmcli("device", "set", self.aux, "managed", "yes")
        # 5. Tailscale snapshot.
        if self._changed_tailscale and self.snapshot.tailscale_allow_lan is not None:
            val = "true" if self.snapshot.tailscale_allow_lan else "false"
            r.run(["tailscale", "set", f"--exit-node-allow-lan-access={val}"])
        self._changed_tailscale = False
        # 6. Lockdown ownership back to usbmux (bundled usbmuxd ran as
        # root), then system usbmuxd back.
        if self.snapshot.lockdown_uid is not None and self.snapshot.lockdown_gid is not None:
            if Path("/var/lib/lockdown").is_dir() or self.dry_run:
                r.run(["chown", "-R",
                       f"{self.snapshot.lockdown_uid}:{self.snapshot.lockdown_gid}",
                       "/var/lib/lockdown"])
        else:
            try:
                pwd.getpwnam("usbmux")
                if Path("/var/lib/lockdown").is_dir() or self.dry_run:
                    r.run(["chown", "-R", "usbmux:usbmux", "/var/lib/lockdown"])
            except KeyError:
                pass
        if self._masked_usbmuxd:
            r.run(["systemctl", "unmask", "--runtime", "usbmuxd.service", "usbmuxd.socket"])
            self._masked_usbmuxd = False
            if self.snapshot.usbmuxd_was_active:
                r.run(["systemctl", "start", "usbmuxd.service"])
                r.run(["udevadm", "trigger", "--subsystem-match=usb",
                       "--attr-match=idVendor=05ac"])
        self.iface = None
        self.aux = None
        self.client_ip = None
        self.uplink = None
        self.tailscale_on = False
        if not keep_snapshot:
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
        stdout_emit({"event": "log", "msg": "Helper phải chạy root (qua pkexec)."})
        return 2
    # The CLI owns terminal interrupts. It sends quit or closes the pipe.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    helper = Helper(Path(args.backend), Path(args.runtime), dry_run=dry)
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
            if not helper.handle(cmd):
                return 0
    except KeyboardInterrupt:
        pass
    # EOF: GUI gone -> watchdog cleanup (Neon).
    helper.log("GUI đã đóng/mất kết nối, tự dọn dẹp...")
    helper._cancel.set()
    helper.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
