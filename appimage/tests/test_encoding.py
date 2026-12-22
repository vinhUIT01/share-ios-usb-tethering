import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))

import app  # noqa: E402
import helper  # noqa: E402


class TestEncoding(unittest.TestCase):
    def test_ascii_vietnamese(self) -> None:
        self.assertEqual(app._ascii_text("Đang dừng, dọn dẹp..."), "Dang dung, don dep...")
        self.assertEqual(app._ascii_text("THÀNH CÔNG → cắm"), "THANH CONG -> cam")

    def test_child_invalid_bytes(self) -> None:
        result = helper.Runner().run([sys.executable, "-c",
                                      r"import os; os.write(1, b'\xff\xc4\x90')"])
        self.assertEqual(result.stdout, "\ufffdĐ")

    def test_c_locale_helper_wire_and_help(self) -> None:
        env = dict(os.environ, LC_ALL="C", PYTHONUTF8="0",
                   PYTHONCOERCECLOCALE="0", PYTHONIOENCODING="ascii")
        env.pop("DISPLAY", None)
        usage = subprocess.check_output([sys.executable, APP / "app.py", "--help"], env=env)
        self.assertIn("mặc định", usage.decode())
        with tempfile.TemporaryDirectory() as tmp:
            cmd = [sys.executable, str(APP / "helper.py"), "--dry-run",
                   "--backend", tmp, "--runtime", tmp]
            wire = '{"cmd":"cắm lại"}\n{"cmd":"quit"}\n'.encode()
            raw = subprocess.check_output(cmd, input=wire, env=env, timeout=10)
            events = [json.loads(line) for line in raw.decode().splitlines()]
            self.assertTrue(any("cắm lại" in event.get("msg", "") for event in events))
