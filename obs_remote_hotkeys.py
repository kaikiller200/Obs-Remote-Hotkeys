"""
obs_remote_hotkeys.py

Listens for keypresses on THIS machine (e.g. your gaming PC) and relays
them as commands to OBS Studio running on a SECOND PC, over obs-websocket v5.

All settings live in config.ini (next to this script, or next to the .exe
once packaged) so you never need to edit or rebuild the app to change
your hotkeys.
"""

import sys
import os
import re
import json
import time
import argparse
import logging
import threading
import configparser

import keyboard
import obsws_python as obs
from obsws_python.error import OBSSDKError

log = logging.getLogger("obs-remote-hotkeys")
log.setLevel(logging.INFO)


def app_dir():
    """Directory the script/exe lives in (works both as .py and PyInstaller .exe)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


CONFIG_PATH = os.path.join(app_dir(), "config.ini")

# A binding can be plain key names ("ctrl+alt+r") or carry a hardware scan
# code in brackets ("ctrl+f1[59]"). When a code is present it is used instead
# of the key's name, so the bind doesn't depend on layout/name lookups and
# function keys always match.
_CODE_TOKEN = re.compile(r"^(.*)\[(\d+)\]$")


def binding_keys(text):
    """'ctrl+f1[59]' -> ['ctrl', 59]"""
    keys = []
    for part in text.split("+"):
        part = part.strip()
        if not part:
            continue
        m = _CODE_TOKEN.match(part)
        keys.append(int(m.group(2)) if m else part)
    return keys


def to_hotkey(text):
    """What to hand to keyboard.add_hotkey for a (possibly code-based) combo."""
    if "[" not in text:
        return text
    keys = binding_keys(text)
    # keyboard stores the hotkey as a dict key internally, so it must be
    # hashable: a bare int for one key, a tuple (not a list) for a combo.
    return keys[0] if len(keys) == 1 else tuple(keys)


def hold_key_code(text):
    """The single key a hold binding listens to (scan code if it has one)."""
    keys = binding_keys(text)
    return keys[-1] if keys else None


# ----------------------------------------------------------------------
# Script hub integration
#
# When launched by the hub (SCRIPT_HUB=1) the environment tells us which PC
# runs OBS. Settings resolve as: command-line argument / value typed in the
# window > hub environment > config.ini > a clear error. Never input().
# Without SCRIPT_HUB the environment is ignored and behavior is unchanged.
#
# Read once at startup. If peers change while running, reconnects keep using
# the values from the last start.
# ----------------------------------------------------------------------
HUB_OWN_PORT = 5055  # the hub's own link; never use it for OBS traffic


class ConfigError(Exception):
    """A setting couldn't be resolved. The message says what to set."""


def read_hub_env(environ=None):
    env = os.environ if environ is None else environ
    hub = {
        "active": False,
        "role": "",
        "pc_name": "",
        "other_ip": "",
        "peers": [],
        "hub_port": HUB_OWN_PORT,
        "secret": "",  # never log or print this
        "warnings": [],
    }
    if env.get("SCRIPT_HUB") != "1":
        return hub

    hub["active"] = True
    hub["role"] = env.get("SCRIPT_HUB_ROLE", "")
    hub["pc_name"] = env.get("SCRIPT_HUB_PC_NAME", "")
    hub["other_ip"] = env.get("SCRIPT_HUB_OTHER_IP", "").strip()
    hub["secret"] = env.get("SCRIPT_HUB_SECRET", "")

    try:
        hub["hub_port"] = int(env.get("SCRIPT_HUB_PORT") or HUB_OWN_PORT)
    except ValueError:
        hub["warnings"].append("SCRIPT_HUB_PORT is not a number; assuming 5055.")

    raw = env.get("SCRIPT_HUB_PEERS", "").strip()
    if raw:
        try:
            data = json.loads(raw)
            hub["peers"] = [p for p in data if isinstance(p, dict) and p.get("ip")]
        except (ValueError, TypeError):
            hub["warnings"].append("SCRIPT_HUB_PEERS is not valid JSON; ignoring it.")
    return hub


