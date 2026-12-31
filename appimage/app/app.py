#!/usr/bin/env python3
"""Share iPhone — foreground CLI and unprivileged helper client.

The desktop starts staging eagerly. The CLI stages the backend (bundled
usbmuxd/dnsmasq/libs + Python + root helper) into a 0700 dir under
$XDG_RUNTIME_DIR (root cannot read the AppImage FUSE mount), then spawns
one helper (pkexec, sudo in a terminal, or direct as root). Start/Restart/Kill
reuse the same JSON-lines connection, so the password is asked only once.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any

MAX_LOG_LINES = 2000
STATES = ("IDLE", "STARTING", "RUNNING", "STOPPING", "ERROR")


def app_root() -> Path:
    """AppDir root when packaged, repo appimage/ dir in dev."""
    env = os.environ.get("APPDIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent


def backend_dir() -> Path:
    env = os.environ.get("IOS_TETHER_BACKEND")
    if env:
        return Path(env)
    root = app_root()
    for cand in (root / "usr" / "backend", root / "backend", root / "stage" / "usr"):
        if (cand / "bin" / "usbmuxd").exists() or (cand / "sbin" / "usbmuxd").exists():
            return cand
    return root / "usr" / "backend"


def python_dir() -> Path | None:
    root = app_root()
    for cand in (root / "usr" / "python", root / "python"):
        if (cand / "bin" / "python3").exists():
            return cand
    return None


def list_uplinks(sysfs_net: Path = Path("/sys/class/net")) -> list[str]:
    from helper import find_iphone_ifaces

    excluded = {"lo", "tailscale0", *find_iphone_ifaces(sysfs_net)}
    names: list[str] = []
    try:
        entries = sorted(p.name for p in sysfs_net.iterdir())
    except OSError:
        return names
    for name in entries:
        if name in excluded:
            continue
        names.append(name)
    return names


class LogBuffer:
    """Ring buffer capped at MAX_LOG_LINES (Neon: no unbounded RAM growth)."""

    def __init__(self, maxlen: int = MAX_LOG_LINES) -> None:
        self._lines: collections.deque[str] = collections.deque(maxlen=maxlen)

    def append(self, line: str) -> None:
        self._lines.extend(line.splitlines())

    def text(self) -> str:
        return "\n".join(self._lines)

    def __len__(self) -> int:
        return len(self._lines)


SUDO_COMMAND = "sudo ./Share-iPhone-x86_64.AppImage --cli"


class AuthorizationError(RuntimeError):
    """The client could not launch a privilege tool."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"{reason} Hãy chạy lại trong terminal: {SUDO_COMMAND}")


def _has_foreground_tty() -> bool:
    # Background jobs can be suspended by SIGTTIN during a password prompt.
    try:
        return os.isatty(0) and os.tcgetpgrp(0) == os.getpgrp()
    except OSError:
        return False


