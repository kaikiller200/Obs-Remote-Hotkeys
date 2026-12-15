# OBS Remote Hotkeys

Turns keypresses on this PC into OBS actions on a second PC, over obs-websocket.

## Quick start (3 steps)

1. **OBS PC:** turn on the websocket server and open its port (see "Setup on the OBS PC" below).
2. **Gaming PC (the one you press keys on):** extract this zip, then double-click **`install.bat`**.
3. Open **OBS Remote Hotkeys** from the Desktop or Start Menu, enter the OBS PC's IP, port and password, and click **Save && Connect**.

## Installing

`install.bat` does everything for you. No admin rights needed, and you don't install any Python packages yourself:

- It looks for Python and, if it's missing, installs Python 3.12 for your user with `winget` (built into Windows 10/11).
- It builds the app in a temporary folder, installs it to `%LOCALAPPDATA%\OBSRemoteHotkeys`, and adds Start Menu + Desktop shortcuts and an entry under Windows Settings > Apps.
- Running it again updates the app and **keeps your existing `config.ini`**.

You need an internet connection while it runs, because it downloads the build tools. Afterwards the installed app runs on its own and needs no Python.

**Uninstall:** Windows Settings > Apps > OBS Remote Hotkeys, or run `uninstall.bat` from the install folder. It asks whether to keep your `config.ini`.

### MSI installer (no Python at all on your PC)

`Package.wxs` (WiX) plus `.github/workflows/build-installer.yml` build a standard Windows installer, `OBS-Remote-Hotkeys.msi`, with a setup wizard (welcome, notice, install folder, progress, finish). It installs per user, so no admin rights are needed, adds Start Menu and Desktop shortcuts, and appears under Windows Settings > Apps.

To get it:
1. Create a GitHub repository and upload the contents of this folder (the `.github` folder included).
2. Open the repository's **Actions** tab, choose **Build MSI installer**, and click **Run workflow**.
3. When it finishes, download the **msi** artifact, unzip it, and double-click `OBS-Remote-Hotkeys.msi`.

Close the app before updating it. Your `config.ini` is never overwritten on update and is left in the install folder on uninstall.

## Setup on the OBS PC (PC2)

1. In OBS: **Tools → obs-websocket Settings**.
2. Enable the WebSocket server.
3. Note the **Server Port** (default `4455`) and **Server Password**.
4. Allow that port through Windows Firewall on the OBS PC. In an **administrator** Command Prompt on that PC:
   `netsh advfirewall firewall add rule name="OBS WebSocket" dir=in action=allow protocol=TCP localport=4455`
5. Find that PC's IP address with `ipconfig` (the IPv4 address, e.g. `192.168.1.50`). Both PCs must be on the same network.

You do **not** need to load the `Shadow map hider.lua` script in OBS. This app controls the source directly, so it replaces that script. Having both loaded is harmless but redundant.

## Configure

**Connection (host/port/password):** enter these directly in the app window —
no console, no raw text file required for this part. The IP and password
fields are masked by default (shown as `*`); tick "Show" to verify what
you typed. Clicking "Save && Connect" writes these into `config.ini` and
connects.

**Hotkeys and holds:** still configured by editing `config.ini` directly
(plain text, no code):

```ini
[hotkeys]
ctrl+alt+1 = scene:Scene 1
ctrl+alt+r = start_record

[holds]
g = Nested - Map hide/Map hider
```

See the comments inside `config.ini` for all supported action types.
Edit this before launching the app, or edit it and click "Save && Connect"
again to reload.

## Map hider settings (in the app window)

- **Scene / Source:** the exact names in OBS (case-sensitive).
- **Hold key:** shown while held, hidden on release. Click **Listen**, then press the key you want. It's saved with its scan code (e.g. `f1[59]`), so function keys work regardless of key names or layout.
- **Toggle key:** press once to show and lock it on (the hold key is ignored meanwhile), press again to hide. Combos like `ctrl+f1[59]` work here (modifiers by name, main key by code).
- **Release delay (ms):** how long the source stays visible after you let go of the hold key. `0` = instant. Pressing the key again during the delay cancels the hide. Changes apply immediately, even while running.
- Clear a key box to disable that binding. Key/scene/source changes apply on the next **Save && Connect** (press **Stop** first to edit them).

## Running under the script hub

Without `SCRIPT_HUB=1` in the environment everything works exactly as before. Under the hub, settings resolve in this order: **command-line argument / value typed in the window > hub environment > config.ini > a clear error** (it never asks you to type anything in a console).

- **OBS PC address:** `--host`, else `SCRIPT_HUB_OTHER_IP`, else the hub's peer list (`SCRIPT_HUB_PEERS`) by name or role, else `host` in config.ini. With more than one other PC, pick one with `--target-name` / `--target-role` or `target_name` / `target_role` under `[obs]`.
- **Port:** `--port`, else `port` in config.ini (default 4455). Port 5055 is the hub's own link, so the app refuses it.
- **Password:** this is OBS's own websocket password (`--password`, the window, or config.ini). If none is set, the hub's shared secret is tried, so you can set OBS's websocket password to that secret and leave the field blank. The secret is never logged or printed.
- The app opens no listening port of its own, so there is nothing to authenticate on the way in. It only connects out to OBS, and it keeps retrying if OBS is down, restarts or drops the connection.
- The log shows where each setting came from, never the address or password themselves.
- The environment is read once at startup. If the hub's peer list changes while running, press Stop then Save && Connect (or restart) to pick it up.

**Not encrypted:** obs-websocket traffic is plain `ws://`. Its login is a challenge/response, so the password itself isn't sent in the clear, but every command (scene, source and key actions) is readable on the network. Only use it on a network you trust.

## Run

Open **OBS Remote Hotkeys** from the Desktop or Start Menu shortcut. A small window opens — no console
appears. Enter the OBS PC's IP, port, and password, click
"Save && Connect", and watch the log pane at the bottom for status and
each hotkey press. Click "Stop" to disconnect and unregister hotkeys, or
just close the window.

## Notes

- Windows may show a SmartScreen warning for an unsigned exe you built
  yourself — click "More info" → "Run anyway".
- Global hotkey capture occasionally needs the app "Run as administrator"
  if another app is running elevated and swallowing the keys first.
- If you want it to start automatically, put a shortcut to the `.exe` in
  `shell:startup`.

## Troubleshooting

| What you see | What to check |
|---|---|
| Log keeps repeating `Could not connect to OBS (TimeoutError)` | Wrong IP or port, websocket server not enabled in OBS, or the OBS PC's firewall. From the gaming PC, run PowerShell `Test-NetConnection <OBS PC IP> -Port 4455`; `TcpTestSucceeded : False` means it's the network or firewall. |
| `Could not connect ... (OBSSDKError)` | Wrong websocket password. |
| Connects, but the map hider does nothing | Scene and Source names must match OBS exactly (case-sensitive), and the source must be directly inside that scene. |
| A key doesn't react | Click **Listen** and re-capture it. If another program runs as administrator, start this app with "Run as administrator". |
| `install.bat` says the build failed | Scroll up for the first error. Usually no internet, or antivirus blocking pip/PyInstaller; allow it and run again. |
| Windows SmartScreen warns about the app | It's unsigned because you built it yourself. Click "More info", then "Run anyway". |

The traffic between the PCs is not encrypted, so only use this on a network you trust.
