"""The unprivileged connection window. Imported only for desktop launches."""
from __future__ import annotations

import queue
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any

from app import (
    MAX_LOG_LINES,
    STATES,
    SUDO_COMMAND,
    AuthorizationError,
    HelperClient,
    LogBuffer,
    list_uplinks,
)

BG = "#f6f5f4"
PAPER = "#ffffff"
INK = "#202326"
MUTED = "#59616a"
LINE = "#deddda"
BLUE = "#1c71d8"
STATUS = {
    "IDLE": ("Idle", MUTED, "Connect an unlocked iPhone, then press Start."),
    "STARTING": ("Starting", BLUE, "Waiting for your iPhone. Keep it unlocked."),
    "RUNNING": ("Running", "#167048", "Waiting for an address from DHCP…"),
    "STOPPING": ("Stopping", MUTED, "Restoring the previous network settings…"),
    "ERROR": ("Error", "#b32629", "Sharing stopped. Open Debug log for details."),
}


class App(tk.Tk):
    def __init__(self, dry_run: bool = False) -> None:
        super().__init__(className="ShareIPhone")
        self.title("Share iPhone")
        self.configure(background=BG)
        self.events: queue.Queue[dict[str, Any]] = queue.Queue()
        self.helper_client = HelperClient(self.events, dry_run=dry_run, gui=True)
        self.log_buffer = LogBuffer()
        self.app_state = "IDLE"
        self._pending: dict[str, Any] | None = None
        self._after_auth: dict[str, Any] | None = None
        self._starting = False
        self._closing = False
        self._debug = False
        self._log_dirty = False
        self._images: list[tk.PhotoImage] = []
        self._style()
        self.main = ttk.Frame(self, padding=20)
        self.debug = ttk.Frame(self, padding=16)
        self._connection_view()
        self._debug_view()
        self.main.pack(fill="both", expand=True)
        self._set_state("IDLE")
        self.update_idletasks()
        self.minsize(self.main.winfo_reqwidth(), self.main.winfo_reqheight())
        self.bind("<Control-l>", lambda _: self.show_debug(not self._debug))
        self.bind("<Escape>", lambda _: self.show_debug(False))
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._log("Sẵn sàng. Cắm iPhone rồi bấm Start (hỏi mật khẩu 1 lần).")
        self.helper_client.stage_async()
        self._poll_id = self.after(50, self._poll_events)

    def _tile(self, fill: str, border: str, radius: int = 7) -> tk.PhotoImage:
        """A small stretchable ttk border with antialiased corners."""
        size = 2 * radius + 1
        image = tk.PhotoImage(master=self, width=size, height=size)
        colors = [tuple(v // 257 for v in self.winfo_rgb(c)) for c in (BG, border, fill)]
        for y in range(size):
            row = []
            for x in range(size):
                d = ((x - radius) ** 2 + (y - radius) ** 2) ** 0.5
                weight = max(0.0, min(2.0, radius + 1 - d))
                i = min(1, int(weight))
                color = [round(a + (b - a) * (weight - i))
                         for a, b in zip(colors[i], colors[i + 1])]
                row.append("#%02x%02x%02x" % tuple(color))
            image.put("{" + " ".join(row) + "}", to=(0, y))
        self._images.append(image)
        return image

    def _switch(self, on: bool) -> tk.PhotoImage:
        image = tk.PhotoImage(master=self, width=44, height=22)
        knob = 26 if on else 10
        for y in range(22):
            for x in range(37):
                center = min(26, max(10, x))
                if (center - x) ** 2 + (10.5 - y) ** 2 <= 10.5 ** 2:
                    color = BLUE if on else "#94989c"
                    if (knob - x) ** 2 + (10.5 - y) ** 2 <= 8 ** 2:
                        color = PAPER
                    image.put(color, (x, y))
        self._images.append(image)
        return image

    def _style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("default")
        base = tkfont.nametofont("TkDefaultFont")
        size = int(base.cget("size"))
        if size > 0:
            base.configure(size=max(size, 10))
        self.heading = base.copy()
        self.heading.configure(size=base.cget("size") + 5, weight="bold")
        self.strong = base.copy()
        self.strong.configure(weight="bold")
        style.configure(".", background=BG, foreground=INK, font=base)
        style.configure("Muted.TLabel", foreground=MUTED)
        style.configure("Value.TLabel", background=PAPER, font=self.strong)
        style.configure("Key.TLabel", background=PAPER, foreground=MUTED)
        style.configure("Paper.TFrame", background=PAPER)
        style.configure("Line.TFrame", background=LINE)
        style.configure("TCombobox", padding=5, arrowsize=15)
        style.element_create("Picker.field", "image", self._tile(PAPER, LINE),
                             ("focus", self._tile(PAPER, BLUE)), border=7)
        arrow = tk.PhotoImage(master=self, width=15, height=8)
        for offset in range(5):
            for x in (2 + offset, 10 - offset):
                arrow.put(MUTED, to=(x, 1 + offset, x + 2, 3 + offset))
        self._images.append(arrow)
        style.element_create("Picker.arrow", "image", arrow)
        style.layout("Picker.TCombobox", [("Picker.field", {"sticky": "nswe", "children": [
            ("Picker.arrow", {"side": "right", "sticky": ""}),
            ("Combobox.padding", {"sticky": "nswe", "children": [
                ("Combobox.textarea", {"sticky": "nswe"})]})]})])
        style.configure("Picker.TCombobox", padding=(4, 2))
        style.element_create("Toggle.indicator", "image", self._switch(False),
                             ("selected", self._switch(True)))
        style.layout("Toggle.TCheckbutton", [
            ("Toggle.indicator", {"side": "left", "sticky": ""}),
            ("Checkbutton.focus", {"side": "left", "children": [
                ("Checkbutton.label", {"sticky": "nswe"})]})])
        style.map("TCombobox", fieldbackground=[("readonly", PAPER)],
                  selectbackground=[("readonly", PAPER)], selectforeground=[("readonly", INK)])
        style.element_create("Card.border", "image", self._tile(PAPER, LINE, 10), border=10)
        style.layout("Card.TFrame", [("Card.border", {"sticky": "nswe"})])
        for name, fill, hover, pressed, fg in (
            ("Start", BLUE, "#1966c5", "#144f9b", PAPER),
            ("Normal", PAPER, "#eaeaea", "#dcdcdc", INK),
            ("Kill", PAPER, "#fbe2e2", "#f5cbcb", "#b32629"),
        ):
            edge = fill if name == "Start" else LINE
            element = name + ".border"
            style.element_create(
                element, "image", self._tile(fill, edge),
                ("disabled", self._tile("#ebeae9", "#ebeae9")),
                ("pressed", self._tile(pressed, edge)),
                ("focus", self._tile(fill, "#3584e4" if name != "Start" else "#0d3d77")),
                ("active", self._tile(hover, edge)), border=7,
            )
            button = name + ".TButton"
            style.layout(button, [(element, {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [
                    ("Button.label", {"sticky": "nswe"})]})]})])
            style.configure(button, padding=(9, 4), font=self.strong, anchor="center",
                            foreground=fg, background=fill, width=0)
            style.map(button, foreground=[("disabled", "#838588")])

        style.configure("Small.Normal.TButton", padding=(6, 2), font=base)

    def _connection_view(self) -> None:
        header = ttk.Frame(self.main)
        header.pack(fill="x")
        self.btn_debug = ttk.Button(header, text="Debug log", style="Small.Normal.TButton",
                                    command=self.show_debug)
        self.btn_debug.pack(side="right")
        ttk.Label(header, text="USB sharing", font=self.heading).pack(side="left")
        self.hint = ttk.Label(self.main, style="Muted.TLabel", width=1)
        self.hint.pack(anchor="w", fill="x", pady=(3, 16))
        card = ttk.Frame(self.main, style="Card.TFrame", padding=(7, 5))
        card.pack(fill="both", expand=True)
        card.columnconfigure((0, 2), weight=1, uniform="status")
        card.rowconfigure((0, 2), weight=1, uniform="status")
        self.badge_service = self._badge(card, 0, 0, "Service")
        self.badge_usb = self._badge(card, 0, 2, "iPhone USB")
        self.badge_ip = self._badge(card, 2, 0, "Client IP")
        self.badge_uplink = self._badge(card, 2, 2, "Uplink")
        ttk.Frame(card, style="Line.TFrame", width=1).grid(
            column=1, row=0, rowspan=3, sticky="ns", pady=10)
        ttk.Frame(card, style="Line.TFrame", height=1).grid(
            column=0, columnspan=3, row=1, sticky="ew", padx=10)

        controls = ttk.Frame(self.main)
        controls.pack(fill="x", pady=18)
        ttk.Label(controls, text="Uplink").pack(side="left")
        self.uplink_var = tk.StringVar(value="Auto")
        self.uplink_box = ttk.Combobox(
            controls, style="Picker.TCombobox", textvariable=self.uplink_var, values=["Auto", *list_uplinks()],
            postcommand=self._refresh_uplinks, state="readonly", width=16,
        )
        self.uplink_box.pack(side="left", padx=(10, 28))
        self.tailscale_var = tk.BooleanVar(value=Path("/sys/class/net/tailscale0").exists())
        self.tailscale_toggle = ttk.Checkbutton(
            controls, style="Toggle.TCheckbutton", text="Tailscale LAN access", variable=self.tailscale_var)
        self.tailscale_toggle.pack(side="right")

        actions = ttk.Frame(self.main)
        actions.pack(fill="x")
        actions.columnconfigure((0, 1, 2), weight=1, uniform="actions")
        self.btn_start = ttk.Button(actions, text="Start", style="Start.TButton", command=self.on_start)
        self.btn_restart = ttk.Button(actions, text="Restart", style="Normal.TButton",
                                      command=self.on_restart)
        self.btn_kill = ttk.Button(actions, text="Kill", style="Kill.TButton", command=self.on_kill)
        for col, button in enumerate((self.btn_start, self.btn_restart, self.btn_kill)):
            button.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 9, 0))

    def _badge(self, card: ttk.Frame, row: int, col: int, title: str) -> ttk.Label:
        cell = ttk.Frame(card, style="Paper.TFrame", padding=(10, 9))
        cell.grid(row=row, column=col, sticky="nsew")
        ttk.Label(cell, text=title, style="Key.TLabel").pack(anchor="w")
        value = ttk.Label(cell, style="Value.TLabel", width=24)
        value.pack(anchor="w", fill="x", pady=(4, 0))
        return value

    def _refresh_uplinks(self) -> None:
        self.uplink_box.configure(values=["Auto", *list_uplinks()])

    def _debug_view(self) -> None:
        header = ttk.Frame(self.debug)
        header.pack(fill="x", pady=(0, 12))
        self.btn_back = ttk.Button(header, text="‹ Back", style="Small.Normal.TButton",
                                   command=lambda: self.show_debug(False))
        self.btn_back.pack(side="left")
        ttk.Label(header, text="Debug log", font=self.strong).pack(side="left", padx=12)
        self.btn_copy = ttk.Button(header, text="Copy Log", style="Small.Normal.TButton",
                                   command=self.on_copy_log)
        self.btn_copy.pack(side="right")
        area = ttk.Frame(self.debug, style="Paper.TFrame")
        area.pack(fill="both", expand=True)
        self.log_text = tk.Text(area, wrap="word", state="disabled", font="TkFixedFont",
                                height=5, width=20, padx=10, pady=8, spacing3=3,
                                background=PAPER, foreground=INK, relief="flat", borderwidth=0,
                                highlightbackground=LINE, highlightthickness=1)
        scroll = ttk.Scrollbar(area, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)
        footer = ttk.Frame(self.debug)
        footer.pack(fill="x", pady=(10, 0))
        self.line_count = ttk.Label(footer, style="Muted.TLabel")
        self.line_count.pack(side="left")
        self.autoscroll = tk.BooleanVar(value=True)
        ttk.Checkbutton(footer, style="Toggle.TCheckbutton", text="Autoscroll", variable=self.autoscroll,
                        command=self._render_log).pack(side="right")

    def show_debug(self, show: bool = True) -> None:
        if self._debug == show:
            return
        self._debug = show
        if show:
            self.main.pack_forget()
            self.debug.pack(fill="both", expand=True)
            self._render_log()
            self.btn_back.focus_set()
        else:
            self.debug.pack_forget()
            self.main.pack(fill="both", expand=True)
            self.btn_debug.focus_set()

    def _payload(self, cmd: str) -> dict[str, Any]:
        uplink = self.uplink_var.get()
        return {"cmd": cmd, "uplink": "auto" if uplink == "Auto" else uplink,
                "tailscale": self.tailscale_var.get()}

    def on_start(self) -> None:
        self._send(self._payload("start"))

    def on_restart(self) -> None:
        self._send(self._payload("restart"))

    def on_kill(self) -> None:
        self._send({"cmd": "stop"})

    def _send(self, cmd: dict[str, Any]) -> None:
        if cmd["cmd"] == "start" and not self.helper_client.staging and not self.helper_client.stage_dir:
            self.helper_client.stage_async()
        self._starting = cmd["cmd"] != "stop"
        self._set_state("STARTING" if self._starting else "STOPPING")
        if self._starting and self.helper_client.staging:
            self._pending = cmd
            self.hint.configure(text="Preparing the USB service…")
            return
        self._pending = None
        self._after_auth = None
        try:
            proc = self.helper_client.proc
            if not self._starting:
                self.helper_client.send(cmd)
            elif proc is None or proc.poll() is not None:
                # Keep Start out of the pipe until authorization succeeds.
                self.helper_client.ensure_started()
                self._after_auth = cmd
            else:
                self.helper_client._write_command(cmd)
        except (OSError, RuntimeError) as exc:
            self._log(f"Không gửi được lệnh cho helper: {exc}")
            self._starting = False
            self._set_state("ERROR")
            if isinstance(exc, AuthorizationError):
                self.hint.configure(text=f"Cài pkexec hoặc chạy trong terminal:\n{SUDO_COMMAND}")

    def on_copy_log(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.log_buffer.text())
        self.btn_copy.configure(text="Copied")
        self.after(1500, lambda: self.btn_copy.configure(text="Copy Log"))

    def on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        self.after_cancel(self._poll_id)
        self._pending = None
        self._set_state("STOPPING")
        self.update_idletasks()
        self.helper_client.shutdown(cancel_pending=self._after_auth is not None)
        self.destroy()

    def _poll_events(self) -> None:
        if self._pending and not self.helper_client.staging:
            if self.helper_client.stage_dir is None:
                self._pending = None
                self._starting = False
                self._set_state("ERROR")
            else:
                self._send(self._pending)
        for _ in range(250):
            try:
                self._handle_event(self.events.get_nowait())
            except queue.Empty:
                break
        if self._debug and self._log_dirty:
            self._render_log()
        self._poll_id = self.after(50, self._poll_events)

    def _handle_event(self, obj: dict[str, Any]) -> None:
        kind = obj.get("event")
        if kind == "log":
            self._log(str(obj.get("msg", "")))
        elif kind == "replug":
            self.hint.configure(text="Unlock your iPhone, then reconnect the cable.")
        elif kind == "state":
            state = str(obj.get("state", "IDLE"))
            if state == "IDLE" and self._after_auth:
                proc = self.helper_client.proc
                if proc and proc.pid == obj.get("pid"):
                    cmd, self._after_auth = self._after_auth, None
                    try:
                        self.helper_client._write_command(cmd)
                    except (OSError, RuntimeError) as exc:
                        self._log(str(exc))
                        self._starting = False
                        self._set_state("ERROR")
                return
            # An initial IDLE or the old session's STOPPING is not a response
            # to the new Start. Wait for its own STARTING before re-enabling.
            if self._starting and state not in ("STARTING", "ERROR"):
                return
            self._starting = False
            self._set_state(state)
            self.badge_usb.configure(text=obj.get("iface") or "—")
            ip = obj.get("client_ip")
            self.badge_ip.configure(text=ip or ("Waiting for DHCP" if state == "RUNNING" else "—"))
            uplink = obj.get("uplink") or "—"
            ts = " + Tailscale" if obj.get("tailscale") else ""
            self.badge_uplink.configure(text=f"{uplink}{ts}")
            if state == "RUNNING" and ip:
                self.hint.configure(text="Address assigned. Test the connection in Safari.")
        elif kind == "helper_exit":
            proc = self.helper_client.proc
            if proc and proc.pid == obj.get("pid") and self.app_state != "IDLE":
                self._after_auth = None
                self._log(f"Helper đã thoát (rc={obj.get('rc')}).")
                self._starting = False
                self._set_state("ERROR")
                if hint := obj.get("hint"):
                    self._log(hint)
                    self.hint.configure(text=f"{hint}\n{SUDO_COMMAND}")

    def _set_state(self, state: str) -> None:
        self.app_state = state if state in STATES else "ERROR"
        name, color, hint = STATUS[self.app_state]
        self.badge_service.configure(text=f"●  {name}", foreground=color)
        self.hint.configure(text=hint)
        if self.app_state in ("IDLE", "ERROR", "STARTING"):
            for label in (self.badge_usb, self.badge_ip, self.badge_uplink):
                label.configure(text="—")
        for button, enabled in (
            (self.btn_start, self.app_state in ("IDLE", "ERROR")),
            (self.btn_restart, self.app_state == "RUNNING"),
            (self.btn_kill, self.app_state in ("STARTING", "RUNNING", "ERROR")),
        ):
            button.configure(state="normal" if enabled else "disabled")

    def _log(self, msg: str) -> None:
        if msg:
            self.log_buffer.append(msg)
            self._log_dirty = True

    def _render_log(self) -> None:
        if self._log_dirty:
            position = self.log_text.yview()[0]
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.insert("1.0", self.log_buffer.text())
            self.log_text.configure(state="disabled")
            self.line_count.configure(text=f"{len(self.log_buffer):,} / {MAX_LOG_LINES:,} lines")
            self._log_dirty = False
            if not self.autoscroll.get():
                self.log_text.yview_moveto(position)
        if self.autoscroll.get():
            self.log_text.see("end")