class HelperClient:
    """Owns the staged backend dir + helper subprocess."""

    def __init__(self, events: queue.Queue[dict[str, Any]], dry_run: bool = False,
                 *, gui: bool = False) -> None:
        self.gui = gui
        self.events = events
        self.dry_run = dry_run
        self.proc: subprocess.Popen[str] | None = None
        self.stage_dir: Path | None = None
        self._reader: threading.Thread | None = None
        self._stage_lock = threading.Lock()
        self._closed = threading.Event()
        self._stage_thread: threading.Thread | None = None

    # -- staging ---------------------------------------------------------
    @property
    def staging(self) -> bool:
        return self._stage_thread is not None and self._stage_thread.is_alive()

    def stage_async(self) -> None:
        """Stage eagerly at GUI open, while the AppImage mount is fresh.

        Live bug 2026-12-12: copying backend from the FUSE mount at Start
        time failed with Errno 103 (ECONNABORTED). Staging now primarily
        extracts straight from the $APPIMAGE file (no FUSE reads at all),
        and starts immediately instead of waiting for Start.
        """
        if self.staging or self.stage_dir is not None or self._closed.is_set():
            return

        def _run() -> None:
            try:
                self._stage()
                self.events.put({"event": "log", "msg": "Backend đã stage xong, sẵn sàng Start."})
            except (OSError, RuntimeError) as exc:
                self.events.put({"event": "log", "msg": f"Stage backend lỗi: {exc}"})

        self._stage_thread = threading.Thread(target=_run, daemon=True)
        self._stage_thread.start()

    def _stage(self) -> Path:
        with self._stage_lock:
            if self._closed.is_set():
                raise RuntimeError("Ứng dụng đã đóng.")
            if self.stage_dir is not None:
                if (self.stage_dir / "helper.py").is_file():
                    return self.stage_dir
                # A helper which lost its client may have removed the stage.
                self.stage_dir = None
            errors: list[str] = []
            appdir = os.environ.get("APPDIR", "")
            if appdir:
                errors.append(f"APPDIR={appdir} exists={Path(appdir).exists()}")
            parents: list[Path | None] = [None]
            runtime = os.environ.get("XDG_RUNTIME_DIR")
            if runtime:
                parents.insert(0, Path(runtime))
            cache = Path.home() / ".cache" / "ios-tether"
            parents.append(cache)
            seen: set[str] = set()
            for parent in parents:
                key = str(parent)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    if parent is not None:
                        parent.mkdir(parents=True, exist_ok=True)
                    stage = Path(tempfile.mkdtemp(
                        prefix=f"ios-tether-{os.getpid()}-",
                        dir=str(parent) if parent is not None else None,
                    ))
                except OSError as exc:
                    errors.append(f"tạo stage dir ở {parent} lỗi: {exc}")
                    continue
                try:
                    stage.chmod(0o700)
                    (stage / "run").mkdir(mode=0o700)
                except OSError as exc:
                    errors.append(str(exc))
                    shutil.rmtree(stage, ignore_errors=True)
                    continue
                appimage = os.environ.get("APPIMAGE")
                if appimage and Path(appimage).is_file() and os.access(appimage, os.X_OK):
                    try:
                        self._stage_via_extract(Path(appimage), stage)
                        self._verify_stage(stage)
                        self.stage_dir = stage
                        return stage
                    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                        errors.append(f"extract từ AppImage lỗi: {exc}")
                        shutil.rmtree(stage, ignore_errors=True)
                        continue  # Never fall through to a read from a live FUSE mount.
                elif appimage:
                    errors.append(f"APPIMAGE không dùng được (thiếu file/+x): {appimage}")
                    if appdir:
                        shutil.rmtree(stage, ignore_errors=True)
                        continue
                try:
                    self._stage_via_copy(stage)
                    self._verify_stage(stage)
                    self.stage_dir = stage
                    return stage
                except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                    errors.append(f"copy từ AppDir lỗi: {exc}")
                    shutil.rmtree(stage, ignore_errors=True)
            raise RuntimeError("; ".join(errors))

    def _stage_via_extract(self, appimage: Path, stage: Path) -> None:
        """Extract backend+python+helper straight from the AppImage file.

        Bypasses the FUSE mount entirely (the Errno 103 source). One
        pattern per invocation: the runtime rejects multiple patterns.
        """
        work = stage / "extract"
        work.mkdir()
        env = {
            k: v for k, v in os.environ.items()
            if k not in ("APPDIR", "APPIMAGE", "APPIMAGE_EXTRACT_AND_RUN",
                         "LD_LIBRARY_PATH", "LD_PRELOAD")
            and not k.startswith("PYTHON")
        }
        for pattern in ("usr/backend/**", "usr/python/**", "usr/share/ios-tether/**"):
            if self._closed.is_set():
                raise RuntimeError("Ứng dụng đã đóng.")
            proc = subprocess.run(
                [str(appimage), "--appimage-extract", pattern],
                cwd=work, env=env, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, encoding="utf-8", errors="replace", timeout=120, check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"--appimage-extract {pattern} rc={proc.returncode}: "
                    f"{(proc.stderr or '').strip()[:200]}"
                )
        root = work / "AppDir" / "usr"
        os.rename(root / "backend", stage / "backend")
        os.rename(root / "python", stage / "python")
        os.rename(root / "share" / "ios-tether" / "helper.py", stage / "helper.py")
        shutil.rmtree(work, ignore_errors=True)

    def _stage_via_copy(self, stage: Path) -> None:
        src_backend = backend_dir()
        dst_backend = stage / "backend"
        (dst_backend / "bin").mkdir(parents=True)
        (dst_backend / "lib").mkdir(parents=True)
        for name in ("usbmuxd", "dnsmasq"):
            for cand in (src_backend / "bin" / name, src_backend / "sbin" / name):
                if cand.exists():
                    dest = dst_backend / "bin" / name
                    if cand.is_symlink():
                        dest.symlink_to(os.readlink(cand))
                    else:
                        self._copy_file(cand, dest)
                    break
        src_lib = src_backend / "lib"
        if src_lib.is_dir():
            for lib in src_lib.iterdir():
                if ".so" in lib.name:
                    target = dst_backend / "lib" / lib.name
                    if lib.is_symlink():
                        target.symlink_to(os.readlink(lib))
                    elif lib.is_file():
                        self._copy_file(lib, target)
        helper_src = Path(__file__).resolve().parent / "helper.py"
        self._copy_file(helper_src, stage / "helper.py")
        py = python_dir()
        if py is not None:
            self._copy_tree(py, stage / "python")

    @staticmethod
    def _copy_file(src: Path, dst: Path) -> None:
        """copyfile+copymode with retries; copy2 metadata can fail on FUSE."""
        last: OSError | None = None
        for attempt in range(3):
            try:
                # Chunked read/write, not copyfile/sendfile (Neon: sendfile
                # on a dying FUSE mount is part of the Errno 103 picture).
                with src.open("rb") as fin, dst.open("wb") as fout:
                    shutil.copyfileobj(fin, fout, length=1024 * 256)
                shutil.copymode(src, dst)
                if dst.stat().st_size != src.stat().st_size:
                    raise OSError(f"copy size mismatch: {src} -> {dst}")
                return
            except OSError as exc:
                last = exc
                if exc.errno in (103, 107):  # ECONNABORTED/ENOTCONN: mount dead
                    raise
                if attempt < 2:
                    time.sleep(0.3 * (attempt + 1))
        assert last is not None
        raise last

    def _copy_tree(self, src: Path, dst: Path) -> None:
        dst.mkdir(parents=True, exist_ok=True)
        for entry in src.iterdir():
            target = dst / entry.name
            if entry.is_symlink():
                target.symlink_to(os.readlink(entry))
            elif entry.is_dir():
                self._copy_tree(entry, target)
            elif entry.is_file():
                self._copy_file(entry, target)

    @staticmethod
    def _verify_stage(stage: Path) -> None:
        for rel in ("backend/bin/usbmuxd", "backend/bin/dnsmasq", "helper.py"):
            target = stage / rel
            if not target.is_file() or target.stat().st_size == 0:
                raise RuntimeError(f"stage thiếu file: {rel}")
        for rel in ("backend/bin/usbmuxd", "backend/bin/dnsmasq"):
            if not os.access(stage / rel, os.X_OK):
                raise RuntimeError(f"stage file không executable: {rel}")
        for base in (stage / "backend", stage / "python"):
            if not base.is_dir():
                continue
            for path in base.rglob("*"):
                if path.is_symlink() and not path.exists():
                    raise RuntimeError(f"stage có broken symlink: {path}")
        # Exec smoke: catches noexec $XDG_RUNTIME_DIR before pkexec does.
        for argv in (
            [str(stage / "backend/bin/usbmuxd"), "--help"],
            [str(stage / "backend/bin/dnsmasq"), "--version"],
        ):
            proc = subprocess.run(
                argv, capture_output=True, encoding="utf-8", errors="replace", timeout=30, check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"stage exec smoke fail {argv[0]} rc={proc.returncode}: "
                    f"{(proc.stderr or proc.stdout).strip()[:200]}"
                )
        py = stage / "python/bin/python3"
        if py.exists():
            proc = subprocess.run(
                [str(py), "--version"], capture_output=True, encoding="utf-8", errors="replace",
                timeout=30, check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"stage python exec fail rc={proc.returncode}")

    def _helper_argv(self, stage: Path) -> list[str]:
        py = stage / "python" / "bin" / "python3"
        interpreter = str(py) if py.exists() else sys.executable
        argv = [
            interpreter,
            str(stage / "helper.py"),
            "--backend", str(stage / "backend"),
            "--runtime", str(stage / "run"),
        ]
        if self.dry_run:
            argv.append("--dry-run")
            return argv
        if os.geteuid() == 0:
            return argv
        if pkexec := shutil.which("pkexec"):
            return [pkexec, *argv]
        if self.gui:
            raise AuthorizationError("Không tìm thấy pkexec. Hãy cài pkexec để dùng giao diện.")
        sudo = shutil.which("sudo")
        if not sudo:
            raise AuthorizationError("Không tìm thấy pkexec hoặc sudo. Hãy cài sudo.")
        if not _has_foreground_tty():
            raise AuthorizationError("Không có pkexec và sudo cần terminal để xác thực.")
        # sudo reads its password from /dev/tty. stdin belongs to the JSON protocol.
        return [sudo, "--", *argv]

    # -- lifecycle ---------------------------------------------------------
    def ensure_started(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            return
        if self.proc is not None:
            self._close_pipes(self.proc)
        stage = self._stage()
        argv = self._helper_argv(stage)
        self.events.put({"event": "log", "msg": f"Khởi động helper: {' '.join(argv[:2])} ..."})
        tool = Path(argv[0]).name
        try:
            self.proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace",
                bufsize=1,
            )
        except OSError as exc:
            # The executable can disappear between PATH lookup and exec.
            if tool in ("pkexec", "sudo"):
                raise AuthorizationError(f"Không chạy được {tool}.") from exc
            raise
        self._reader = threading.Thread(target=self._read_loop, args=(self.proc, tool), daemon=True)
        self._reader.start()

    def _read_loop(self, proc: subprocess.Popen[str], tool: str) -> None:
        if proc.stdout is None:
            return
        ready = False
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                obj = {"event": "log", "msg": line}
            if isinstance(obj, dict):
                if obj.get("event") == "state" and obj.get("state") == "IDLE":
                    ready = True
                    obj["pid"] = proc.pid
                # Keep draining the child under log floods. State events must
                # always get through, even when the UI is busy or closing.
                if obj.get("event") != "log" or self.events.qsize() < MAX_LOG_LINES:
                    self.events.put(obj)
        rc = proc.wait()
        exit_event: dict[str, Any] = {"event": "helper_exit", "rc": rc, "pid": proc.pid}
        if not ready and tool in ("pkexec", "sudo"):
            reason = "Đã hủy xác thực" if tool == "pkexec" and rc == 126 else "Không khởi động được helper"
            exit_event["hint"] = f"{reason} qua {tool}. Kiểm tra quyền và thử lại."
        self.events.put(exit_event)

    def send(self, cmd: dict[str, Any]) -> None:
        if cmd["cmd"] == "stop" and (self.proc is None or self.proc.poll() is not None):
            self.events.put({"event": "state", "state": "IDLE"})
            return
        self.ensure_started()
        self._write_command(cmd)

    def _write_command(self, cmd: dict[str, Any]) -> None:
        """Write only to the current helper, without starting a new one."""
        proc = self.proc
        if proc is None or proc.stdin is None:
            raise RuntimeError("helper chưa chạy")
        try:
            proc.stdin.write(json.dumps(cmd) + "\n")
            proc.stdin.flush()
        except BrokenPipeError as exc:
            raise RuntimeError("Helper đã thoát trước khi nhận lệnh. Kiểm tra quyền root.") from exc

    def _close_pipes(self, proc: subprocess.Popen[str]) -> None:
        if self._reader:
            self._reader.join()
            self._reader = None
        for pipe in (proc.stdin, proc.stdout):
            if pipe is not None:
                with contextlib.suppress(OSError):
                    pipe.close()

    def shutdown(self, timeout: float = 30.0, *, cancel_pending: bool = False) -> None:
        self._closed.set()
        proc = self.proc
        if proc is not None:
            if proc.stdin is not None and not proc.stdin.closed:
                with contextlib.suppress(OSError):
                    if not cancel_pending:
                        proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    proc.stdin.close()
            try:
                # A password prompt reads /dev/tty, so closing stdin alone
                # cannot cancel it. No network cleanup is pending before Start.
                proc.wait(timeout=0 if cancel_pending else timeout)
            except subprocess.TimeoutExpired:
                # May still be waiting for authentication. A root helper can
                # take longer to restore the host and cannot be killed by us.
                with contextlib.suppress(PermissionError, ProcessLookupError):
                    proc.terminate()
                proc.wait()
            self._close_pipes(proc)
            self.proc = None
        if self._stage_thread is not None:
            self._stage_thread.join()
            self._stage_thread = None
        if self.stage_dir is not None:
            shutil.rmtree(self.stage_dir, ignore_errors=True)
            self.stage_dir = None


