"""
obs_remote_hotkeys_gui.py

GUI front-end for the OBS remote hotkeys engine:
  - masked Host/Password fields (hidden by default)
  - a Map hider section: scene, source, hold key, toggle key, release delay
  - a simple scrolling log console

Other hotkeys (scene switches, recording, etc.) still live in config.ini's
[hotkeys] section.
"""

import os
import threading
import logging
import configparser
import tkinter as tk
from tkinter import ttk, scrolledtext

import keyboard

from obs_remote_hotkeys import (
    CONFIG_PATH,
    load_config,
    connect,
    build_action,
    make_handler,
    make_hold_handlers,
    init_shared_state,
    to_hotkey,
    hold_key_code,
    ConfigError,
    HUB,
    parse_cli,
    peek_host,
)

log = logging.getLogger("obs-remote-hotkeys")
log.setLevel(logging.INFO)


class TextHandler(logging.Handler):
    """Routes log records into a Tkinter Text widget instead of a console."""

    def __init__(self, widget):
        super().__init__()
        self.widget = widget

    def emit(self, record):
        msg = self.format(record)

        def append():
            self.widget.configure(state="normal")
            self.widget.insert("end", msg + "\n")
            self.widget.see("end")
            self.widget.configure(state="disabled")

        try:
            self.widget.after(0, append)
        except RuntimeError:
            pass  # window already closed


def _read_cfg():
    cp = configparser.ConfigParser(interpolation=None)
    if os.path.exists(CONFIG_PATH):
        cp.read(CONFIG_PATH)
    return cp


def _write_cfg(cp):
    for section in ("obs", "hotkeys", "holds", "map_hider"):
        if not cp.has_section(section):
            cp.add_section(section)
    with open(CONFIG_PATH, "w") as f:
        cp.write(f)


def load_obs_fields():
    cp = _read_cfg()
    return (
        cp.get("obs", "host", fallback=""),
        cp.get("obs", "port", fallback="4455"),
        cp.get("obs", "password", fallback=""),
    )


def save_obs_fields(host, port, password):
    """host=None leaves the saved address alone (e.g. one supplied by the hub)."""
    cp = _read_cfg()
    if not cp.has_section("obs"):
        cp.add_section("obs")
    if host is not None:
        cp.set("obs", "host", host)
    cp.set("obs", "port", str(port))
    cp.set("obs", "password", password)
    cp.set("obs", "timeout", cp.get("obs", "timeout", fallback="5"))
    cp.set("obs", "reconnect_delay", cp.get("obs", "reconnect_delay", fallback="3"))
    _write_cfg(cp)


def load_map_hider_fields():
    cp = _read_cfg()
    return (
        cp.get("map_hider", "scene", fallback="Nested - Map hide"),
        cp.get("map_hider", "source", fallback="Map hider"),
        cp.get("map_hider", "hold_key", fallback="g[34]"),
        cp.get("map_hider", "toggle_key", fallback="f1[59]"),
        cp.get("map_hider", "release_delay_ms", fallback="0"),
    )


def save_map_hider_fields(scene, source, hold_key, toggle_key, delay_ms):
    cp = _read_cfg()
    if not cp.has_section("map_hider"):
        cp.add_section("map_hider")
    cp.set("map_hider", "scene", scene)
    cp.set("map_hider", "source", source)
    cp.set("map_hider", "hold_key", hold_key)
    cp.set("map_hider", "toggle_key", toggle_key)
    cp.set("map_hider", "release_delay_ms", str(delay_ms))
    _write_cfg(cp)


def parse_delay(text):
    try:
        return max(0, int(str(text).strip()))
    except ValueError:
        return 0


