"""Exercise a real GNU screen server and the bytes sent to a UTF-8 terminal."""
import os
import pty
import select
import signal
import subprocess
import tempfile
import time
from pathlib import Path

APP = Path(os.environ["APPDIR"]) / "AppRun"
SUCCESS = "THÀNH CÔNG: iPhone nhận IP 10.42.0.26".encode()


def run(locale: str | None) -> None:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("LC_") and k not in ("DISPLAY", "LANG", "LANGUAGE", "STY")}
    if locale:
        env["LANG"] = locale
    env.update(TERM="xterm-256color", IOS_TETHER_DRY_RUN="1",
               PYTHONUTF8="0", PYTHONCOERCECLOCALE="0")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        env.update(SCREENDIR=tmp, XDG_RUNTIME_DIR=tmp)
        log = root / "bytes"
        # A private socket directory isolates the session and ignores user settings.
        server = subprocess.Popen([
            "screen", "-U", "-c", "/dev/null", "-DmS", "tether",
            "-L", "-Logfile", str(log), str(APP), "--cli", "--no-tailscale",
        ], env=env)
        try:
            deadline = time.monotonic() + 20
            while not any(root.glob("*.tether")):
                assert server.poll() is None and time.monotonic() < deadline
                time.sleep(0.05)
            # Attach via a controlling PTY. A logfile alone misses decoding errors
            # inside screen, and a detached hardcopy can truncate wide characters.
            pid, fd = pty.fork()
            if pid == 0:
                os.execvpe("screen", ["screen", "-U", "-r", "tether"], env)
            data = bytearray()
            try:
                while SUCCESS not in data and time.monotonic() < deadline:
                    if select.select([fd], [], [], 0.2)[0]:
                        data.extend(os.read(fd, 8192))
                assert SUCCESS in data, bytes(data[-600:])
                os.write(fd, b"\x03")
                assert server.wait(timeout=20) == 0
            finally:
                os.close(fd)
                os.waitpid(pid, 0)
            raw = log.read_bytes()
            for sample in (SUCCESS, "Đang dừng, dọn dẹp...".encode()):
                assert sample in raw, raw[-600:]
            for stream in (raw, data):
                assert "\ufffd" not in stream.decode("utf-8")
            assert not list(root.glob("ios-tether-*"))
            print(f"screen -U LANG={locale!r}: UTF-8 OK, raw={len(raw)}, display={len(data)}")
        finally:
            if server.poll() is None:
                subprocess.run(["screen", "-S", "tether", "-X", "quit"], env=env, check=False)
                server.wait(timeout=10)


if __name__ == "__main__":
    for lang in ("C.UTF-8", "C", None):
        run(lang)
    # Also exercise the foreground CLI without a multiplexer.
    for ascii_only in (True, False):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, IOS_TETHER_DRY_RUN="1", XDG_RUNTIME_DIR=tmp,
                       LC_ALL="C", PYTHONIOENCODING="ascii", PYTHONUTF8="0")
            env.pop("DISPLAY", None)
            args = [APP, "--cli", "--uplink", "test0", "--no-tailscale"]
            if ascii_only:
                args.append("--ascii")
            with subprocess.Popen(args,
                                  env=env, stdout=subprocess.PIPE) as proc:
                try:
                    assert proc.stdout
                    target = b"THANH CONG: iPhone nhan IP" if ascii_only else SUCCESS
                    output = bytearray()
                    for line in proc.stdout:
                        output.extend(line)
                        if target in line:
                            break
                    assert target in output and b"uplink=test0" in output, bytes(output)
                    proc.send_signal(signal.SIGTERM)
                    assert proc.wait(15) == 0
                    output.extend(proc.stdout.read())
                    output.decode("ascii" if ascii_only else "utf-8")
                finally:
                    if proc.poll() is None:
                        proc.terminate()
            assert not list(Path(tmp).glob("ios-tether-*"))
            print(f"Foreground CLI SIGTERM OK, ascii={ascii_only}")
