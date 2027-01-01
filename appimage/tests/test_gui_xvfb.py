#!/usr/bin/env python3
"""GUI E2E (dry-run helper) under Xvfb: 20 cycles plus a 50k log flood.

Run: xvfb-run -a python3 tests/test_gui_xvfb.py
Expects APPDIR env pointing at extracted AppImage (or dev tree).
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
app_dir = Path(os.environ.get("APPDIR", ROOT / "squashfs-root"))
sys.path.insert(0, str(app_dir / "usr" / "share" / "ios-tether"))
sys.path.append(str(ROOT / "app"))

import window as gui  # noqa: E402
from app import MAX_LOG_LINES, AuthorizationError  # noqa: E402


def pump(app: gui.App, want: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.update()
        if app.app_state == want:
            return
        time.sleep(0.05)
    raise AssertionError(f"GUI never reached {want}, state={app.app_state}, log={app.log_buffer.text()}")


def main() -> int:
    if not os.environ.get("DISPLAY"):
        print("SKIP: no DISPLAY (run under xvfb-run)")
        return 0
    os.environ.setdefault("IOS_TETHER_DRY_RUN", "1")
    app = gui.App(dry_run=True)
    app.update()
    assert not app.btn_start.instate(["disabled"])
    assert app.btn_kill.instate(["disabled"])

    with patch.object(app.helper_client, "ensure_started", side_effect=AuthorizationError("Thiếu pkexec.")):
        app.btn_start.invoke()
        pump(app, "ERROR")
        assert "pkexec" in app.hint["text"] and "sudo" in app.hint["text"]
        assert not app.btn_start.instate(["disabled"])
        assert app.helper_client.proc is None
    print("GUI missing pkexec guidance + retry enabled OK")

    with tempfile.TemporaryDirectory() as tmp:
        launcher = Path(tmp) / "pkexec"
        launcher.write_text("#!/bin/sh\nexit 126\n")
        launcher.chmod(0o700)
        with patch.object(app.helper_client, "_helper_argv", return_value=[str(launcher)]):
            app.btn_start.invoke()
            pump(app, "ERROR")
            assert "Đã hủy xác thực qua pkexec" in app.hint["text"]
            assert not app.btn_start.instate(["disabled"])
        # A launcher waiting for authorization must never receive Start.
        launcher.write_text('#!/bin/sh\nread -r cmd\necho "$cmd" > "$0.received"\nexit 126\n')
        with patch.object(app.helper_client, "_helper_argv", return_value=[str(launcher)]):
            app.btn_start.invoke()
            app.btn_kill.invoke()
            pump(app, "ERROR")
            assert (Path(tmp) / "pkexec.received").read_text().strip() == '{"cmd": "stop"}'
    print("GUI cancelled pkexec + Kill before authorization + retry enabled OK")

    assert not app.log_text.winfo_ismapped()
    assert app.uplink_var.get() == "Auto"
    app.tailscale_var.set(False)
    app.tailscale_toggle.invoke()
    assert app.tailscale_var.get()
    app.uplink_box.event_generate("<Button-1>", x=4, y=4)
    app.update()
    dropdown = app.tk.call("ttk::combobox::PopdownWindow", app.uplink_box)
    assert app.tk.call("winfo", "ismapped", dropdown)
    app.tk.call("ttk::combobox::Unpost", app.uplink_box)
    app.update()
    app.uplink_var.set("test0")
    app.btn_start.invoke()
    assert app.btn_start.instate(["disabled"])
    app._handle_event({"event": "replug"})
    assert "reconnect" in app.hint["text"]
    pump(app, "RUNNING")
    deadline = time.monotonic() + 10
    while "10.42.0.26" not in app.badge_ip["text"] and time.monotonic() < deadline:
        app.update()
        time.sleep(0.05)
    assert "10.42.0.26" in app.badge_ip["text"], app.badge_ip["text"]
    assert app.badge_uplink["text"] == "test0 + Tailscale"
    assert app.btn_start.instate(["disabled"])
    print("GUI Start -> RUNNING + DHCP badge OK")

    def rss() -> int:
        return next(int(line.split()[1]) for line in Path("/proc/self/status").read_text().splitlines()
                    if line.startswith("VmRSS:"))

    proc = app.helper_client.proc
    assert proc
    before = (0, 0, 0)
    for cycle in range(1, 21):
        if cycle != 1:
            app.btn_start.invoke()
            pump(app, "RUNNING")
        app.btn_restart.invoke()
        assert app.app_state == "STARTING"
        pump(app, "RUNNING")
        app.btn_kill.invoke()
        pump(app, "IDLE")
        assert app.badge_ip["text"] == "—"
        assert app.helper_client.proc is proc and proc.poll() is None
        current = (rss(), len(os.listdir("/proc/self/fd")), len(os.listdir("/proc/self/task")))
        if cycle == 5:
            before = current
    assert current[0] - before[0] < 3072, (before, current)
    assert all(abs(x - y) <= 1 for x, y in zip(before[1:], current[1:]))
    print(f"GUI 20 cycles RSS KiB, FD, threads {before} -> {current}")

    app.btn_debug.invoke()
    app.update()
    assert app.log_text.winfo_ismapped() and not app.btn_start.winfo_ismapped()
    assert app.log_text.cget("font") == "TkFixedFont"
    assert "THÀNH CÔNG" in app.log_text.get("1.0", "end-1c")
    flood_rss = 0
    for batch in range(50):
        for i in range(1000):
            app._log(f"flood {batch * 1000 + i} " + "x" * 80)
        app._render_log()
        app.update()
        if batch == 9:
            flood_rss = rss()
    assert rss() - flood_rss < 3072, (flood_rss, rss())
    app._log("[usbmuxd] Đã kết nối\n[dnsmasq] DHCPACK")
    app._render_log()
    app.update()
    text = app.log_text.get("1.0", "end-1c")
    assert len(app.log_buffer) == len(text.splitlines()) == MAX_LOG_LINES
    assert "flood 49999" in text and "flood 0 " not in text
    assert app.log_text.yview()[1] > 0.99
    app.btn_copy.invoke()
    assert app.clipboard_get() == text == app.log_buffer.text()
    app.autoscroll.set(False)
    app.log_text.yview_moveto(0)
    app._log("test pause")
    app._render_log()
    assert app.log_text.yview()[0] < 0.01
    app.focus_force()
    app.update()
    app.event_generate("<Escape>")
    app.update()
    assert app.btn_start.winfo_ismapped() and not app.log_text.winfo_ismapped()
    print(f"GUI 50k flood RSS KiB {flood_rss} -> {rss()}, cap, copy, autoscroll OK")

    app.btn_start.invoke()
    pump(app, "RUNNING")
    stage = app.helper_client.stage_dir
    app.on_close()
    assert proc.poll() == 0
    assert stage is None or not stage.exists()
    print("GUI close + stage cleanup OK")
    print("GUI_XVFB_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
