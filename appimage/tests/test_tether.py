#!/usr/bin/env python3
"""Tests for Share iPhone GUI/helper. Run: python3 -m unittest discover tests -v"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import time
import tracemalloc
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

import app as gui  # noqa: E402
import helper as helper_mod  # noqa: E402


def wait_for(predicate: Callable[[], bool], timeout: float = 10.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class TestParsing(unittest.TestCase):
    def test_lease_ip(self) -> None:
        text = "0 b2:70:2d:99:89:8c 10.42.0.26 iPhone 01:b2:70\n"
        self.assertEqual(helper_mod.parse_lease_ip(text), "10.42.0.26")
        self.assertIsNone(helper_mod.parse_lease_ip(""))
        self.assertIsNone(helper_mod.parse_lease_ip("x y 192.168.1.5 z"))

    def test_default_uplink(self) -> None:
        route = (
            "default dev tailscale0 table 52\n"
            "default via 192.168.1.1 dev wlp0s20f3 proto dhcp metric 600\n"
        )
        self.assertEqual(
            helper_mod.parse_default_uplink(route, {"tailscale0", "enx1"}), "wlp0s20f3"
        )

    def test_find_ifaces_fake_sysfs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            net = Path(tmp) / "net"
            for name, num in (("enxAAA2", "02"), ("enxAAA4", "04"), ("wlp0s20f3", "00")):
                dev = net / name / "device"
                dev.mkdir(parents=True)
                (dev / "bInterfaceNumber").write_text(num)
                (net / "idVendor").write_text("05ac")
                (net / "bConfigurationValue").write_text("5")
                drv = Path(tmp) / ("cdc_ncm" if name.startswith("enx") else "iwlwifi")
                drv.mkdir(exist_ok=True)
                (dev / "driver").symlink_to(drv)
            real, aux = helper_mod.find_iphone_ifaces(net)
            self.assertEqual((real, aux), ("enxAAA2", "enxAAA4"))


    def test_replug_on_different_ports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            net = Path(tmp) / "net"
            for port in range(5):
                name = f"usb{port}"
                device = Path(tmp) / f"3-{port + 1}"
                device.mkdir()
                (device / "driver").symlink_to(Path(tmp) / "cdc_ncm")
                (device / "bInterfaceNumber").write_text("02")
                entry = net / name
                entry.mkdir(parents=True)
                (entry / "device").symlink_to(device)
                for vendor, config in (("ffff", "5"), ("05ac", "4"), ("05ac", "5")):
                    (device / "idVendor").write_text(vendor)
                    (device / "bConfigurationValue").write_text(config)
                    expected = name if (vendor, config) == ("05ac", "5") else None
                    self.assertEqual(helper_mod.find_iphone_ifaces(net), (expected, None))
                shutil.rmtree(device)
                self.assertEqual(helper_mod.find_iphone_ifaces(net), (None, None))

    def test_find_ifaces_symlink_sysfs(self) -> None:
        # Real sysfs: /sys/class/net/<if>/device -> ../../devices/.../3-2:5.2
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            usb = root / "devices" / "pci" / "3-2"
            usb.mkdir(parents=True)
            (usb / "idVendor").write_text("05ac")
            (usb / "bConfigurationValue").write_text("5")
            drv = root / "cdc_ncm"
            drv.mkdir()
            net = root / "net"
            for name, num in (("enxREAL", "02"), ("enxAUX", "04")):
                iface = usb / f"3-2:5.{num[-1]}"
                iface.mkdir()
                (iface / "bInterfaceNumber").write_text(num)
                (iface / "driver").symlink_to(drv)
                entry = net / name
                entry.mkdir(parents=True)
                (entry / "device").symlink_to(iface)
            real, aux = helper_mod.find_iphone_ifaces(net)
            self.assertEqual(real, "enxREAL")
            self.assertEqual(aux, "enxAUX")
            (net / "enxLAN").mkdir()
            self.assertEqual(gui.list_uplinks(net), ["enxLAN"])
            # An auxiliary interface on a second phone must not be paired
            # with the first phone's data interface.
            (net / "enxAUX" / "device").unlink()
            other = root / "devices" / "other"
            other.mkdir()
            (other / "idVendor").write_text("05ac")
            (other / "bConfigurationValue").write_text("5")
            (other / "bInterfaceNumber").write_text("04")
            (other / "driver").symlink_to(drv)
            (net / "enxAUX" / "device").symlink_to(other)
            self.assertEqual(helper_mod.find_iphone_ifaces(net), ("enxREAL", None))
            (usb / "bConfigurationValue").unlink()
            self.assertEqual(helper_mod.find_iphone_ifaces(net), (None, None))

class TestLogBuffer(unittest.TestCase):
    def test_ring_buffer_50k_lines(self) -> None:
        buf = gui.LogBuffer()
        tracemalloc.start()
        for i in range(50_000):
            buf.append(f"log line {i} " + "x" * 80)
        current, _peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        self.assertEqual(len(buf), gui.MAX_LOG_LINES)
        self.assertIn("49999", buf.text())
        self.assertNotIn("log line 0 ", buf.text())
        # 2000 capped lines must stay well under 5 MB.
        self.assertLess(current, 5 * 1024 * 1024)


class TestHelperDryRun(unittest.TestCase):
    def make_helper(self) -> tuple[helper_mod.Helper, list[dict[str, Any]]]:
        events: list[dict[str, Any]] = []
        tmp = tempfile.mkdtemp(prefix="ios-tether-test-")
        self.addCleanup(shutil.rmtree, tmp)
        h = helper_mod.Helper(Path(tmp), Path(tmp) / "run", emit=events.append, dry_run=True)
        return h, events

    def test_start_restart_stop_cycle_and_cleanup(self) -> None:
        h, events = self.make_helper()
        h.handle({"cmd": "start", "uplink": "auto", "tailscale": True})
        self.assertTrue(wait_for(lambda: h.state == "RUNNING"))
        self.assertTrue(wait_for(lambda: h.client_ip == "10.42.0.26"))
        cmds = [" ".join(c) for c in h.runner.recorded]
        joined = "\n".join(cmds)
        self.assertIn("mask --runtime usbmuxd.service", joined)
        self.assertIn("IOS_TETHER_NAT", joined)
        self.assertIn("ip_forward=1", joined)

        h.handle({"cmd": "restart", "uplink": "auto", "tailscale": True})
        self.assertTrue(wait_for(lambda: h.state == "RUNNING"))

        h.handle({"cmd": "stop"})
        self.assertTrue(wait_for(lambda: h.state == "IDLE"))
        cmds = [" ".join(c) for c in h.runner.recorded]
        joined = "\n".join(cmds)
        # Snapshot restore: dry-run snapshot ip_forward=0, tailscale allow=false.
        self.assertIn("net.ipv4.ip_forward=0", joined)
        self.assertIn("--exit-node-allow-lan-access=false", joined)
        self.assertIn("unmask --runtime usbmuxd.service", joined)
        self.assertIn("-X IOS_TETHER_NAT", joined)
        self.assertIsNone(h.iface)
        states = [e["state"] for e in events if e.get("event") == "state"]
        self.assertIn("RUNNING", states)
        self.assertEqual(states[-1], "IDLE")

    def test_cleanup_idempotent(self) -> None:
        h, _ = self.make_helper()
        h.cleanup()
        h.cleanup()  # must not raise


class TestHelperSubprocess(unittest.TestCase):
    def spawn(self) -> subprocess.Popen[str]:
        tmp = tempfile.mkdtemp(prefix="ios-tether-test-")
        self.addCleanup(shutil.rmtree, tmp)
        return subprocess.Popen(
            [sys.executable, str(ROOT / "app" / "helper.py"),
             "--backend", tmp, "--runtime", str(Path(tmp) / "run"), "--dry-run"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1,
        )

    def read_until_state(self, proc: subprocess.Popen[str], want: str) -> list[dict[str, Any]]:
        assert proc.stdout is not None
        seen: list[dict[str, Any]] = []
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            obj = json.loads(line)
            seen.append(obj)
            if obj.get("event") == "state" and obj.get("state") == want:
                return seen
        raise AssertionError(f"never reached {want}: {seen}")

    def test_protocol_and_quit(self) -> None:
        proc = self.spawn()
        assert proc.stdin is not None
        self.read_until_state(proc, "IDLE")
        proc.stdin.write(json.dumps({"cmd": "start", "uplink": "auto", "tailscale": True}) + "\n")
        proc.stdin.flush()
        self.read_until_state(proc, "RUNNING")
        proc.stdin.write(json.dumps({"cmd": "stop"}) + "\n")
        proc.stdin.flush()
        self.read_until_state(proc, "IDLE")
        proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
        proc.stdin.flush()
        self.assertEqual(proc.wait(timeout=10), 0)
        proc.stdin.close()
        assert proc.stdout is not None
        proc.stdout.close()

    def test_eof_watchdog(self) -> None:
        proc = self.spawn()
        assert proc.stdin is not None
        self.read_until_state(proc, "IDLE")
        proc.stdin.write(json.dumps({"cmd": "start", "uplink": "auto", "tailscale": True}) + "\n")
        proc.stdin.flush()
        self.read_until_state(proc, "RUNNING")
        proc.stdin.close()  # GUI died
        self.assertEqual(proc.wait(timeout=15), 0)
        assert proc.stdout is not None
        proc.stdout.close()


class TestGuiClientCycles(unittest.TestCase):
    def test_20_cycles_no_leak_no_orphan(self) -> None:
        with tempfile.TemporaryDirectory() as runtime:
            from unittest.mock import patch

            self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=runtime))
            events: queue.Queue[dict[str, Any]] = queue.Queue()
            client = gui.HelperClient(events, dry_run=True)
            self.addCleanup(client.shutdown)
            states: list[str] = []

            def drain_until(want: str) -> None:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    obj = events.get(timeout=5)
                    if obj.get("event") == "state":
                        states.append(obj["state"])
                        if obj["state"] == want:
                            return
                raise AssertionError(f"never reached {want}, states={states}")

            def rss_kb() -> int:
                for line in Path("/proc/self/status").read_text().splitlines():
                    if line.startswith("VmRSS:"):
                        return int(line.split()[1])
                return 0

            def fd_count() -> int:
                return len(os.listdir("/proc/self/fd"))

            def counts() -> tuple[int, int, int]:
                assert client.proc
                # Give the old monitor one polling interval to exit.
                time.sleep(0.25)
                proc = Path(f"/proc/{client.proc.pid}")
                rss = next(int(ln.split()[1]) for ln in (proc / "status").read_text().splitlines()
                           if ln.startswith("VmRSS:"))
                return (rss + rss_kb(), fd_count() + len(list((proc / "fd").iterdir())),
                        len(os.listdir("/proc/self/task")) + len(list((proc / "task").iterdir())))

            rss_cycle5 = fd_cycle5 = threads5 = 0
            for cycle in range(1, 21):
                client.send({"cmd": "start", "uplink": "auto", "tailscale": True})
                drain_until("RUNNING")
                drain_until("RUNNING")  # lease event
                client.send({"cmd": "restart", "uplink": "auto", "tailscale": True})
                drain_until("STARTING")
                drain_until("RUNNING")
                client.send({"cmd": "stop"})
                drain_until("IDLE")
                if cycle == 5:
                    rss_cycle5, fd_cycle5, threads5 = counts()
            rss20, fd20, threads20 = counts()
            print(f"Threads {threads5}->{threads20}")
            self.assertLessEqual(abs(threads20 - threads5), 1)
            print(f"\nRSS cycle5={rss_cycle5}KB cycle20={rss20}KB FD {fd_cycle5}->{fd20}")
            self.assertLess(rss20 - rss_cycle5, 3 * 1024, "RSS grew >3MB cycles 5->20")
            self.assertLessEqual(abs(fd20 - fd_cycle5), 1, "FD count drifted")
            stage = client.stage_dir
            client.shutdown()
            self.assertIsNone(client.proc)
            if stage is not None:
                self.assertFalse(stage.exists(), "stage dir not removed")


class TestAppleInitialDevice(unittest.TestCase):
    def test_find_initial_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, vendor, configs in (
                ("3-2", "05ac", "4"),
                ("3-3", "05ac", "5"),
                ("3-4", "1234", "4"),
            ):
                d = root / name
                d.mkdir()
                (d / "idVendor").write_text(vendor)
                (d / "bNumConfigurations").write_text(configs)
                (d / "authorized").write_text("1")
            found = helper_mod.Helper._find_apple_initial_device(root)
            self.assertIsNotNone(found)
            assert found is not None
            self.assertEqual(found.name, "3-2")


class TestStaging(unittest.TestCase):
    """Regression: Errno 103 copying backend from AppImage FUSE mount."""

    def test_stage_via_appimage_extract(self) -> None:
        appimage = ROOT / "Share-iPhone-x86_64.AppImage"
        if not appimage.is_file():
            self.skipTest("AppImage not built")
        with tempfile.TemporaryDirectory() as runtime:
            old = {k: os.environ.get(k) for k in ("XDG_RUNTIME_DIR", "APPIMAGE", "APPDIR")}
            os.environ["XDG_RUNTIME_DIR"] = runtime
            os.environ["APPIMAGE"] = str(appimage)
            os.environ["APPDIR"] = "/nonexistent-fuse-mount"
            try:
                client = gui.HelperClient(queue.Queue(), dry_run=True)
                stage = client._stage()
                self.assertTrue((stage / "backend/bin/usbmuxd").is_file())
                self.assertTrue(os.access(stage / "backend/bin/usbmuxd", os.X_OK))
                self.assertTrue((stage / "backend/bin/dnsmasq").is_file())
                self.assertTrue((stage / "helper.py").is_file())
                self.assertTrue((stage / "python/bin/python3").exists())
                self.assertFalse((stage / "extract").exists())
                client.shutdown()
                self.assertFalse(stage.exists())
            finally:
                for k, v in old.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_stage_fallback_copy_when_appimage_bogus(self) -> None:
        with tempfile.TemporaryDirectory() as runtime:
            old = {k: os.environ.get(k) for k in ("XDG_RUNTIME_DIR", "APPIMAGE", "APPDIR")}
            os.environ["XDG_RUNTIME_DIR"] = runtime
            os.environ["APPIMAGE"] = "/nonexistent/Share.AppImage"
            os.environ.pop("APPDIR", None)
            try:
                client = gui.HelperClient(queue.Queue(), dry_run=True)
                stage = client._stage()
                self.assertTrue((stage / "backend/bin/usbmuxd").is_file())
                self.assertTrue((stage / "helper.py").is_file())
                client.shutdown()
            finally:
                for k, v in old.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