def _ascii_text(text: str) -> str:
    # Vietnamese Đ/đ do not decompose under Unicode normalization.
    text = text.translate(str.maketrans({"Đ": "D", "đ": "d", "—": "-", "→": "->"}))
    text = "".join(ch for ch in unicodedata.normalize("NFD", text)
                   if not unicodedata.combining(ch))
    return text.encode("ascii", "replace").decode("ascii")


def _tty_foreground(group: int) -> None:
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTTOU})
    try:
        os.tcsetpgrp(0, group)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


def _cli_foreground() -> int | None:
    # A terminal sends Ctrl+C to the entire foreground group. In extraction
    # mode that kills uruntime's cleanup supervisor and also delivers SIGINT
    # twice to Python (once directly and once forwarded by the launcher).
    if os.environ.get("APPIMAGE") and os.isatty(0):
        group = os.getpgrp()
        try:
            if group != os.getpid() and os.tcgetpgrp(0) == group:
                os.setpgrp()
                _tty_foreground(os.getpgrp())
                return group
        except OSError:
            # SSH without job control may expose a tty we do not control.
            pass
    return None


def run_cli(uplink: str, tailscale: bool, dry_run: bool, ascii_only: bool = False) -> int:
    """Headless foreground mode: start sharing, Ctrl+C stops + cleans up."""
    def output(text: str, *, error: bool = False) -> None:
        print(_ascii_text(text) if ascii_only else text,
              file=sys.stderr if error else sys.stdout, flush=True)

    events: queue.Queue[dict[str, Any]] = queue.Queue()
    client = HelperClient(events, dry_run=dry_run)
    stopping = False

    def request_stop(_signum: int, _frame: Any) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    foreground = _cli_foreground()
    rc = 0
    start_sent = False
    try:
        # Extraction can take seconds. Never ask for elevation after a stop
        # signal received while the backend was still being prepared.
        client._stage()
        if stopping:
            return 0
        # Never queue Start behind a password prompt. Only the authenticated
        # helper announces IDLE, and it must receive the command itself.
        client.ensure_started()
        while not stopping:
            try:
                obj = events.get(timeout=0.15)
            except queue.Empty:
                continue
            if stopping:
                break
            event = obj.get("event")
            if event == "log":
                output(str(obj.get("msg", "")))
            elif event == "state":
                output(
                    f"[state] {obj.get('state')} iface={obj.get('iface')} "
                    f"client_ip={obj.get('client_ip')} uplink={obj.get('uplink')}",
                )
                if obj.get("state") == "IDLE" and not start_sent and not stopping:
                    client._write_command({"cmd": "start", "uplink": uplink, "tailscale": tailscale})
                    start_sent = True
                    output("Đang share. Ctrl+C để dừng và dọn dẹp.")
                if obj.get("state") == "ERROR":
                    rc = 1
                    break
            elif event == "helper_exit":
                output(f"Helper đã thoát (rc={obj.get('rc')}).", error=True)
                if hint := obj.get("hint"):
                    output(f"{hint} Có thể chạy trong terminal: {SUDO_COMMAND}", error=True)
                rc = 1
                break
        if stopping:
            output("\nĐang dừng, dọn dẹp...")
    except (OSError, RuntimeError) as exc:
        output(f"Lỗi: {exc}", error=True)
        rc = 1
    finally:
        client.shutdown(cancel_pending=stopping and not start_sent)
        if foreground is not None:
            try:
                _tty_foreground(foreground)
            except OSError:
                pass  # Terminal already closed.
    return rc


