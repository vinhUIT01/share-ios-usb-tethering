#!/usr/bin/env python3
"""GUI E2E (dry-run helper) under Xvfb: Start -> Restart x5 -> Kill -> close.

Run: xvfb-run -a python3 tests/test_gui_xvfb.py
Expects APPDIR env pointing at extracted AppImage (or dev tree).
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
app_dir = Path(os.environ.get("APPDIR", ROOT / "squashfs-root"))
sys.path.insert(0, str(app_dir / "usr" / "share" / "ios-tether"))
sys.path.insert(0, str(ROOT / "app"))

import app as gui  # noqa: E402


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

    app.on_start()
    pump(app, "RUNNING")
    # Wait for fake DHCP lease badge.
    deadline = time.monotonic() + 10
    while "10.42.0.26" not in app.badge_ip["text"] and time.monotonic() < deadline:
        app.update()
        time.sleep(0.05)
    assert "10.42.0.26" in app.badge_ip["text"], app.badge_ip["text"]
    assert app.btn_start.instate(["disabled"])
    print("GUI Start -> RUNNING + DHCP badge OK")

    for i in range(5):
        app.on_restart()
        pump(app, "RUNNING")
    print("GUI Restart x5 OK")

    # 50k log flood through the real widget path (sampled: 5000 widget lines
    # plus buffer-level 50k is covered in unit tests).
    for i in range(5000):
        app._log(f"flood {i}")
    app.update()
    assert len(app.log_buffer) == gui.MAX_LOG_LINES
    print("GUI log ring-buffer cap OK")

    app.on_kill()
    pump(app, "IDLE")
    print("GUI Kill -> IDLE OK")

    stage = app.helper_client.stage_dir
    app.on_close()
    assert stage is None or not stage.exists()
    print("GUI close + stage cleanup OK")
    print("GUI_XVFB_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
