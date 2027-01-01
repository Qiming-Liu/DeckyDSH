#!/usr/bin/env python3
"""Drive the running Steam client through its local CEF debugging port.

Decky Loader keeps Steam's remote debugging on 127.0.0.1:8080, so every Decky
device has it. Commands evaluate JavaScript in Steam's SharedJSContext, where
the SteamClient API lives. Only the Python standard library is used.

Usage: steamclient.py <command> [args]   (run with --help for the list)
Output is JSON on stdout; errors go to stderr with exit code 1.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import struct
import sys
import urllib.request
from pathlib import Path

PORT = int(os.environ.get("STEAM_CEF_PORT", "8080"))
TARGET = "SharedJSContext"


class SteamError(Exception):
    pass


def targets() -> list[dict]:
    """Steam's debuggable pages (SharedJSContext, Big Picture, Quick Access...)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=5) as response:
            return json.load(response)
    except OSError as error:
        raise SteamError(f"Steam is not running or its debugging port {PORT} is closed ({error})") from error


def _target_url() -> str:
    for target in targets():
        if target.get("title") == TARGET and target.get("webSocketDebuggerUrl"):
            return target["webSocketDebuggerUrl"]
    raise SteamError("Steam's SharedJSContext was not found; is Steam fully started?")


class _Socket:
    """The smallest WebSocket client CDP needs: masked text frames out, text frames in."""

    def __init__(self, url: str, timeout: float):
        rest = url.split("://", 1)[1]
        host_port, path = rest.split("/", 1)
        host, port = host_port.rsplit(":", 1)
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET /{path} HTTP/1.1\r\nHost: {host_port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        header = b""
        while b"\r\n\r\n" not in header:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise SteamError("Steam closed the debugging connection")
            header += chunk
        if b" 101 " not in header.split(b"\r\n", 1)[0]:
            raise SteamError("Steam refused the debugging connection")
        self.buffer = header.split(b"\r\n\r\n", 1)[1]

    def _read(self, size: int) -> bytes:
        while len(self.buffer) < size:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise SteamError("Steam closed the debugging connection")
            self.buffer += chunk
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data

    def send(self, text: str) -> None:
        payload = text.encode()
        mask = os.urandom(4)
        size = len(payload)
        if size < 126:
            head = struct.pack("!BB", 0x81, 0x80 | size)
        elif size < 65536:
            head = struct.pack("!BBH", 0x81, 0x80 | 126, size)
        else:
            head = struct.pack("!BBQ", 0x81, 0x80 | 127, size)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def receive(self) -> str:
        message = b""
        while True:
            first, second = self._read(2)
            size = second & 0x7F
            if size == 126:
                size = struct.unpack("!H", self._read(2))[0]
            elif size == 127:
                size = struct.unpack("!Q", self._read(8))[0]
            payload = self._read(size)
            opcode = first & 0x0F
            if opcode == 0x8:
                raise SteamError("Steam closed the debugging connection")
            if opcode in (0x1, 0x0, 0x2):
                message += payload
                if first & 0x80:
                    return message.decode("utf-8", "replace")

    def close(self) -> None:
        self.sock.close()


def evaluate(expression: str, timeout: float = 20) -> object:
    """Run an async JavaScript expression in SharedJSContext and return its JSON value."""
    ws = _Socket(_target_url(), timeout)
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {
            "expression": f"(async () => {{ {expression} }})()",
            "awaitPromise": True, "returnByValue": True}}))
        while True:
            reply = json.loads(ws.receive())
            if reply.get("id") == 1:
                break
    finally:
        ws.close()
    if "error" in reply:
        raise SteamError(reply["error"].get("message", "CDP error"))
    result = reply["result"]
    if "exceptionDetails" in result:
        details = result["exceptionDetails"]
        raise SteamError(details.get("exception", {}).get("description") or details.get("text", "JavaScript error"))
    return result["result"].get("value")


# Each command is JavaScript that returns a JSON-safe value. appStore and
# SteamClient are Steam's own globals in SharedJSContext.
APP = """
const app = appStore.GetAppOverviewByAppID(%(appid)d);
if (!app) throw new Error("No app with id %(appid)d in this Steam library");
"""