HUB = read_hub_env()  # read once, at startup


def parse_cli(argv=None, add_help=True):
    """Command-line overrides. Unknown arguments are ignored."""
    parser = argparse.ArgumentParser(
        description="Relay hotkeys on this PC to OBS on another PC.", add_help=add_help
    )
    parser.add_argument("--host", help="IP/hostname of the PC running OBS")
    parser.add_argument("--port", type=int, help="OBS websocket port (not 5055, that is the hub's)")
    parser.add_argument(
        "--password",
        help="OBS websocket password (visible in process lists; config.ini is safer)",
    )
    parser.add_argument("--target-name", help="under the hub: pick the OBS PC by its name")
    parser.add_argument("--target-role", choices=["hub", "client"],
                        help="under the hub: pick the OBS PC by its role")
    args, _ = parser.parse_known_args(argv)
    out = {
        "host": args.host,
        "port": args.port,
        "password": args.password,
        "target_name": args.target_name,
        "target_role": args.target_role,
    }
    return {k: v for k, v in out.items() if v is not None}


def resolve_host(cp, overrides):
    """Returns (address, where it came from). Raises ConfigError."""
    overrides = overrides or {}

    # 1. argument / typed in the window
    if overrides.get("host"):
        return overrides["host"].strip(), "command line / window"

    if HUB["active"]:
        # 2. the hub says there is exactly one other PC
        if HUB["other_ip"]:
            return HUB["other_ip"], "hub (the other PC)"

        # 3. look the PC up in the hub's peer list by name or role
        name = overrides.get("target_name") or cp.get("obs", "target_name", fallback="").strip()
        role = overrides.get("target_role") or cp.get("obs", "target_role", fallback="").strip()
        peers = HUB["peers"]
        known = ", ".join(str(p.get("name", "?")) for p in peers) or "none"
        if name or role:
            matches = [
                p for p in peers
                if (not name or str(p.get("name", "")).lower() == name.lower())
                and (not role or p.get("role") == role)
            ]
            if len(matches) == 1:
                return matches[0]["ip"], f"hub peer '{matches[0].get('name', '?')}'"
            if not matches:
                raise ConfigError(
                    f"No hub PC matches target_name='{name}' target_role='{role}'. "
                    f"Known PCs: {known}. Fix target_name/target_role in config.ini "
                    "[obs] (or --target-name / --target-role)."
                )
            raise ConfigError(
                "More than one hub PC matches target_name/target_role; make it more specific."
            )
        if len(peers) == 1:
            return peers[0]["ip"], f"hub peer '{peers[0].get('name', '?')}'"

    # 4. config file
    cfg_host = cp.get("obs", "host", fallback="").strip()
    if cfg_host:
        return cfg_host, "config.ini"

    if not HUB["active"]:
        return "127.0.0.1", "default"  # same as before the hub existed

    known = ", ".join(str(p.get("name", "?")) for p in HUB["peers"]) or "none"
    raise ConfigError(
        "Can't tell which PC runs OBS. Set target_name (or target_role) under [obs] in "
        "config.ini, or pass --target-name / --host. "
        f"Known hub PCs: {known}."
    )


def peek_host(overrides=None):
    """Best-effort address for pre-filling the window. '' if there isn't one."""
    cp = configparser.ConfigParser(interpolation=None)
    if os.path.exists(CONFIG_PATH):
        cp.read(CONFIG_PATH)
    try:
        host, source = resolve_host(cp, overrides)
    except ConfigError:
        return ""
    return "" if source == "default" else host


