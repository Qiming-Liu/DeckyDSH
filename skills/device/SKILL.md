---
name: device
description: The handheld itself - its health (model, OS, battery health and draw, temperatures, CPU, memory, disks, network, recent errors, OS updates), its settings (volume and audio output, Bluetooth, Wi-Fi, power profile, time zone, Desktop Mode), and its apps (Flatpak, AppImage, Windows programs, Distrobox) and Decky plugins.
whenToUse: The player asks about battery, heat, fans, slowness, free space, what device or OS this is, whether something is wrong, why it crashed, or how to update; wants volume, headphones, Bluetooth, Wi-Fi, a power mode, the time zone or Desktop Mode changed; or wants an app or emulator installed, updated or removed, or asks about Decky plugins.
---

# Device

The system partition is read-only (SteamOS, Bazzite). Everything below works in the
home folder without root.

## Health (status.py)

`scripts/status.py [device|battery|thermal|cpu|memory|disks|network|all]` prints one
JSON snapshot from `/sys` and `/proc`. For how these changed over time, use the
`player-context` skill's `system` record.

- Battery `health_percent` (full over design capacity) under 80 is worn;
  battery hours ≈ remaining Wh / `draw_watts`.
- APU (`Tctl`, `edge`, `k10temp`, `amdgpu`) under 85 °C is normal under load, above
  95 °C throttles; battery above 45 °C is hot.
- The read-only system partition is left out of `disks` on purpose.
- Busy processes: `ps -eo pid,comm,%cpu,%mem --sort=-%cpu | head` (the sandbox sees
  only its own; ask to run it outside when the list looks empty).
- Errors this boot: `journalctl -p err -b --no-pager -n 50`; last boot after a crash:
  `journalctl -b -1 -p warning --no-pager -n 80`.

Updates, by `os_id` from `device`: `steamos` updates through Steam (Settings > System
> Check for updates; tell the player where). `bazzite` and other Fedora Atomic:
`ujust update` (system, Flatpaks and firmware; asks for the password; reboot to
apply). Never install system packages (`pacman`, `dnf`, `rpm-ostree install`).

## Settings

Most are also in Steam's Quick Access menu. Change what was asked, then say the new
value.

- Volume: `wpctl get-volume @DEFAULT_AUDIO_SINK@`, `wpctl set-volume
  @DEFAULT_AUDIO_SINK@ 40%` (at most 100%), `wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle`.
  Outputs: `wpctl status` (Sinks; `*` is the default), `wpctl set-default <id>`.
  Microphone: the same with `@DEFAULT_AUDIO_SOURCE@`.
- Bluetooth: `bluetoothctl devices Paired`. New device: ask the player to put it in
  pairing mode, `bluetoothctl --timeout 20 scan on`, then `pair`, `trust`, `connect
  <MAC>`; `disconnect` / `remove <MAC>` to drop it.
- Wi-Fi: `nmcli -t -f ACTIVE,SSID,SIGNAL dev wifi | grep ^yes`; nearby:
  `nmcli -f SSID,SIGNAL,SECURITY dev wifi list --rescan yes`; connect:
  `nmcli dev wifi connect "<SSID>" password "<password>"` (never repeat or store the
  password); forget: `nmcli con delete "<name>"`. Speed:
  `curl -o /dev/null -s -w "%{speed_download}\n" https://speed.cloudflare.com/__down?bytes=50000000`;
  latency: `ping -c 5 1.1.1.1`.
- Brightness: the `steam` skill's `steamclient.py brightness <0-100>`.
- Power: `powerprofilesctl get|list|set power-saver|balanced|performance` where it
  exists. TDP, GPU clock and FPS cap are in Steam's Quick Access performance tab; do
  not write power limits by hand.
- Time zone: `timedatectl` shows it; changing needs root (Steam's Settings > System
  has it).
- Desktop Mode: `steamos-session-select plasma` (or Steam's Power menu > Switch to
  Desktop). Warn that a running game closes and unsaved progress is lost.

## Apps

1. Per-user Flathub, once: `flatpak remote-add --user --if-not-exists flathub
   https://dl.flathub.org/repo/flathub.flatpakrepo`.
2. Find: `flatpak search <name>`. Install: `flatpak install --user -y
   --noninteractive flathub <id>` (large apps take minutes; say so).
3. Show it in Game Mode: `steamclient.py add-shortcut "<name>" /usr/bin/flatpak
   --options="run <id>"`.
4. Update: `flatpak update -y --noninteractive`, and again with `--user`. Remove:
   `flatpak uninstall --user -y <id>` (without `--user` for system apps), then
   `flatpak uninstall --unused -y`; the app's data is in `~/.var/app/<id>`.
5. List: `flatpak list --app --columns=name,application,installation`.

Common ids: `org.mozilla.firefox`, `com.discordapp.Discord`, `org.libretro.RetroArch`,
`net.pcsx2.PCSX2`, `org.DolphinEmu.dolphin-emu`, `info.cemu.Cemu`, `org.ppsspp.PPSSPP`,
`org.duckstation.DuckStation`, `com.vysp3r.ProtonPlus`, `com.heroicgameslauncher.hgl`
(Epic, GOG), `net.lutris.Lutris`, `com.github.Matoking.protontricks`,
`org.localsend.localsend_app`.

Other programs: a Windows `.exe` gets `add-shortcut` and `set-compat-tool <appid>
proton_experimental`; an AppImage goes to `~/Applications`, `chmod +x`, then
`add-shortcut`; Linux tools not on Flathub go in a Distrobox container when
`distrobox` exists (it downloads a full system image); Python tools in
`python3 -m venv ~/DeckyDSH/venv`, never `pip install` into the system.

## Decky plugins

- Installed: `ls ~/homebrew/plugins` (`plugin.json` name, `package.json` version).
- Logs: `~/homebrew/logs/<plugin>/` and `journalctl -u plugin_loader -n 100 --no-pager`.
- Install or update through the Decky store, not by copying files.
- `sudo systemctl restart plugin_loader` reloads every plugin, this chat included;
  ask first.