def main(argv: list[str] | None = None) -> int:
    # Configure before argparse prints translated help or errors. TERM describes
    # capabilities, not the character encoding of an existing screen window.
    for stream in (sys.stdout, sys.stderr):
        configure = getattr(stream, "reconfigure", None)
        if configure:
            configure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(
        prog="Share-iPhone",
        description="Share internet qua USB cho iPhone (GUI mặc định, --cli headless)",
    )
    parser.add_argument("--cli", action="store_true",
                        help="chạy terminal headless, Ctrl+C để dừng")
    parser.add_argument("--uplink", default="auto",
                        help="interface uplink cho --cli (mặc định auto)")
    parser.add_argument("--no-tailscale", action="store_true",
                        help="không bật tailscale exit-node LAN access")
    parser.add_argument("--ascii", action="store_true",
                        help="chỉ in ASCII trong --cli cho terminal cũ")
    args = parser.parse_args(argv)
    dry_run = os.environ.get("IOS_TETHER_DRY_RUN") == "1"
    if args.cli:
        return run_cli(args.uplink, not args.no_tailscale, dry_run, args.ascii)
    try:
        from tkinter import TclError

        from window import App
    except ImportError:
        print("Không tải được Tk. Hãy cài python3-tk hoặc chạy với --cli.", file=sys.stderr)
        return 1
    try:
        app = App(dry_run=dry_run)
    except TclError:
        print("Không mở được giao diện. Kiểm tra DISPLAY hoặc chạy với --cli.", file=sys.stderr)
        return 1
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