def load_config(overrides=None):
    overrides = overrides or {}
    for w in HUB["warnings"]:
        log.warning(w)

    cp = configparser.ConfigParser(interpolation=None)
    if os.path.exists(CONFIG_PATH):
        cp.read(CONFIG_PATH)
    elif not HUB["active"] and not overrides.get("host"):
        raise ConfigError(f"config.ini not found at {CONFIG_PATH}")

    host, host_source = resolve_host(cp, overrides)

    try:
        port = overrides.get("port") or cp.getint("obs", "port", fallback=4455)
        timeout = cp.getint("obs", "timeout", fallback=5)
        reconnect_delay = cp.getint("obs", "reconnect_delay", fallback=3)
    except ValueError:
        raise ConfigError("port, timeout and reconnect_delay under [obs] must be numbers.")

    if HUB["active"] and port in (HUB_OWN_PORT, HUB["hub_port"]):
        raise ConfigError(
            f"Port {port} is the hub's own link and can't be used for OBS. Use the port "
            "from OBS (Tools > WebSocket Server Settings, default 4455)."
        )

    # OBS has its own password. The hub secret is only a fallback for when none
    # is set, so you can set OBS's websocket password to the shared secret.
    password = overrides.get("password") or ""
    password_source = "command line / window"
    if not password:
        password = cp.get("obs", "password", fallback="")
        password_source = "config.ini"
    if not password and HUB["active"] and HUB["secret"]:
        password = HUB["secret"]
        password_source = "hub shared secret"
    if not password:
        password_source = "none set"

    log.info(f"OBS PC address: from {host_source}.")
    log.info(f"OBS password: {password_source}.")

    obs_cfg = {
        "host": host,
        "port": port,
        "password": password,
        "timeout": timeout,
        "reconnect_delay": reconnect_delay,
    }

    hotkeys = {}
    if cp.has_section("hotkeys"):
        for combo, value in cp.items("hotkeys"):
            hotkeys[combo] = value.strip()

    holds = {}
    if cp.has_section("holds"):
        for key, value in cp.items("holds"):
            holds[key] = value.strip()

    # Map hider: managed from the GUI. Defaults match the original setup if
    # the section doesn't exist yet.
    scene = cp.get("map_hider", "scene", fallback="Nested - Map hide").strip()
    source = cp.get("map_hider", "source", fallback="Map hider").strip()
    hold_key = cp.get("map_hider", "hold_key", fallback="g[34]").strip().lower()
    toggle_key = cp.get("map_hider", "toggle_key", fallback="f1[59]").strip().lower()
    try:
        delay_ms = max(0, int(cp.get("map_hider", "release_delay_ms", fallback="0")))
    except ValueError:
        delay_ms = 0

    if source:
        arg = f"{scene}/{source}" if scene else source
        # Drop older hand-written entries for this same source so the GUI's
        # keybinds are the only ones active.
        holds = {k: v for k, v in holds.items() if v != arg}
        hotkeys = {k: v for k, v in hotkeys.items() if v != f"toggle_source:{arg}"}
        if hold_key:
            holds[hold_key] = arg
        if toggle_key:
            hotkeys[toggle_key] = f"toggle_source:{arg}"

    settings = {"release_delay_ms": delay_ms}
    return obs_cfg, hotkeys, holds, settings


def get_current_scene_name(cl):
    resp = cl.get_current_program_scene()
    # obsws-python attribute naming has varied slightly across versions,
    # so check a couple of likely names.
    return getattr(resp, "scene_name", None) or getattr(resp, "current_program_scene_name", None)


def resolve_scene_item(cl, arg):
    """arg is either 'Source Name' (uses whatever scene is live) or
    'Scene Name/Source Name' to target a specific scene."""
    if "/" in arg:
        scene_name, source_name = arg.split("/", 1)
    else:
        scene_name = get_current_scene_name(cl)
        source_name = arg
    item_id = cl.get_scene_item_id(scene_name, source_name).scene_item_id
    return scene_name, item_id


def set_source_visible(cl, arg, visible):
    scene_name, item_id = resolve_scene_item(cl, arg)
    cl.set_scene_item_enabled(scene_name, item_id, visible)