def js_running() -> str:
    return """
return (SteamUIStore?.RunningApps ?? []).map(a => ({appid: a.appid, name: a.display_name}));
"""


def js_info(appid: int) -> str:
    return APP % {"appid": appid} + """
const details = await new Promise(resolve => {
  const h = SteamClient.Apps.RegisterForAppDetails(app.appid, d => { h.unregister(); resolve(d); });
  setTimeout(() => resolve(null), 4000);
});
return {appid: app.appid, name: app.display_name,
  size_on_disk: Number(app.size_on_disk || 0), last_played: app.rt_last_time_played,
  minutes_played: app.minutes_playtime_forever, launch_options: details?.strLaunchOptions ?? null,
  compat_tool: details?.strCompatToolName ?? null, deck_compat: app.steam_deck_compat_category,
  shortcut: app.BIsShortcut?.() ?? false,
  installed: (app.per_client_data ?? []).some(c => c.installed)};
"""


def js_search(text: str) -> str:
    return f"""
const query = {json.dumps(text.lower())};
const apps = [...appStore.allApps].filter(a => a.display_name?.toLowerCase().includes(query)
  && (a.app_type === 1 || a.BIsShortcut?.()));
return apps.slice(0, 20).map(a => ({{appid: a.appid, name: a.display_name, non_steam: a.BIsShortcut?.() ?? false,
  installed: (a.per_client_data ?? []).some(c => c.installed)}}));
"""


def js_run(appid: int) -> str:
    return APP % {"appid": appid} + """
const gameId = app.BIsShortcut?.() ? app.m_gameid : String(app.appid);
SteamClient.Apps.RunGame(gameId, "", -1, 100);
return {started: app.display_name};
"""


def js_stop(appid: int) -> str:
    return APP % {"appid": appid} + """
SteamClient.Apps.TerminateApp(app.BIsShortcut?.() ? app.m_gameid : String(app.appid), false);
return {stopped: app.display_name};
"""


def js_set_launch(appid: int, options: str) -> str:
    return APP % {"appid": appid} + f"""
SteamClient.Apps.SetAppLaunchOptions(app.appid, {json.dumps(options)});
return {{appid: app.appid, launch_options: {json.dumps(options)}}};
"""


# A shell takes NAME=value as a variable only before the first command, so a new one goes
# in front of wrappers such as mangohud. A variable that is set already gets the new
# value instead of a second entry; DLL overrides are joined, as each game may need several.
EDIT_LAUNCH_JS = r"""function editLaunchOptions(old, before, after, remove) {
  let value = old;
  for (const part of remove) value = value.split(part).join("");
  const isVariable = part => /^[A-Za-z_][A-Za-z0-9_]*=/.test(part);
  // Without %command%, Steam passes the whole value to the game as arguments.
  const parts = value.includes("%command%") ? value.split("%command%") : ["", value];
  let head = parts[0].trim();
  const variables = [], wrappers = [];
  for (const part of before) {
    if (value.includes(part)) continue;
    if (!isVariable(part)) { wrappers.push(part); continue; }
    const name = part.slice(0, part.indexOf("="));
    const word = new RegExp(`(^|\\s)${name}=((?:"[^"]*"|'[^']*'|\\\\.|[^\\s"'\\\\])*)`);
    const found = head.match(word);
    if (!found) { variables.push(part); continue; }
    const plain = text => text.replace(/["']/g, "");
    const next = name === "WINEDLLOVERRIDES" ? `${name}="${plain(found[2])};${plain(part.slice(name.length + 1))}"` : part;
    head = head.replace(word, (_, space) => space + next);
  }
  head = [...variables, head, ...wrappers].filter(Boolean).join(" ");
  const tail = [parts.slice(1).join("%command%").trim(), ...after.filter(part => !value.includes(part))].filter(Boolean).join(" ");
  return head || tail ? [head, "%command%", tail].filter(Boolean).join(" ") : "";
}"""


