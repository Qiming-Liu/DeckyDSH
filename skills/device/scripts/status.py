#!/usr/bin/env python3
"""One snapshot of the handheld: model, OS, battery, temperatures, CPU, memory, disks, network.

Reads /sys and /proc plus a few standard tools; changes nothing.
Usage: status.py [section ...]   sections: device battery thermal cpu memory disks network all (default all)
Output is JSON on stdout.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


def read(path: str | Path, default: str = "") -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return default


def run(*argv: str, timeout: float = 5) -> str:
    if not shutil.which(argv[0]):
        return ""
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def os_release() -> dict:
    values = {}
    for line in read("/etc/os-release").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value.strip('"')
    return values


def device() -> dict:
    release = os_release()
    uptime = float(read("/proc/uptime", "0 0").split()[0])
    return {
        "vendor": read("/sys/class/dmi/id/sys_vendor"), "model": read("/sys/class/dmi/id/product_name"),
        "board": read("/sys/class/dmi/id/board_name"),
        "os": release.get("PRETTY_NAME") or release.get("NAME"), "os_id": release.get("ID"),
        "os_version": release.get("VERSION_ID") or release.get("VERSION"), "build": release.get("BUILD_ID"),
        "variant": release.get("VARIANT_ID"), "kernel": os.uname().release,
        "uptime_hours": round(uptime / 3600, 1),
    }


def battery() -> list[dict]:
    result = []
    for supply in sorted(Path("/sys/class/power_supply").glob("*")):
        kind = read(supply / "type")
        if kind != "Battery" or read(supply / "scope") == "Device":
            continue
        full = read(supply / "energy_full") or read(supply / "charge_full")
        design = read(supply / "energy_full_design") or read(supply / "charge_full_design")
        now_power = read(supply / "power_now")
        result.append({
            "name": supply.name, "percent": int(read(supply / "capacity", "0") or 0), "status": read(supply / "status"),
            "health_percent": round(int(full) / int(design) * 100) if full and design and int(design) else None,
            "cycles": int(read(supply / "cycle_count", "0") or 0) or None,
            "draw_watts": round(int(now_power) / 1e6, 1) if now_power.isdigit() else None,
        })
    # Controllers and headsets that report a battery (Bluetooth, USB).
    peripherals = []
    for supply in sorted(Path("/sys/class/power_supply").glob("*")):
        if read(supply / "scope") == "Device":
            peripherals.append({"name": read(supply / "model_name") or supply.name,
                                "percent": int(read(supply / "capacity", "0") or 0) or None, "status": read(supply / "status")})
    if peripherals:
        result.append({"peripherals": peripherals})
    return result


def thermal() -> list[dict]:
    result = []
    for hwmon in sorted(Path("/sys/class/hwmon").glob("hwmon*")):
        name = read(hwmon / "name")
        for sensor in sorted(hwmon.glob("temp*_input")):
            value = read(sensor)
            if value.lstrip("-").isdigit():
                label = read(sensor.with_name(sensor.name.replace("_input", "_label"))) or sensor.name.split("_")[0]
                result.append({"chip": name, "sensor": label, "celsius": round(int(value) / 1000, 1)})
        for fan in sorted(hwmon.glob("fan*_input")):
            value = read(fan)
            if value.isdigit():
                result.append({"chip": name, "sensor": fan.name.split("_")[0], "rpm": int(value)})
        for power in sorted(hwmon.glob("power*_average")) + sorted(hwmon.glob("power*_input")):
            value = read(power)
            if value.isdigit():
                result.append({"chip": name, "sensor": power.name.split("_")[0], "watts": round(int(value) / 1e6, 1)})
    return result


def cpu() -> dict:
    def sample():
        fields = [int(v) for v in read("/proc/stat").splitlines()[0].split()[1:]]
        return sum(fields), fields[3] + fields[4]
    total1, idle1 = sample()
    time.sleep(0.3)
    total2, idle2 = sample()
    busy = 100 * (1 - (idle2 - idle1) / max(1, total2 - total1))
    model = next((line.split(":", 1)[1].strip() for line in read("/proc/cpuinfo").splitlines() if line.startswith("model name")), "")
    freqs = [int(read(f)) for f in Path("/sys/devices/system/cpu").glob("cpu[0-9]*/cpufreq/scaling_cur_freq") if read(f).isdigit()]
    gpu_level = next((read(p) for p in Path("/sys/class/drm").glob("card*/device/power_dpm_force_performance_level")), None)
    profile = run("powerprofilesctl", "get") or read("/sys/firmware/acpi/platform_profile") or None
    return {"model": model, "cores": os.cpu_count(), "busy_percent": round(busy), "load_average": os.getloadavg(),
            "max_mhz_now": round(max(freqs) / 1000) if freqs else None, "power_profile": profile,
            "gpu_performance_level": gpu_level}


def memory() -> dict:
    info = {}
    for line in read("/proc/meminfo").splitlines():
        key, value = line.split(":", 1)
        info[key] = int(value.split()[0]) * 1024
    return {"total_bytes": info.get("MemTotal"), "available_bytes": info.get("MemAvailable"),
            "swap_total_bytes": info.get("SwapTotal"), "swap_free_bytes": info.get("SwapFree")}


def disks() -> list[dict]:
    seen, result = set(), []
    home = str(Path.home())
    points = ["/", home]
    for line in read("/proc/mounts").splitlines():
        parts = line.split()
        if len(parts) > 2 and parts[1].startswith(("/run/media", "/media", "/mnt")):
            points.append(parts[1].replace("\\040", " "))
    for point in points:
        try:
            stat = os.statvfs(point)
        except OSError:
            continue
        key = (stat.f_blocks, stat.f_bfree)
        # SteamOS and Bazzite mount the system read-only and always full; it is not the player's space.
        if key in seen or (point == "/" and stat.f_flag & os.ST_RDONLY):
            continue
        seen.add(key)
        total, free = stat.f_blocks * stat.f_frsize, stat.f_bavail * stat.f_frsize
        result.append({"mount": point, "total_bytes": total, "free_bytes": free,
                       "used_percent": round(100 * (1 - free / total)) if total else None,
                       "read_only": bool(stat.f_flag & os.ST_RDONLY)})
    return result


def network() -> dict:
    devices = run("nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "dev")
    wifi = run("nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL,FREQ,SECURITY", "dev", "wifi")
    addresses = run("ip", "-4", "-br", "addr")
    return {"devices": [dict(zip(("device", "type", "state", "connection"), line.split(":", 3))) for line in devices.splitlines()],
            "wifi_connected": [dict(zip(("ssid", "signal", "freq", "security"), line.split(":")[1:5]))
                               for line in wifi.splitlines() if line.startswith("yes:")],
            "ipv4": [line.split() for line in addresses.splitlines() if not line.startswith("lo")]}


SECTIONS = {"device": device, "battery": battery, "thermal": thermal, "cpu": cpu, "memory": memory,
            "disks": disks, "network": network}


def main(argv: list[str]) -> int:
    wanted = [s for s in argv if s != "all"] or list(SECTIONS)
    unknown = [s for s in wanted if s not in SECTIONS]
    if unknown:
        print(f"error: unknown section {', '.join(unknown)}; use {' '.join(SECTIONS)} or all", file=sys.stderr)
        return 1
    print(json.dumps({name: SECTIONS[name]() for name in wanted}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