def toggle_scene_item(cl, arg):
    scene_name, item_id = resolve_scene_item(cl, arg)
    enabled = cl.get_scene_item_enabled(scene_name, item_id).scene_item_enabled
    cl.set_scene_item_enabled(scene_name, item_id, not enabled)


def toggle_linked_source(cl, arg, shared_state):
    """Like toggle_scene_item, but also locks/unlocks any [holds] binding
    that targets the same source, so a hold key can't fight a toggle."""
    entry = shared_state[arg]
    entry["visible"] = not entry["visible"]
    entry["locked"] = entry["visible"]
    set_source_visible(cl, arg, entry["visible"])


def init_shared_state(cl, args):
    """Read each linked source's current visibility once at startup, so
    lock state starts in sync with reality."""
    state = {}
    for arg in args:
        try:
            scene_name, item_id = resolve_scene_item(cl, arg)
            visible = cl.get_scene_item_enabled(scene_name, item_id).scene_item_enabled
        except (OBSSDKError, TimeoutError, ConnectionRefusedError, OSError):
            log.warning(f"Could not read initial state for '{arg}'; assuming hidden.")
            visible = False
        state[arg] = {"visible": visible, "locked": False}
    return state


def build_action(value, shared_state=None):
    """Turn a config.ini action string into a function(cl)."""
    if ":" in value:
        kind, arg = value.split(":", 1)
        kind, arg = kind.strip(), arg.strip()
    else:
        kind, arg = value.strip(), None

    if kind == "scene":
        return lambda cl: cl.set_current_program_scene(arg)
    if kind == "mute":
        return lambda cl: cl.toggle_input_mute(arg)
    if kind == "toggle_source":
        if shared_state is not None and arg in shared_state:
            return lambda cl: toggle_linked_source(cl, arg, shared_state)
        return lambda cl: toggle_scene_item(cl, arg)
    if kind == "hotkey":
        return lambda cl: cl.trigger_hotkey_by_name(arg)
    if kind == "start_record":
        return lambda cl: cl.start_record()
    if kind == "stop_record":
        return lambda cl: cl.stop_record()
    if kind == "toggle_record":
        return lambda cl: cl.toggle_record()
    if kind == "start_stream":
        return lambda cl: cl.start_stream()
    if kind == "stop_stream":
        return lambda cl: cl.stop_stream()
    if kind == "start_replay_buffer":
        return lambda cl: cl.start_replay_buffer()
    if kind == "save_replay_buffer":
        return lambda cl: cl.save_replay_buffer()

    log.warning(f"Unknown action '{value}' in config.ini — skipping")
    return None


def connect(obs_cfg, stop_event=None):
    """Connect to OBS, retrying until it works. If stop_event is given and
    gets set, gives up and returns None."""
    while True:
        if stop_event is not None and stop_event.is_set():
            return None
        try:
            cl = obs.ReqClient(
                host=obs_cfg["host"],
                port=obs_cfg["port"],
                password=obs_cfg["password"],
                timeout=obs_cfg["timeout"],
            )
            version = cl.get_version()
            log.info(f"Connected to OBS {version.obs_version}.")
            return cl
        except (OBSSDKError, TimeoutError, ConnectionRefusedError, OSError) as e:
            log.warning(f"Could not connect to OBS ({type(e).__name__}); retrying in {obs_cfg['reconnect_delay']}s...")
            waited = 0.0
            while waited < obs_cfg["reconnect_delay"]:
                if stop_event is not None and stop_event.is_set():
                    return None
                time.sleep(0.25)
                waited += 0.25


def make_handler(cl_holder, obs_cfg, action):
    def handler():
        try:
            action(cl_holder["cl"])
        except (OBSSDKError, TimeoutError, ConnectionRefusedError, OSError) as e:
            log.warning(f"Command failed ({type(e).__name__}); reconnecting...")
            cl_holder["cl"] = connect(obs_cfg)
            try:
                action(cl_holder["cl"])
            except (OBSSDKError, TimeoutError, ConnectionRefusedError, OSError) as e2:
                log.error(f"Command failed again after reconnect ({type(e2).__name__}).")
    return handler


