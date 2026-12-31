"""Exercise a real GNU screen server and the bytes sent to a UTF-8 terminal."""
import os
import pty
import select
import signal
import subprocess
import tempfile
import time
from pathlib import Path

APP = Path(os.environ["APPIMAGE"])


def clean(root: Path) -> None:
    # uruntime's extraction supervisor cleans asynchronously. Its zero-byte
    # coordination lock persists by design, even with reuse disabled.
    deadline = time.monotonic() + 15
    while any(p.is_dir() for p in root.iterdir()) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not [p for p in root.iterdir() if p.is_dir()], list(root.iterdir())

SUCCESS = "THÀNH CÔNG: iPhone nhận IP 10.42.0.26".encode()


def headless_smoke() -> None:
    env = dict(os.environ, IOS_TETHER_DRY_RUN="1", IOS_TETHER_HELPER_DRY_RUN="1")
    for key in ("DISPLAY", "WAYLAND_DISPLAY", "APPDIR", "APPIMAGE"):
        env.pop(key, None)

    def check(args: list[str], rc: int, expected: str) -> None:
        result = subprocess.run([str(APP), *args], env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, encoding="utf-8", timeout=20)
        output = result.stdout + result.stderr
        assert result.returncode == rc and expected in output, (args, result.returncode, output)
        assert "Traceback" not in output, output

    check(["--help"], 0, "--cli")
    check([], 1, "--cli")
    check(["--cli", "--uplink"], 2, "--uplink")
    check(["--cli", "--uplink", "lo"], 1, "Uplink không hợp lệ")
    if os.geteuid() != 0:
        with tempfile.TemporaryDirectory() as tmp:
            env.update(PATH=tmp, IOS_TETHER_DRY_RUN="0")
            check(["--cli"], 1, "Không tìm thấy pkexec hoặc sudo")
            (Path(tmp) / "sudo").symlink_to("/bin/false")
            check(["--cli"], 1, "sudo cần terminal")
    print("Headless AppImage help and errors OK")


def run(locale: str | None, *, sudo_prompt: bool = False) -> None:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("LC_") and k not in ("DISPLAY", "LANG", "LANGUAGE", "STY")}
    if locale:
        env["LANG"] = locale
    env.update(TERM="xterm-256color", IOS_TETHER_DRY_RUN="1",
               PYTHONUTF8="0", PYTHONCOERCECLOCALE="0")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        env.update(SCREENDIR=tmp, XDG_RUNTIME_DIR=tmp, REUSE_CHECK_DELAY="0", TMPDIR=tmp)
        env.pop("APPDIR", None)
        env.pop("APPIMAGE", None)
        if Path("/dev/fuse").exists():
            env["APPIMAGE_EXTRACT_AND_RUN"] = "1"
        log = root / "bytes"
        command = [str(APP), "--cli", "--no-tailscale"]
        if sudo_prompt:
            # Exercise the real launcher selection. Only a local stub is on PATH.
            # It must be able to prompt on /dev/tty while stdin carries JSON.
            sudo = root / "sudo"
            sudo.write_text("""#!/bin/sh
set -eu
test "$1" = --
shift
test -p /dev/stdin
printf 'confirm on tty> ' >/dev/tty
read -r reply </dev/tty
test "$reply" = ok
exec "$@" --dry-run
""")
            sudo.chmod(0o700)
            command = ["/usr/bin/env", f"PATH={root}", "IOS_TETHER_DRY_RUN=0",
                       "IOS_TETHER_HELPER_DRY_RUN=1", *command]
        # A private socket directory isolates the session and ignores user settings.
        server = subprocess.Popen([
            "screen", "-U", "-c", "/dev/null", "-DmS", "tether",
            "-L", "-Logfile", str(log), *command,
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
            confirmed = False
            try:
                while SUCCESS not in data and time.monotonic() < deadline:
                    if select.select([fd], [], [], 0.2)[0]:
                        data.extend(os.read(fd, 8192))
                        if sudo_prompt and not confirmed and b"confirm on tty>" in data:
                            os.write(fd, b"ok\r")
                            confirmed = True
                assert confirmed == sudo_prompt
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
            clean(root)
            print(f"screen -U LANG={locale!r} sudo_prompt={sudo_prompt}: "
                  f"UTF-8 OK, raw={len(raw)}, display={len(data)}")
        finally:
            if server.poll() is None:
                subprocess.run(["screen", "-S", "tether", "-X", "quit"], env=env, check=False)
                server.wait(timeout=10)


if __name__ == "__main__":
    headless_smoke()
    for lang in ("C.UTF-8", "C", None):
        run(lang)
    if os.geteuid() != 0:
        run("C", sudo_prompt=True)
    # Also exercise the foreground CLI without a multiplexer.
    for ascii_only in (True, False):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, IOS_TETHER_DRY_RUN="1", XDG_RUNTIME_DIR=tmp,
                       LC_ALL="C", PYTHONIOENCODING="ascii", PYTHONUTF8="0")
            for key in ("DISPLAY", "APPDIR", "APPIMAGE"):
                env.pop(key, None)
            env.update(APPIMAGE_EXTRACT_AND_RUN="1", TMPDIR=tmp, REUSE_CHECK_DELAY="0")
            args = [str(APP), "--cli", "--uplink", "test0", "--no-tailscale"]
            if ascii_only:
                args.append("--ascii")
            with subprocess.Popen(args, env=env, stdout=subprocess.PIPE) as proc:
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
            clean(Path(tmp))
            print(f"Foreground CLI SIGTERM OK, ascii={ascii_only}")