def js_edit_launch(appid: int, before: list[str], after: list[str], remove: list[str]) -> str:
    """Change launch options in place, so existing entries are never retyped."""
    return APP % {"appid": appid} + EDIT_LAUNCH_JS + f"""
const details = await new Promise(resolve => {{
  const h = SteamClient.Apps.RegisterForAppDetails(app.appid, d => {{ h.unregister(); resolve(d); }});
  setTimeout(() => resolve(null), 4000);
}});
if (!details) throw new Error("Steam did not report this app's details");
const old = details.strLaunchOptions ?? "";
const value = editLaunchOptions(old, {json.dumps(before)}, {json.dumps(after)}, {json.dumps(remove)});
SteamClient.Apps.SetAppLaunchOptions(app.appid, value);
return {{appid: app.appid, old, new: value}};
"""


def js_set_compat(appid: int, tool: str) -> str:
    return APP % {"appid": appid} + f"""
SteamClient.Apps.SpecifyCompatTool(app.appid, {json.dumps(tool)});
return {{appid: app.appid, compat_tool: {json.dumps(tool) or None}}};
"""


def js_install(appid: int) -> str:
    return APP % {"appid": appid} + """
SteamClient.Installs.OpenInstallWizard([app.appid]);
return {install_dialog_opened: app.display_name};
"""


def js_uninstall(appid: int) -> str:
    return APP % {"appid": appid} + """
SteamClient.Installs.OpenUninstallWizard([app.appid], false);
return {uninstall_dialog_opened: app.display_name};
"""


def js_verify(appid: int) -> str:
    return APP % {"appid": appid} + """
SteamClient.Apps.VerifyApp(app.appid);
return {verifying: app.display_name};
"""


def js_add_shortcut(name: str, exe: str, start_dir: str, options: str) -> str:
    return f"""
const appid = await SteamClient.Apps.AddShortcut({json.dumps(name)}, {json.dumps(exe)}, {json.dumps(start_dir)}, {json.dumps(options)});
SteamClient.Apps.SetShortcutName(appid, {json.dumps(name)});
SteamClient.Apps.SetShortcutStartDir(appid, {json.dumps(start_dir)});
SteamClient.Apps.SetShortcutLaunchOptions(appid, {json.dumps(options)});
return {{appid, name: {json.dumps(name)}, exe: {json.dumps(exe)}, launch_options: {json.dumps(options)}}};
"""


def js_update_shortcut(appid: int, name, exe, start_dir, options) -> str:
    """Point a non-Steam game at a moved or renamed folder, or rename it, keeping its appid."""
    calls, changed = [], []
    for key, method, value in (("name", "SetShortcutName", name), ("exe", "SetShortcutExe", exe),
                               ("start_dir", "SetShortcutStartDir", start_dir),
                               ("launch_options", "SetShortcutLaunchOptions", options)):
        if value is not None:
            calls.append(f"SteamClient.Apps.{method}(app.appid, {json.dumps(value)});")
            changed.append(key)
    return APP % {"appid": appid} + """
if (!app.BIsShortcut?.()) throw new Error("Only non-Steam shortcuts can be changed this way");
""" + "\n".join(calls) + f"""
return {{appid: app.appid, changed: {json.dumps(changed)}}};
"""


def js_remove_shortcut(appid: int) -> str:
    return APP % {"appid": appid} + """
if (!app.BIsShortcut?.()) throw new Error("Only non-Steam shortcuts can be removed this way");
SteamClient.Apps.RemoveShortcut(app.appid);
return {removed: app.display_name};
"""


def js_brightness(percent: int) -> str:
    return f"""
SteamClient.System.Display.SetBrightness({max(0, min(100, percent)) / 100});
return {{brightness_percent: {max(0, min(100, percent))}}};
"""


def js_power(action: str) -> str:
    method = {"suspend": "SuspendPC", "restart": "RestartPC", "shutdown": "ShutdownPC"}[action]
    return f"""
SteamClient.System.{method}();
return {{requested: {json.dumps(action)}}};
"""


def js_notify(title: str, body: str) -> str:
    return f"""
const toaster = window.DeckyPluginLoader?.toaster;
if (!toaster) throw new Error("Decky's toaster is not available");
toaster.toast({{title: {json.dumps(title)}, body: {json.dumps(body)}}});
return {{shown: true}};
"""


