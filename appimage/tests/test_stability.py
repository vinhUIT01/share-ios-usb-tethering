"""Linux lifecycle regressions. Child simulations never touch host network state."""
from __future__ import annotations

import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))

import app  # noqa: E402
import helper  # noqa: E402


class Session(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.events: list[dict[str, Any]] = []
        self.h = helper.Helper(self.root, self.root / "run", self.events.append, dry_run=True)
        self.addCleanup(self.h.handle, {"cmd": "quit"})

    def test_cli_config(self) -> None:
        with patch.dict(os.environ, IOS_TETHER_DRY_RUN="0"), patch.object(
                app, "run_cli", return_value=0) as run:
            app.main(["--cli"])
            run.assert_called_once_with("auto", True, False, False)
            os.environ["IOS_TETHER_DRY_RUN"] = "1"
            app.main(["--cli", "--uplink", "eth0.2", "--ascii", "--no-tailscale"])
            run.assert_called_with("eth0.2", False, True, True)

    def test_invalid_uplinks(self) -> None:
        self.h.iface, self.h.aux = "data", "aux"
        for name in ("lo", "tailscale0", "data", "aux", "../eth0", "-a", "a" * 16):
            with self.subTest(name=name), self.assertRaisesRegex(helper._StartAborted, "Uplink"):
                self.h._detect_uplink(name)

    def test_snapshot_preserves_inactive_units_and_existing_lan(self) -> None:
        fake = self.h.runner._fake_stdout
        for prefs, expected in (('{"ExitNodeAllowLANAccess": true}', True),
                                ('{"ExitNodeAllowLANAccess": "false"}', None),
                                ("invalid", None), ("null", None)):
            with self.subTest(prefs=prefs), patch.object(
                    self.h.runner, "_fake_stdout",
                    side_effect=lambda cmd: prefs if "debug" in cmd else
                    "inactive" if "is-active" in cmd else fake(cmd)):
                self.h.runner.recorded.clear()
                self.h.take_snapshot()
                self.assertIs(self.h.snapshot.tailscale_allow_lan, expected)
                self.h._do_start("eth0", True)
                self.h.cleanup()
                commands = self.h.runner.recorded.copy()
                self.h.cleanup()
                self.assertEqual(commands, self.h.runner.recorded)
                self.assertFalse(any(c[:2] in (["systemctl", "start"], ["tailscale", "set"])
                                     for c in commands))
                for chain in helper.CHAINS:
                    for action in ("-D", "-F", "-X"):
                        self.assertTrue(any(action in c and c[-1] == chain for c in commands))

    def test_subnet_rotation_and_expiry(self) -> None:
        self.assertEqual(helper.choose_subnet_base("eth0 UP 10.42.0.4/24",
                                                  "10.43.0.0/24 dev lan"), 44)
        self.assertEqual(helper.choose_subnet_base("10.42.8.1/24", "0.0.0.0/0"), 42)
        with self.assertRaises(helper._StartAborted):
            helper.choose_subnet_base("", "10.0.0.0/8 dev vpn")
        leases = "0 x 10.42.0.12\n1 x 10.43.0.20\n0 x 10.43.0.255"
        self.assertIsNone(helper.parse_lease_ip(leases, 43))
        self.assertEqual(helper.parse_lease_ip(leases + "\n0 x 10.43.0.77", 43), "10.43.0.77")

    def test_cancel_during_start_and_join_before_restart(self) -> None:
        entered = threading.Event()
        cleanup = self.h.cleanup

        def blocked(*_args: object) -> None:
            entered.set()
            self.h._pause(30)

        with patch.object(self.h, "_do_start", blocked), patch.object(
                self.h, "cleanup", wraps=cleanup) as restore:
            for command in ("start", "restart", "stop"):
                entered.clear()
                self.h.handle({"cmd": command})
                if command != "stop":
                    self.assertTrue(entered.wait(3))
            self.assertEqual(restore.call_count, 2)
        self.assertFalse(any(e.get("state") == "RUNNING" for e in self.events))
        self.assertIsNone(self.h._worker)
        self.assertFalse(self.h.snapshot.taken)

    def test_iptables_failure_restores_and_reports_error(self) -> None:
        ok = self.h.runner.ok

        def inject(args: list[str]) -> bool:
            return False if "MASQUERADE" in args else ok(args)

        with patch.object(self.h.runner, "ok", inject):
            self.h.handle({"cmd": "start"})
            assert self.h._worker
            self.h._worker.join(timeout=2)
        self.assertEqual(self.h.state, "ERROR")
        cmds = [" ".join(cmd) for cmd in self.h.runner.recorded]
        self.assertIn("sysctl -w net.ipv4.ip_forward=0", cmds)
        self.assertIn("iptables -t nat -X IOS_TETHER_NAT", cmds)
        self.assertIn("systemctl start usbmuxd.service", cmds)
        self.assertLess(cmds.index("systemctl start usbmuxd.socket"),
                        cmds.index("systemctl start usbmuxd.service"))
        self.assertFalse(self.h.snapshot.taken)
        self.assertIsNone(self.h.iface)

    def test_rotated_gateway_and_root_argv(self) -> None:
        self.h._subnet_base = 45
        self.h.take_snapshot()
        self.h.snapshot.ip_forward = "1"
        self.h.snapshot.tailscale_allow_lan = None
        self.h.snapshot.lockdown_uid, self.h.snapshot.lockdown_gid = 42, 43
        with patch.object(self.h, "_spawn_child", return_value=None) as spawn:
            self.h._do_start("auto", True)
        usb, dns = spawn.call_args_list
        self.assertEqual(usb.kwargs["env"]["USBMUXD_DEFAULT_DEVICE_MODE"], "3")
        self.assertEqual(usb.args[0][1:4], ["-f", "-v", "-P"])
        self.assertNotIn("-U", usb.args[0])
        for arg in ("--user=root", "--port=0", "--bind-interfaces", "--except-interface=lo",
                    "--listen-address=10.45.0.1", "--dhcp-option=6,1.1.1.1,8.8.8.8",
                    "--dhcp-range=10.45.0.10,10.45.0.254,255.255.255.0,1h"):
            self.assertIn(arg, dns.args[0])
        self.h.cleanup()
        cmds = "\n".join(" ".join(c) for c in self.h.runner.recorded)
        for uplink in ("tailscale0", "wlp0s20f3"):
            self.assertIn(f"10.45.0.0/24 -o {uplink} -j MASQUERADE", cmds)
            self.assertIn(f"IOS_TETHER_MANGLE -o {uplink}", cmds)
        self.assertIn("ip addr del 10.45.0.1/24", cmds)
        self.assertIn("chown -R 42:43", cmds)
        self.assertNotIn("ip_forward=0", cmds)
        self.assertNotIn("tailscale set", cmds)
        self.assertIn("-I FORWARD 1 -j IOS_TETHER_FWD", cmds)

    def test_missing_nm(self) -> None:
        self.h.dry_run = False
        self.h.iface = "fake"
        with patch.object(shutil, "which", return_value=None):
            self.h._unmanage_interfaces()
        self.assertFalse(self.h._nm_conf_written)
        self.assertFalse(self.h.runner.recorded)

    def test_nm_only_restores_devices_it_changed(self) -> None:
        self.h.iface, self.h.aux = "data", "aux"
        # Exercise the file writes in a temporary directory. Runner stays fake.
        self.h.dry_run = False
        conf = self.root / "nm/conf.d/99-ios-tether.conf"
        with (patch.object(helper, "NM_CONF", conf),
              patch.object(shutil, "which", return_value="/usr/bin/nmcli"),
              patch.object(self.h.runner, "_fake_stdout",
                           side_effect=lambda args: "10 (không quản lý)" if args[-1] == "aux"
                           else "30 (disconnected)")):
            self.h._unmanage_interfaces()
            self.assertIn("unmanaged-devices=interface-name:data;interface-name:aux", conf.read_text())
            self.h.cleanup()
            self.assertFalse(conf.exists())
            self.h.cleanup()
        commands = [" ".join(cmd) for cmd in self.h.runner.recorded]
        self.assertEqual(commands, [
            "nmcli -g GENERAL.STATE device show data", "nmcli -g GENERAL.STATE device show aux",
            "nmcli general reload", "nmcli device set data managed no",
            "nmcli general reload", "nmcli device set data managed yes",
        ])

    def test_failed_socket_stop_does_not_unlink_live_socket(self) -> None:
        ok = self.h.runner.ok
        with (patch.object(self.h.runner, "ok",
                           side_effect=lambda args: args != ["systemctl", "stop", "usbmuxd.socket"]
                           and ok(args)),
              patch.object(self.h, "_remove_socket") as unlink,
              patch.object(self.h, "_monitor_loop"),
              patch.object(self.h, "_spawn_child") as spawn):
            self.h._run_session("auto", False)
        self.assertEqual(self.h.state, "ERROR")
        unlink.assert_not_called()
        spawn.assert_not_called()
        cmds = [" ".join(cmd) for cmd in self.h.runner.recorded]
        self.assertIn("systemctl unmask --runtime usbmuxd.service usbmuxd.socket", cmds)

    def test_absent_socket_still_restores_service(self) -> None:
        fake = self.h.runner._fake_stdout
        ok = self.h.runner.ok
        with (patch.object(self.h.runner, "_fake_stdout",
                           side_effect=lambda args: "inactive" if args[-1] == "usbmuxd.socket"
                           else fake(args)),
              patch.object(self.h.runner, "ok",
                           side_effect=lambda args: args != ["systemctl", "stop", "usbmuxd.socket"]
                           and ok(args))):
            self.h.take_snapshot()
            self.h._do_start("auto", False)
            self.h.cleanup()
        cmds = [" ".join(cmd) for cmd in self.h.runner.recorded]
        self.assertIn("systemctl start usbmuxd.service", cmds)
        self.assertNotIn("systemctl start usbmuxd.socket", cmds)

    def test_children_stream_and_exit(self) -> None:
        self.h.dry_run = False
        for name in ("dnsmasq", "usbmuxd"):
            proc = self.h._spawn_child([sys.executable, "-c",
                r'import os; os.write(1,b"libusb: debug spam\n\xc4"); os.write(1,b"\x90\nfailed\n")'],
                self.root / f"{name}.log")
            assert proc
            self.assertEqual(proc.wait(5), 0)
        self.h.cleanup()
        self.assertEqual([e["msg"] for e in self.events],
                         ["[dnsmasq] Đ", "[dnsmasq] failed", "[usbmuxd] Đ", "[usbmuxd] failed"])
        self.assertFalse(self.h._readers)

    def test_eof_both_pipes_and_invalid_command(self) -> None:
        with subprocess.Popen([sys.executable, APP / "helper.py", "--dry-run",
                               "--backend", self.root, "--runtime", self.root / "run"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            assert proc.stdin and proc.stdout
            proc.stdin.write(b'[]\n{"cmd":"start"}\n')
            proc.stdin.flush()
            self.assertTrue(any(b'"RUNNING"' in line for line in proc.stdout))
            proc.stdout.close()
            proc.stdin.close()
            self.assertEqual(proc.wait(5), 0)

    def test_no_fuse_copy_after_extraction_failure(self) -> None:
        client = app.HelperClient(queue.Queue(), dry_run=True)
        with patch.dict(os.environ, APPIMAGE=sys.executable, APPDIR="/missing",
                        HOME=str(self.root), XDG_RUNTIME_DIR=str(self.root)), \
             patch.object(client, "_stage_via_extract", side_effect=OSError("bad image")), \
             patch.object(client, "_stage_via_copy") as copy:
            with self.assertRaises(RuntimeError):
                client._stage()
            copy.assert_not_called()
        self.assertFalse(list(self.root.glob("ios-tether-*")))

    def test_eager_stage_close(self) -> None:
        client = app.HelperClient(queue.Queue(), dry_run=True)
        with patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.root)):
            client.stage_async()
            time.sleep(0.01)
            client.shutdown()
        self.assertFalse(list(self.root.glob("ios-tether-*")))
        self.assertIsNone(client._stage_thread)

    def test_prompt_after_three_seconds_and_late_detection(self) -> None:
        self.h.dry_run = False
        device = self.root / "phone"
        device.mkdir()
        authorized = device / "authorized"
        authorized.write_text("1")
        with (patch("helper.find_iphone_ifaces",
                    side_effect=[(None, None)] * 4 + [("usbData", "usbAux")]),
              patch("helper.time.monotonic", side_effect=[0, 2.99, 3.0, 3.5, 4.0]),
              patch.object(self.h, "_pause"),
              patch.object(self.h, "_find_apple_initial_device",
                           side_effect=[None, device]) as initial):
            self.h._wait_for_iphone()
        self.assertEqual(initial.call_count, 2)
        self.assertEqual(authorized.read_text(), "1")
        self.assertEqual(self.h.iface, "usbData")
        self.assertEqual(sum(e.get("event") == "replug" for e in self.events), 1)
        self.assertTrue(any("RÚT CÁP RA CẮM LẠI" in e.get("msg", "") for e in self.events))

    def test_cancel_while_waiting_for_usb(self) -> None:
        self.h.dry_run = False
        with (patch("helper.find_iphone_ifaces", return_value=(None, None)),
              patch.object(self.h, "_pause", side_effect=lambda _: self.h._cancel.set()),
              self.assertRaisesRegex(helper._StartAborted, "Đã hủy")):
            self.h._wait_for_iphone()
        self.assertIsNone(self.h.iface)
        self.assertFalse(self.h.runner.recorded)

    def test_unplug_clears_lease_and_stops_after_grace_period(self) -> None:
        self.h.dry_run = False
        self.h.iface = "missing-test"
        self.h.client_ip = "10.42.0.30"
        self.h.state = "RUNNING"
        with (patch.object(self.h._cancel, "wait", return_value=False) as pause,
              patch.object(Path, "exists", return_value=False),
              self.assertRaisesRegex(helper._StartAborted, "Mất kết nối USB")):
            self.h._monitor_loop()
        self.assertEqual(pause.call_count, 3)
        self.assertIsNone(self.h.client_ip)
        self.assertIsNone(self.events[-1]["client_ip"])

    def test_sanitized_staged_helper(self) -> None:
        if not os.environ.get("APPIMAGE"):
            self.skipTest("run verify.sh with a packaged image")
        client = app.HelperClient(queue.Queue(), dry_run=True)
        self.addCleanup(client.shutdown)
        with patch.dict(os.environ, APPDIR="/missing", XDG_RUNTIME_DIR=str(self.root)):
            stage = client._stage()
        self.assertEqual(stage.stat().st_mode & 0o777, 0o700)
        # Simulate pkexec's environment reset without granting any privilege.
        env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C"}
        for binary, option in [("usbmuxd", "--help"), ("dnsmasq", "--version")]:
            subprocess.run([stage / "backend/bin" / binary, option],
                           env=env, cwd="/", timeout=5, check=True, capture_output=True)
        with subprocess.Popen(client._helper_argv(stage), env=env, cwd="/",
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            assert proc.stdin and proc.stdout
            proc.stdin.write(b'{"cmd":"start"}\n')
            proc.stdin.flush()
            self.assertTrue(any(b'"client_ip": "10.42.0.26"' in line for line in proc.stdout))
            proc.stdin.close()
            self.assertEqual(proc.wait(10), 0)
        self.assertFalse(stage.exists())

    def test_stop_during_stage_never_spawns_helper(self) -> None:
        handlers: dict[int, object] = {}

        def install(sig: int, fn: object) -> None:
            handlers[sig] = fn

        def interrupt() -> None:
            stop = handlers[signal.SIGINT]
            assert callable(stop)
            stop(signal.SIGINT, None)

        with (patch("signal.signal", install),
              patch.object(app, "_cli_foreground", return_value=None),
              patch.object(app.HelperClient, "_stage", side_effect=interrupt),
              patch.object(app.HelperClient, "ensure_started") as launch):
            self.assertEqual(app.run_cli("auto", False, True), 0)
            launch.assert_not_called()
