#!/usr/bin/env python3
"""Work out how a game is built and where its settings and saves are, then open saves for editing.

`inspect <game folder>` names the engine (Unity, Unreal, RPG Maker MV/MZ/VX,
Ren'Py, GameMaker, Godot...) and lists config, data and save-like files, newest
first. `decode` / `encode` turn RPG Maker MV (.rpgsave) and MZ (.rmmzsave) saves
into JSON and back, so values such as max HP or gold can be changed.

Usage: gamefiles.py inspect <dir> | decode <save> [<out.json>] | encode <json> <save>
Output is JSON on stdout; errors go to stderr with exit code 1.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import zlib
from pathlib import Path

# --- LZString (compressToBase64 / decompressFromBase64), as RPG Maker MV uses it ---

KEY = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="


def _compress(text: str, bits: int, char) -> str:
    dictionary: dict[str, int] = {}
    to_create: set[str] = set()
    w = ""
    enlarge_in = 2
    dict_size = 3
    num_bits = 2
    data: list[str] = []
    value = 0
    position = 0

    def write(v: int, count: int) -> None:
        nonlocal value, position
        for _ in range(count):
            value = (value << 1) | (v & 1)
            if position == bits - 1:
                position = 0
                data.append(char(value))
                value = 0
            else:
                position += 1
            v >>= 1

    def emit(word: str) -> None:
        nonlocal enlarge_in, num_bits
        if word in to_create:
            code = ord(word[0])
            if code < 256:
                write(0, num_bits)
                write(code, 8)
            else:
                write(1, num_bits)
                write(code, 16)
            enlarge_in -= 1
            if enlarge_in == 0:
                enlarge_in = 2 ** num_bits
                num_bits += 1
            to_create.discard(word)
        else:
            write(dictionary[word], num_bits)
        enlarge_in -= 1
        if enlarge_in == 0:
            enlarge_in = 2 ** num_bits
            num_bits += 1

    for c in text:
        if c not in dictionary:
            dictionary[c] = dict_size
            dict_size += 1
            to_create.add(c)
        wc = w + c
        if wc in dictionary:
            w = wc
        else:
            emit(w)
            dictionary[wc] = dict_size
            dict_size += 1
            w = c
    if w:
        emit(w)
    write(2, num_bits)
    while True:
        value <<= 1
        if position == bits - 1:
            data.append(char(value))
            break
        position += 1
    return "".join(data)


def _utf16_units(text: str) -> str:
    """JavaScript strings are UTF-16: characters outside the BMP count as two units."""
    data = text.encode("utf-16-le", "surrogatepass")
    return "".join(chr(int.from_bytes(data[i:i + 2], "little")) for i in range(0, len(data), 2))


def _from_utf16_units(units: str) -> str:
    return units.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def lz_compress_base64(text: str) -> str:
    out = _compress(_utf16_units(text), 6, lambda v: KEY[v])
    return out + "=" * (-len(out) % 4)


def lz_decompress_base64(data: str) -> str:
    data = data.strip()
    values = [KEY.index(c) for c in data if c in KEY[:64]]
    reset = 32
    dictionary: dict[int, str] = {0: "0", 1: "1", 2: "2"}
    enlarge_in, dict_size, num_bits = 4, 4, 3
    index = 0
    val = values[0] if values else 0
    position = reset
    index = 1

    def read(count: int) -> int:
        nonlocal val, position, index
        bits, power = 0, 1
        for _ in range(count):
            resb = val & position
            position >>= 1
            if position == 0:
                position = reset
                val = values[index] if index < len(values) else 0
                index += 1
            bits |= power if resb else 0
            power <<= 1
        return bits

    kind = read(2)
    if kind == 2:
        return ""
    c = chr(read(8 if kind == 0 else 16))
    dictionary[3] = c
    w = c
    result = [c]
    while True:
        if index > len(values) + 1:
            return _from_utf16_units("".join(result))
        code = read(num_bits)
        if code in (0, 1):
            dictionary[dict_size] = chr(read(8 if code == 0 else 16))
            dict_size += 1
            code = dict_size - 1
            enlarge_in -= 1
        elif code == 2:
            return _from_utf16_units("".join(result))
        if enlarge_in == 0:
            enlarge_in = 2 ** num_bits
            num_bits += 1
        if code in dictionary:
            entry = dictionary[code]
        elif code == dict_size:
            entry = w + w[0]
        else:
            raise ValueError("corrupt LZString data")
        result.append(entry)
        dictionary[dict_size] = w + entry[0]
        dict_size += 1
        enlarge_in -= 1
        w = entry
        if enlarge_in == 0:
            enlarge_in = 2 ** num_bits
            num_bits += 1


# --- RPG Maker MZ: pako deflate, written as a UTF-8 string of byte values ------------

def mz_decode(raw: bytes) -> str:
    return zlib.decompress(bytes(ord(c) for c in raw.decode("utf-8"))).decode("utf-8")


def mz_encode(text: str) -> bytes:
    return "".join(chr(b) for b in zlib.compress(text.encode("utf-8"), 1)).encode("utf-8")


# --- Engine detection ----------------------------------------------------------------

def detect(root: Path) -> list[str]:
    names = {p.name.lower() for p in root.iterdir()} if root.is_dir() else set()
    found = []

    def has(*patterns: str) -> bool:
        return any(next(root.rglob(p), None) is not None for p in patterns)
    if "unityplayer.dll" in names or has("*_Data/globalgamemanagers", "UnityPlayer.so"):
        found.append("Unity" + (" (IL2CPP)" if has("GameAssembly.dll") else " (Mono: Assembly-CSharp.dll can be modded)"))
    if has("*.pak") and (has("Engine/Binaries") or has("*-Win64-Shipping.exe")):
        found.append("Unreal Engine")
    if has("www/js/rpg_core.js") or has("js/rpg_core.js"):
        found.append("RPG Maker MV")
    if has("js/rmmz_core.js") or has("www/js/rmmz_core.js"):
        found.append("RPG Maker MZ")
    if has("*.rgss3a", "*.rgss2a", "*.rgssad"):
        found.append("RPG Maker VX/XP (RGSS)")
    if has("renpy") or has("*.rpa") or has("*.rpyc"):
        found.append("Ren'Py")
    if "data.win" in names or has("data.win"):
        found.append("GameMaker")
    if has("*.pck") and has("*.exe"):
        found.append("Godot (likely)")
    if has("nw.dll", "package.nw"):
        found.append("NW.js")
    return found or ["unknown"]


INTERESTING = (".ini", ".cfg", ".json", ".xml", ".yaml", ".yml", ".txt", ".sav", ".save", ".rpgsave", ".rmmzsave",
               ".dat", ".es3", ".bin", ".config", ".lua", ".csv")


def interesting_files(root: Path, limit: int = 40) -> list[dict]:
    files = []
    for dirpath, dirs, names in os.walk(root, onerror=lambda _e: None):
        dirs[:] = [d for d in dirs if d.lower() not in ("engine", "__pycache__", "jre", "redist", "_commonredist", "dotnet")]
        for name in names:
            if name.lower().endswith(INTERESTING):
                path = Path(dirpath) / name
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if stat.st_size < 50_000_000:
                    files.append((stat.st_mtime, path, stat.st_size))
    files.sort(reverse=True)
    return [{"path": str(p), "size": s, "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(m))} for m, p, s in files[:limit]]


def cmd_inspect(args) -> dict:
    root = Path(args.dir).expanduser()
    if not root.is_dir():
        raise SystemExit(f"error: not a folder: {root}")
    return {"folder": str(root), "engine": detect(root), "files": interesting_files(root)}


def cmd_decode(args) -> dict:
    path = Path(args.save).expanduser()
    raw = path.read_bytes()
    if path.suffix == ".rmmzsave":
        text = mz_decode(raw)
    else:
        text = lz_decompress_base64(raw.decode("ascii", "replace"))
    data = json.loads(text)
    out = Path(args.out).expanduser() if args.out else path.with_suffix(path.suffix + ".json")
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"json": str(out), "top_level_keys": list(data)[:20] if isinstance(data, dict) else None,
            "hint": "Party stats are under actors._data[<id>] (_hp, _mp, _paramPlus = [mhp, mmp, atk, def, mat, mdf, agi, luk]); gold is party._gold."}


def cmd_encode(args) -> dict:
    source = Path(args.json).expanduser()
    target = Path(args.save).expanduser()
    text = json.dumps(json.loads(source.read_text(encoding="utf-8")), ensure_ascii=False, separators=(",", ":"))
    data = mz_encode(text) if target.suffix == ".rmmzsave" else lz_compress_base64(text).encode("ascii")
    if target.exists():
        backup = target.with_name(target.name + f".bak-{time.strftime('%Y%m%d-%H%M%S')}")
        backup.write_bytes(target.read_bytes())
    else:
        backup = None
    target.write_bytes(data)
    check = mz_decode(data) if target.suffix == ".rmmzsave" else lz_decompress_base64(data.decode("ascii"))
    if json.loads(check) != json.loads(text):
        raise SystemExit("error: the written save does not read back the same; restore the .bak file")
    return {"save": str(target), "previous_copy": str(backup) if backup else None}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Find a game's engine, settings and saves; edit RPG Maker saves.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("inspect", help="engine and config/save-like files of a game folder").add_argument("dir")
    decode = sub.add_parser("decode", help="RPG Maker MV/MZ save to JSON")
    decode.add_argument("save")
    decode.add_argument("out", nargs="?")
    encode = sub.add_parser("encode", help="JSON back to an RPG Maker MV/MZ save (keeps a .bak copy)")
    encode.add_argument("json")
    encode.add_argument("save")
    args = parser.parse_args(argv)
    try:
        result = {"inspect": cmd_inspect, "decode": cmd_decode, "encode": cmd_encode}[args.command](args)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
