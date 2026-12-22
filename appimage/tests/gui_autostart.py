#!/usr/bin/env python3
"""Launch GUI (dry-run), auto Start, print helper pid, then mainloop.

Used by the kill -9 scenario: parent kills this process and checks the
helper exits via EOF watchdog with no orphan left.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
app_dir = Path(os.environ.get("APPDIR", ROOT / "squashfs-root"))
sys.path.insert(0, str(app_dir / "usr" / "share" / "ios-tether"))
sys.path.append(str(ROOT / "app"))

import window as gui  # noqa: E402


def main() -> int:
    app = gui.App(dry_run=True)
    app.on_start()

    def announce() -> None:
        proc = app.helper_client.proc
        if app.app_state == "RUNNING" and proc is not None:
            print(f"READY helper_pid={proc.pid} stage={app.helper_client.stage_dir}", flush=True)
        else:
            app.after(200, announce)

    app.after(200, announce)
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