class App:
    def __init__(self, root):
        self.root = root
        root.title("OBS Remote Hotkeys")
        root.geometry("560x680")
        root.resizable(False, False)

        self.cl_holder = {"cl": None}
        self.running = False
        self.pressed_state = {}
        self.listen_remove = None
        self.listen_button = None
        self.stop_event = threading.Event()

        host, port, password = load_obs_fields()

        # Command-line / hub values pre-fill the window. A value typed here
        # counts as an argument and wins over the hub and config.ini.
        self.cli = parse_cli(add_help=False)
        self.external_host = peek_host(self.cli)
        self.overrides = {}
        if self.external_host:
            host = self.external_host
        if self.cli.get("port"):
            port = str(self.cli["port"])
        scene, source, hold_key, toggle_key, delay = load_map_hider_fields()

        # Shared with the hold handlers so delay changes apply live.
        self.settings = {"release_delay_ms": parse_delay(delay)}

        # ---- Connection ----
        conn = ttk.LabelFrame(root, text="Connection", padding=10)
        conn.pack(fill="x", padx=12, pady=(12, 6))

        ttk.Label(conn, text="OBS PC IP address:").grid(row=0, column=0, sticky="w", pady=3)
        self.host_var = tk.StringVar(value=host)
        self.host_entry = ttk.Entry(conn, textvariable=self.host_var, show="*", width=32)
        self.host_entry.grid(row=0, column=1, pady=3)

        ttk.Label(conn, text="Port:").grid(row=1, column=0, sticky="w", pady=3)
        self.port_var = tk.StringVar(value=port)
        ttk.Entry(conn, textvariable=self.port_var, width=32).grid(row=1, column=1, pady=3)

        ttk.Label(conn, text="Password:").grid(row=2, column=0, sticky="w", pady=3)
        self.password_var = tk.StringVar(value=password)
        self.password_entry = ttk.Entry(conn, textvariable=self.password_var, show="*", width=32)
        self.password_entry.grid(row=2, column=1, pady=3)

        self.show_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(conn, text="Show", variable=self.show_var, command=self.toggle_show).grid(
            row=0, column=2, rowspan=3, padx=10
        )

        # ---- Map hider ----
        mh = ttk.LabelFrame(root, text="Map hider", padding=10)
        mh.pack(fill="x", padx=12, pady=6)

        ttk.Label(mh, text="Scene:").grid(row=0, column=0, sticky="w", pady=3)
        self.scene_var = tk.StringVar(value=scene)
        self.scene_entry = ttk.Entry(mh, textvariable=self.scene_var, width=32)
        self.scene_entry.grid(row=0, column=1, columnspan=2, sticky="w", pady=3)

        ttk.Label(mh, text="Source:").grid(row=1, column=0, sticky="w", pady=3)
        self.source_var = tk.StringVar(value=source)
        self.source_entry = ttk.Entry(mh, textvariable=self.source_var, width=32)
        self.source_entry.grid(row=1, column=1, columnspan=2, sticky="w", pady=3)

        ttk.Label(mh, text="Hold key (show while held):").grid(row=2, column=0, sticky="w", pady=3)
        self.hold_var = tk.StringVar(value=hold_key)
        self.hold_entry = ttk.Entry(mh, textvariable=self.hold_var, width=16)
        self.hold_entry.grid(row=2, column=1, sticky="w", pady=3)
        self.hold_btn = ttk.Button(
            mh, text="Listen", width=11, command=lambda: self.capture_key(self.hold_var, self.hold_btn, combo=False)
        )
        self.hold_btn.grid(row=2, column=2, padx=6)

        ttk.Label(mh, text="Toggle key (stays on/off):").grid(row=3, column=0, sticky="w", pady=3)
        self.toggle_var = tk.StringVar(value=toggle_key)
        self.toggle_entry = ttk.Entry(mh, textvariable=self.toggle_var, width=16)
        self.toggle_entry.grid(row=3, column=1, sticky="w", pady=3)
        self.toggle_btn = ttk.Button(
            mh, text="Listen", width=11, command=lambda: self.capture_key(self.toggle_var, self.toggle_btn, combo=True)
        )
        self.toggle_btn.grid(row=3, column=2, padx=6)

        ttk.Label(mh, text="Release delay (ms):").grid(row=4, column=0, sticky="w", pady=3)
        self.delay_var = tk.StringVar(value=str(self.settings["release_delay_ms"]))
        self.delay_spin = ttk.Spinbox(
            mh, from_=0, to=10000, increment=50, textvariable=self.delay_var, width=10
        )
        self.delay_spin.grid(row=4, column=1, sticky="w", pady=3)
        self.delay_var.trace_add("write", self.on_delay_change)

        ttk.Label(
            mh,
            text="Click Listen, then press the key (function keys included). The number in [ ]\n"
            "is the key's scan code, so it keeps working regardless of key names. Clear a box to\n"
            "disable a binding. Keys/scene/source apply on Save && Connect; the delay is live.",
            foreground="gray",
        ).grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))

        self.editable_widgets = [
            self.scene_entry,
            self.source_entry,
            self.hold_entry,
            self.hold_btn,
            self.toggle_entry,
            self.toggle_btn,
        ]

        # ---- Buttons / status ----
        btn_frame = ttk.Frame(root, padding=(12, 6))
        btn_frame.pack(fill="x")
        self.connect_btn = ttk.Button(btn_frame, text="Save && Connect", command=self.on_connect)
        self.connect_btn.pack(side="left")
        self.stop_btn = ttk.Button(btn_frame, text="Stop", command=self.on_stop, state="disabled")
        self.stop_btn.pack(side="left", padx=8)

        hub_note = "Not connected."
        if HUB["active"]:
            hub_note = "Not connected. Running under the hub" + (
                " - OBS PC filled in from it." if self.external_host else " - set the OBS PC below."
            )
        self.status_var = tk.StringVar(value=hub_note)
        ttk.Label(root, textvariable=self.status_var, padding=(12, 0)).pack(anchor="w")

        ttk.Label(root, text="Log:", padding=(12, 6, 12, 0)).pack(anchor="w")
        self.log_widget = scrolledtext.ScrolledText(root, height=10, state="disabled", wrap="word")
        self.log_widget.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        handler = TextHandler(self.log_widget)
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%H:%M:%S"))
        log.addHandler(handler)

        root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---- UI helpers ----
    def toggle_show(self):
        char = "" if self.show_var.get() else "*"
        self.host_entry.config(show=char)
        self.password_entry.config(show=char)

    def set_editable(self, editable):
        state = "normal" if editable else "disabled"
        for w in self.editable_widgets:
            w.config(state=state)

    def on_delay_change(self, *_):
        self.settings["release_delay_ms"] = parse_delay(self.delay_var.get())

    def capture_key(self, var, button, combo):
        """Listen for the next key (or combo) and store it with its scan code,
        e.g. "f1[59]" or "ctrl+f1[59]". Click the button again to cancel."""
        if self.running:
            return
        if self.listen_remove is not None:
            if button is self.listen_button:
                self.stop_listening()
            return

        self.listen_button = button
        button.config(text="Listening...")

        mod_order = ["ctrl", "alt", "alt gr", "shift", "windows"]
        mods = []
        state = {"main": None, "done": False}

        def finish(text):
            if state["done"]:
                return
            state["done"] = True
            self.root.after(0, lambda: self._finish_listen(var, text))

        def on_event(ev):
            if state["done"]:
                return
            key = ev.name or ev.scan_code
            is_mod = keyboard.is_modifier(key)

            if ev.event_type == "down":
                if is_mod:
                    name = str(ev.name).replace("left ", "").replace("right ", "")
                    if combo and name not in mods:
                        mods.append(name)
                    return
                name = str(ev.name or "key").replace("+", "plus")
                token = f"{name}[{ev.scan_code}]"
                if not combo:
                    finish(token)
                else:
                    state["main"] = (ev.scan_code, token)
            elif combo and state["main"] and ev.scan_code == state["main"][0]:
                ordered = sorted(mods, key=lambda m: mod_order.index(m) if m in mod_order else 99)
                finish("+".join(ordered + [state["main"][1]]))

        self.listen_remove = keyboard.hook(on_event)

    def _finish_listen(self, var, text):
        self.stop_listening()
        if text:
            var.set(text.lower())
            log.info(f"Listened: {text}")

    def stop_listening(self):
        if self.listen_remove is not None:
            try:
                keyboard.unhook(self.listen_remove)
            except Exception:
                pass
            self.listen_remove = None
        if self.listen_button is not None:
            self.listen_button.config(text="Listen")
            self.listen_button = None

    def save_map_hider(self):
        save_map_hider_fields(
            self.scene_var.get().strip(),
            self.source_var.get().strip(),
            self.hold_var.get().strip().lower(),
            self.toggle_var.get().strip().lower(),
            parse_delay(self.delay_var.get()),
        )

    # ---- Actions ----
    def on_connect(self):
        self.stop_listening()
        host = self.host_var.get().strip()
        port = self.port_var.get().strip()
        password = self.password_var.get()

        if not port.isdigit() or (not host and not HUB["active"]):
            self.status_var.set("Enter a host and a numeric port first.")
            return

        hold = self.hold_var.get().strip().lower()
        toggle = self.toggle_var.get().strip().lower()
        if hold and hold == toggle:
            self.status_var.set("Hold key and toggle key can't be the same.")
            return

        # Only a value that differs from what the hub/argument gave us is
        # "typed in the window"; only that gets saved to config.ini.
        typed_host = host if host and host != self.external_host else None
        save_obs_fields(typed_host, port, password)
        self.save_map_hider()

        self.overrides = dict(self.cli)
        if typed_host:
            self.overrides["host"] = typed_host
        self.overrides["port"] = int(port)
        if password:
            self.overrides["password"] = password

        self.stop_event.clear()
        self.connect_btn.config(state="disabled")
        self.stop_btn.config(state="normal")  # lets you cancel while it's still connecting
        self.set_editable(False)
        self.status_var.set("Connecting... (watch the log below)")
        threading.Thread(target=self._engine_thread, daemon=True).start()

    def _engine_thread(self):
        try:
            self._run_engine()
        except ConfigError as e:
            log.error(str(e))
            self.root.after(0, self._reset_after_failure)
        except Exception as e:  # never die silently while the UI says "Connecting..."
            log.error(f"Setup failed: {type(e).__name__}: {e}")
            self.root.after(0, self._reset_after_failure)

    def _reset_after_failure(self):
        keyboard.unhook_all()
        if self.cl_holder.get("cl"):
            try:
                self.cl_holder["cl"].disconnect()
            except Exception:
                pass
        self.cl_holder["cl"] = None
        self.running = False
        self.status_var.set("Failed - see the log.")
        self.stop_btn.config(state="disabled")
        self.connect_btn.config(state="normal")
        self.set_editable(True)

    def _run_engine(self):
        obs_cfg, hotkeys, holds, _ = load_config(self.overrides)
        cl = connect(obs_cfg, self.stop_event)  # retries in this background thread
        if cl is None:
            return  # cancelled with Stop while connecting
        self.cl_holder["cl"] = cl
        log.info("Registering keybinds...")

        if not hotkeys and not holds:
            log.warning("No keybinds configured.")

        toggle_args = {
            v.split(":", 1)[1].strip()
            for v in hotkeys.values()
            if v.strip().startswith("toggle_source:")
        }
        hold_args = set(holds.values())
        shared_state = init_shared_state(cl, toggle_args | hold_args)

        for combo, value in hotkeys.items():
            action = build_action(value, shared_state)
            if action is None:
                continue
            keyboard.add_hotkey(to_hotkey(combo), make_handler(self.cl_holder, obs_cfg, action))
            log.info(f"Registered hotkey: {combo} -> {value}")

        self.pressed_state = {}
        for key, arg in holds.items():
            on_press, on_release = make_hold_handlers(
                self.cl_holder, obs_cfg, key, arg, self.pressed_state, shared_state, self.settings
            )
            code = hold_key_code(key)
            keyboard.on_press_key(code, on_press)
            keyboard.on_release_key(code, on_release)
            log.info(f"Registered hold: {key} -> show/hide '{arg}'")

        if self.stop_event.is_set():  # Stop was pressed during setup
            keyboard.unhook_all()
            return

        self.running = True
        self.root.after(0, lambda: self.status_var.set("Connected and listening."))

    def on_stop(self):
        self.stop_event.set()
        keyboard.unhook_all()
        if self.cl_holder.get("cl"):
            try:
                self.cl_holder["cl"].disconnect()
            except Exception:
                pass
        self.cl_holder["cl"] = None
        self.running = False
        self.status_var.set("Stopped.")
        self.stop_btn.config(state="disabled")
        self.connect_btn.config(state="normal")
        self.set_editable(True)
        log.info("Stopped listening.")

    def on_close(self):
        self.stop_listening()
        try:
            self.save_map_hider()
        except Exception:
            pass
        if self.running:
            self.on_stop()
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
