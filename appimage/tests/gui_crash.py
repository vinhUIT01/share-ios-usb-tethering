"""Adopt the helper after SIGKILL so a non-reaping container init is harmless."""
import ctypes
import os
import re
import subprocess
import sys
import time
from pathlib import Path

if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0):  # PR_SET_CHILD_SUBREAPER
    raise OSError("Cannot supervise helper")
with subprocess.Popen([sys.executable, Path(__file__).with_name("gui_autostart.py")],
                      stdout=subprocess.PIPE, encoding="utf-8") as gui:
    try:
        assert gui.stdout
        match = re.fullmatch(r"READY helper_pid=(\d+) stage=(.+)", gui.stdout.readline().strip())
        assert match
        pid, stage = int(match[1]), Path(match[2])
    finally:
        gui.kill()
        gui.wait()
    for _ in range(150):
        child, status = os.waitpid(pid, os.WNOHANG)
        if child:
            assert os.waitstatus_to_exitcode(status) == 0
            break
        time.sleep(0.1)
    else:
        raise AssertionError("helper outlived the EOF deadline")
    assert not stage.exists()
print("GUI SIGKILL, helper EOF exit and stage removal OK")