def quoted(path):
    """Steam keeps shortcut paths in double quotes so spaces survive."""
    return None if path is None else '"' + path.strip('"') + '"'


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Control the running Steam client.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("running", help="games running now")
    for action in ("suspend", "restart", "shutdown"):
        sub.add_parser(action, help=f"{action} the device the way Steam does")
    sub.add_parser("brightness", help="set screen brightness, 0-100").add_argument("percent", type=int)
    for name, help_text in (("info", "app details incl. launch options and Proton"), ("run", "launch a game"),
                            ("stop", "force-quit a running game"), ("install", "open Steam's install dialog"),
                            ("uninstall", "open Steam's uninstall dialog"), ("verify", "verify game files")):
        sub.add_parser(name, help=help_text).add_argument("appid", type=int)
    search = sub.add_parser("search", help="find apps in the library by name")
    search.add_argument("text")
    launch = sub.add_parser("set-launch-options", help="replace an app's launch options ('' clears)")
    launch.add_argument("appid", type=int)
    launch.add_argument("options")
    edit = sub.add_parser("edit-launch-options", help="add or remove parts of the launch options, keeping the rest")
    edit.add_argument("appid", type=int)
    edit.add_argument("--before", action="append", default=[], help="put before %%command%% (env vars, wrappers)")
    edit.add_argument("--after", action="append", default=[], help="put after %%command%% (game arguments)")
    edit.add_argument("--remove", action="append", default=[], help="remove this exact text")
    compat = sub.add_parser("set-compat-tool", help="force a Proton version ('' restores the default)")
    compat.add_argument("appid", type=int)
    compat.add_argument("tool")
    add = sub.add_parser("add-shortcut", help="add a program to the Steam library as a non-Steam game")
    add.add_argument("name")
    add.add_argument("exe", help="absolute path of the program or .exe")
    add.add_argument("--start-dir", default="")
    add.add_argument("--options", default="", help="launch options")
    sub.add_parser("remove-shortcut", help="remove a non-Steam game from the library").add_argument("appid", type=int)
    update = sub.add_parser("update-shortcut", help="rename a non-Steam game or point it at a moved folder")
    update.add_argument("appid", type=int)
    update.add_argument("--name")
    update.add_argument("--exe", help="new program path")
    update.add_argument("--start-dir")
    update.add_argument("--options", help="new launch options")
    notify = sub.add_parser("notify", help="show a Decky toast")
    notify.add_argument("title")
    notify.add_argument("body")
    args = parser.parse_args(argv)

    scripts = {
        "running": js_running, "brightness": lambda: js_brightness(args.percent),
        "suspend": lambda: js_power("suspend"), "restart": lambda: js_power("restart"),
        "shutdown": lambda: js_power("shutdown"),
        "info": lambda: js_info(args.appid), "run": lambda: js_run(args.appid), "stop": lambda: js_stop(args.appid),
        "install": lambda: js_install(args.appid), "uninstall": lambda: js_uninstall(args.appid),
        "verify": lambda: js_verify(args.appid),
        "search": lambda: js_search(args.text),
        "set-launch-options": lambda: js_set_launch(args.appid, args.options),
        "edit-launch-options": lambda: js_edit_launch(args.appid, args.before, args.after, args.remove),
        "set-compat-tool": lambda: js_set_compat(args.appid, args.tool),
        "notify": lambda: js_notify(args.title, args.body),
        # AddShortcut quotes the program path itself; the start folder is set quoted afterwards.
        "add-shortcut": lambda: js_add_shortcut(args.name, args.exe.strip('"'),
                                                quoted(args.start_dir or str(Path(args.exe.strip('"')).parent)), args.options),
        "remove-shortcut": lambda: js_remove_shortcut(args.appid),
        "update-shortcut": lambda: js_update_shortcut(args.appid, args.name, quoted(args.exe), quoted(args.start_dir), args.options),
    }
    try:
        value = evaluate(scripts[args.command]())
    except SteamError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(value, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