def make_hold_handlers(cl_holder, obs_cfg, key, arg, pressed_state, shared_state, settings=None):
    settings = settings if settings is not None else {"release_delay_ms": 0}
    timer_holder = {"timer": None}

    def cancel_pending():
        t = timer_holder["timer"]
        if t is not None:
            t.cancel()
            timer_holder["timer"] = None

    def send(visible):
        try:
            set_source_visible(cl_holder["cl"], arg, visible)
        except (OBSSDKError, TimeoutError, ConnectionRefusedError, OSError) as e:
            log.warning(f"Command failed ({type(e).__name__}); reconnecting...")
            cl_holder["cl"] = connect(obs_cfg)
            try:
                set_source_visible(cl_holder["cl"], arg, visible)
            except (OBSSDKError, TimeoutError, ConnectionRefusedError, OSError) as e2:
                log.error(f"Command failed again after reconnect ({type(e2).__name__}).")

    def locked():
        return shared_state.get(arg, {}).get("locked", False)

    def hide_now():
        timer_holder["timer"] = None
        # Skip if the key went down again, or a toggle took over, during the delay.
        if locked() or pressed_state.get(key):
            return
        send(False)
        if arg in shared_state:
            shared_state[arg]["visible"] = False

    def on_press(event):
        if locked():
            return  # a toggle_source bound to this same source is active; ignore the hold
        if pressed_state.get(key):
            return  # ignore OS key-repeat while held
        pressed_state[key] = True
        cancel_pending()
        send(True)
        if arg in shared_state:
            shared_state[arg]["visible"] = True

    def on_release(event):
        pressed_state[key] = False
        if locked():
            return
        cancel_pending()
        delay = settings.get("release_delay_ms", 0) / 1000.0
        if delay <= 0:
            hide_now()
        else:
            t = threading.Timer(delay, hide_now)
            t.daemon = True
            timer_holder["timer"] = t
            t.start()

    return on_press, on_release


def main():
    if not log.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        log.addHandler(handler)

    try:
        obs_cfg, hotkeys, holds, settings = load_config(parse_cli())
    except ConfigError as e:
        log.error(str(e))
        sys.exit(1)

    if not hotkeys and not holds:
        log.error("No keybinds configured: add entries to [hotkeys]/[holds] or [map_hider] in config.ini.")
        sys.exit(1)

    cl_holder = {"cl": connect(obs_cfg)}

    # Any source targeted by both a toggle_source hotkey and a hold gets
    # shared lock state, so one can't fight the other.
    toggle_args = {
        value.split(":", 1)[1].strip()
        for value in hotkeys.values()
        if value.strip().startswith("toggle_source:")
    }
    hold_args = set(holds.values())
    shared_state = init_shared_state(cl_holder["cl"], toggle_args | hold_args)

    for combo, value in hotkeys.items():
        action = build_action(value, shared_state)
        if action is None:
            continue
        keyboard.add_hotkey(to_hotkey(combo), make_handler(cl_holder, obs_cfg, action))
        log.info(f"Registered hotkey: {combo} -> {value}")

    pressed_state = {}
    for key, arg in holds.items():
        on_press, on_release = make_hold_handlers(
            cl_holder, obs_cfg, key, arg, pressed_state, shared_state, settings
        )
        code = hold_key_code(key)
        keyboard.on_press_key(code, on_press)
        keyboard.on_release_key(code, on_release)
        log.info(f"Registered hold: {key} -> show/hide '{arg}'")

    log.info("Listening for hotkeys. Press ctrl+alt+esc to quit.")
    quit_event = threading.Event()
    keyboard.add_hotkey("ctrl+alt+esc", quit_event.set)

    try:
        while not quit_event.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        cl_holder["cl"].disconnect()
        log.info("Disconnected. Bye.")


if __name__ == "__main__":
    main()
