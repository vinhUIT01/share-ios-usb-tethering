"""CLI authorization with private launchers and a simulated network."""
from __future__ import annotations

import os
import queue
import shutil
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))

import app  # noqa: E402


class Authorization(unittest.TestCase):
    def setUp(self) -> None:
        self.stage = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shutil.copyfile(APP / "helper.py", self.stage / "helper.py")
        self.record = self.stage / "launch"
        # Exercise real authorization selection, but always simulate the backend.
        self.enterContext(patch.dict(os.environ, PATH=str(self.stage), IOS_TETHER_HELPER_DRY_RUN="1"))
        self.enterContext(patch.object(app.HelperClient, "_stage", return_value=self.stage))
        self.enterContext(patch.object(app, "_cli_foreground", return_value=None))
        self.enterContext(patch("os.geteuid", return_value=1000))
        self.enterContext(patch("os.isatty", return_value=True))
        self.enterContext(patch("os.tcgetpgrp", return_value=os.getpgrp()))

    def launcher(self, name: str, action: str = 'exec "$@"') -> None:
        tool = self.stage / name
        tool.write_text(
            '#!/bin/sh\n'
            'echo "$0 $1" >> "$PATH/launch"\n'
            'if [ "$1" = "--" ]; then shift; fi\n'
            f'{action}\n'
        )
        tool.chmod(0o700)

    def cli(self, expected: int, *, dry_run: bool = False, cancel_prompt: bool = False) -> str:
        lines: list[str] = []
        handlers: dict[int, object] = {}
        stop_at, sig = ("Password:", signal.SIGTERM) if cancel_prompt else ("[state] RUNNING", signal.SIGINT)

        def install(sig: int, fn: object) -> None:
            handlers[sig] = fn

        def capture(text: str, **kwargs: object) -> None:
            lines.append(text)
            if text.startswith(stop_at):
                stop = handlers[sig]
                assert callable(stop)
                stop(sig, None)

        with patch("signal.signal", install), patch("app.print", capture, create=True):
            rc = app.run_cli("test0", False, dry_run)
        output = "\n".join(lines)
        self.assertEqual(rc, expected, output)
        self.assertNotIn("Errno", output)
        if expected == 0:
            self.assertIn(stop_at, output)
        return output

    def test_sudo_with_terminal(self) -> None:
        self.launcher("sudo")
        self.cli(0)
        self.assertEqual(self.record.read_text(), f"{self.stage}/sudo --\n")

    def test_prefer_pkexec_even_without_terminal(self) -> None:
        self.launcher("sudo")
        self.launcher("pkexec")
        with patch("os.isatty", return_value=False):
            self.cli(0)
        self.assertEqual(self.record.read_text(), f"{self.stage}/pkexec {sys.executable}\n")

    def test_root_and_dry_run_skip_launchers(self) -> None:
        for tool in (None, "sudo", "pkexec"):
            if tool:
                self.launcher(tool)
            with self.subTest(added=tool):
                self.cli(0, dry_run=True)
                with patch("os.geteuid", return_value=0), patch("os.isatty", return_value=False):
                    self.cli(0)
                self.assertFalse(self.record.exists())

    def test_missing_tools_or_terminal(self) -> None:
        output = self.cli(1)
        self.assertIn("Không tìm thấy", output)
        self.assertIn("sudo ./Share-iPhone-x86_64.AppImage --cli", output)
        self.launcher("sudo")
        with patch("os.isatty", return_value=False):
            self.assertIn("sudo ./Share-iPhone-x86_64.AppImage --cli", self.cli(1))
        with patch("os.tcgetpgrp", return_value=os.getpgrp() + 1):
            self.assertIn("terminal", self.cli(1))
        self.assertFalse(self.record.exists())

    def test_gui_never_falls_back_to_terminal(self) -> None:
        self.launcher("sudo")
        client = app.HelperClient(queue.Queue(), gui=True)
        with self.assertRaisesRegex(app.AuthorizationError, "pkexec"):
            client._helper_argv(self.stage)
        self.launcher("pkexec")
        self.assertEqual(client._helper_argv(self.stage)[0], str(self.stage / "pkexec"))

    def test_cancel_does_not_retry(self) -> None:
        self.launcher("sudo", "exit 1")
        output = self.cli(1)
        self.assertIn("rc=1", output)
        self.assertIn("qua sudo", output)
        self.launcher("pkexec", "exit 126")
        output = self.cli(1)
        self.assertIn("rc=126", output)
        self.assertIn("Đã hủy xác thực qua pkexec", output)
        self.assertEqual(len(self.record.read_text().splitlines()), 2)

    def test_pkexec_denied_without_tty(self) -> None:
        self.launcher("pkexec", "exit 127")
        self.launcher("sudo")
        with patch("os.tcgetpgrp", side_effect=OSError):
            output = self.cli(1)
        self.assertIn("qua pkexec", output)
        self.assertIn(app.SUDO_COMMAND, output)
        self.assertEqual(len(self.record.read_text().splitlines()), 1)

    def test_stop_during_sudo_prompt_never_queues_start(self) -> None:
        # Only inspect the pipe once SIGTERM arrives. Bound the wait even on failure.
        self.launcher("sudo", """
            trap '/bin/cat > "$PATH/commands"; exit 0' TERM
            echo "Password:"
            for i in 1 2 3 4 5 6 7 8 9 10; do /bin/sleep 0.5; done
        """)
        started = time.monotonic()
        self.cli(0, cancel_prompt=True)
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual((self.stage / "commands").read_text(), "")

    def test_launcher_disappears_before_exec(self) -> None:
        self.launcher("sudo")
        with patch("subprocess.Popen", side_effect=FileNotFoundError(2, "gone")):
            self.assertIn("sudo ./Share-iPhone-x86_64.AppImage --cli", self.cli(1))
