import argparse
import json
import importlib.util
import os
import re
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agent_context

SKILLS = Path(agent_context.SKILLS_DIR)


def load_script(skill: str, name: str):
    spec = importlib.util.spec_from_file_location(f"skill_{name}", SKILLS / skill / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


library = load_script("steam", "library")
saves = load_script("game-files", "saves")


def binary_shortcuts(entries):
    """shortcuts.vdf as Steam writes it: nested maps of strings and ints."""
    def string(key, value):
        return b"\x01" + key.encode() + b"\0" + value.encode() + b"\0"

    def number(key, value):
        return b"\x02" + key.encode() + b"\0" + struct.pack("<I", value)
    body = b""
    for index, (appid, name, exe) in enumerate(entries):
        body += b"\x00" + str(index).encode() + b"\0" + number("appid", appid) + string("AppName", name) + string("Exe", exe) + b"\x08"
    return b"\x00shortcuts\0" + body + b"\x08\x08"


class SkillFilesTest(unittest.TestCase):
    def test_every_skill_has_valid_frontmatter_and_its_scripts_exist(self):
        names = []
        for skill in sorted(SKILLS.glob("*/SKILL.md")):
            text = skill.read_text(encoding="utf-8")
            meta = agent_context._frontmatter(text)
            self.assertEqual(meta.get("name"), skill.parent.name, skill)
            self.assertRegex(meta["name"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
            self.assertTrue(meta.get("description"), skill)
            for script in re.findall(r"`scripts/([\w.]+\.py)", text):
                self.assertTrue((skill.parent / "scripts" / script).is_file(), f"{skill}: {script}")
            names.append(meta["name"])
        self.assertGreaterEqual(len(names), 6)
        # Skills point at each other by name; every name they mention must exist.
        for skill in SKILLS.glob("*/SKILL.md"):
            for other in re.findall(r"`([a-z]+(?:-[a-z]+)+)` skill", skill.read_text(encoding="utf-8")):
                self.assertIn(other, names, f"{skill} mentions {other}")

    def test_every_script_and_subcommand_prints_its_help(self):
        import subprocess
        import sys
        for script in sorted(SKILLS.glob("*/scripts/*.py")):
            if script.name == "status.py":
                continue  # Takes section names, not subcommands.
            usage = subprocess.run([sys.executable, str(script), "--help"], capture_output=True, text=True)
            self.assertEqual(usage.returncode, 0, f"{script}: {usage.stderr}")
            commands = re.search(r"\{([\w,-]+)\}", usage.stdout).group(1).split(",")
            for command in commands:
                result = subprocess.run([sys.executable, str(script), command, "--help"], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, f"{script} {command}: {result.stderr}")

    def test_instructions_list_the_skills_and_leave_no_placeholder(self):
        text = agent_context.render("/home/deck/DeckyDSH")
        self.assertIn("`steam`", text)
        self.assertIn("/home/deck/DeckyDSH", text)
        self.assertNotRegex(text, r"\{(skills|device|workspace|os_line|notes|style)\}")
        self.assertIn("(nothing yet)", text)

    def test_the_players_notes_go_into_the_instructions_as_written(self):
        workspace = Path(tempfile.mkdtemp())
        (workspace / "player-notes.md").write_text("- Plays Hades, likes {device} short answers\n", encoding="utf-8")
        text = agent_context.render(str(workspace))
        self.assertIn("- Plays Hades, likes {device} short answers", text)
        (workspace / "player-notes.md").write_text("- line\n" * 2000, encoding="utf-8")
        self.assertIn("(cut here;", agent_context.render(str(workspace)))


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()) / "Steam"
        apps = self.root / "steamapps"
        (apps / "common" / "Hades").mkdir(parents=True)
        (apps / "libraryfolders.vdf").write_text(
            '"libraryfolders"\n{\n "0"\n {\n  "path" "%s"\n  "apps" { "1145360" "100" }\n }\n}\n' % self.root, encoding="utf-8")
        (apps / "appmanifest_1145360.acf").write_text(
            '"AppState"\n{\n "appid" "1145360"\n "name" "Hades"\n "StateFlags" "4"\n "installdir" "Hades"\n "SizeOnDisk" "15000000000"\n}\n',
            encoding="utf-8")
        (apps / "appmanifest_1493710.acf").write_text(
            '"AppState"\n{\n "appid" "1493710"\n "name" "Proton Experimental"\n "StateFlags" "4"\n "installdir" "Proton - Experimental"\n}\n',
            encoding="utf-8")
        for appid in ("1145360", "999", "3000000000"):
            (apps / "compatdata" / appid / "pfx").mkdir(parents=True)
        (apps / "compatdata" / "999" / "pfx" / "user.reg").write_bytes(b"x" * 10)
        user = self.root / "userdata" / "12345" / "config"
        user.mkdir(parents=True)
        (user / "localconfig.vdf").write_text(
            '"UserLocalConfigStore"\n{\n "Software"\n {\n  "Valve"\n  {\n   "Steam"\n   {\n    "apps"\n    {\n'
            '     "1145360" { "LastPlayed" "1700000000" "Playtime" "600" }\n    }\n   }\n  }\n }\n}\n', encoding="utf-8")
        (user / "shortcuts.vdf").write_bytes(binary_shortcuts([(3000000000, "Slay the Spire 2", '"/games/sts2.exe"')]))

    def run_command(self, name, **options):
        args = argparse.Namespace(**options)
        return library.COMMANDS[name][0](self.root, args)

    def test_games_hide_tools_and_merge_playtime(self):
        games = self.run_command("games", all=False, sort="recent")
        self.assertEqual([g["name"] for g in games], ["Hades"])
        self.assertEqual((games[0]["minutes_played"], games[0]["last_played"]), (600, 1700000000))
        self.assertEqual(len(self.run_command("games", all=True, sort="size")), 2)

    def test_non_steam_shortcuts_are_read_from_the_binary_file(self):
        shortcuts = self.run_command("shortcuts")
        self.assertEqual(shortcuts[0]["name"], "Slay the Spire 2")
        self.assertEqual(shortcuts[0]["appid"], 3000000000)
        self.assertEqual(self.run_command("find", text="slay")["non_steam"][0]["appid"], 3000000000)

    def test_leftovers_skip_installed_games_and_shortcuts(self):
        leftovers = self.run_command("leftovers")
        self.assertEqual([(entry["appid"], entry["size_bytes"]) for entry in leftovers], [("999", 10)])


class SavesTest(unittest.TestCase):
    def test_backup_and_restore_put_saves_back_and_keep_the_replaced_ones(self):
        temp = Path(tempfile.mkdtemp())
        save = temp / "Roaming" / "Hades"
        save.mkdir(parents=True)
        (save / "Profile1.sav").write_text("good", encoding="utf-8")
        with mock.patch.object(saves, "BACKUP_DIR", temp / "backups"):
            archive = saves.cmd_backup(argparse.Namespace(appid=1145360, dirs=[str(save)], label="Hades"))["archive"]
            (save / "Profile1.sav").write_text("broken", encoding="utf-8")
            (save / "new.tmp").write_text("x", encoding="utf-8")
            result = saves.cmd_restore(argparse.Namespace(archive=archive))
            self.assertEqual((save / "Profile1.sav").read_text(encoding="utf-8"), "good")
            self.assertTrue(os.path.isfile(result["previous_saves_backup"]))
            self.assertEqual(len(saves.cmd_list(argparse.Namespace())), 2)


if __name__ == "__main__":
    unittest.main()


gamefiles = load_script("game-tweaks", "gamefiles")

# Produced by the lz-string 1.5.0 npm package (compressToBase64), which RPG Maker MV uses.
LZ_VECTORS = [
    ('{"actors":{"_data":[null,{"_hp":120,"_name":"勇者","_paramPlus":[0,0,0,0,0,0,0,0]}]},"party":{"_gold":500}}',
     "N4IghgxgLg9gTgZxALlAfQCZimFBtAOwFcAbEgGnQAsAHFARgCYAGckNAsAWwFMURA40qBQAJBs0NMHG4AFEkSTI8rZeRVqAugF8tbCXCgBPFOgDmMEhhQBWZs02agA="),
    ("", "Q==="),
    ("a", "IZA="),
    ("aaaaaaaaaaaaaaaaaaaab", "IY1/gRkA"),
    ("€uro ✓ 🙂 mix", "jUEFcE4PYASMjkWLwbghPagWwJYA8g=="),
]


class GameFilesTest(unittest.TestCase):
    def test_lz_string_matches_the_javascript_library_both_ways(self):
        for text, encoded in LZ_VECTORS:
            self.assertEqual(gamefiles.lz_compress_base64(text), encoded)
            self.assertEqual(gamefiles.lz_decompress_base64(encoded), text)

    def test_mz_saves_round_trip(self):
        text = '{"party":{"_gold":12},"name":"勇者"}'
        self.assertEqual(gamefiles.mz_decode(gamefiles.mz_encode(text)), text)

    def test_editing_an_mv_save_keeps_a_copy_and_reads_back(self):
        folder = Path(tempfile.mkdtemp()) / "Game" / "www"
        (folder / "js").mkdir(parents=True)
        (folder / "js" / "rpg_core.js").write_text("//", encoding="utf-8")
        (folder / "save").mkdir()
        save = folder / "save" / "file1.rpgsave"
        save.write_text(LZ_VECTORS[0][1], encoding="ascii")
        self.assertIn("RPG Maker MV", gamefiles.detect(folder.parent))
        decoded = gamefiles.cmd_decode(argparse.Namespace(save=str(save), out=None))
        data = json.loads(Path(decoded["json"]).read_text(encoding="utf-8"))
        data["party"]["_gold"] = 99999
        Path(decoded["json"]).write_text(json.dumps(data), encoding="utf-8")
        result = gamefiles.cmd_encode(argparse.Namespace(json=decoded["json"], save=str(save)))
        self.assertTrue(Path(result["previous_copy"]).is_file())
        again = json.loads(gamefiles.lz_decompress_base64(save.read_text(encoding="ascii")))
        self.assertEqual(again["party"]["_gold"], 99999)


class SaveCopyTest(unittest.TestCase):
    def test_copy_backs_up_the_destination_first(self):
        temp = Path(tempfile.mkdtemp())
        old, new = temp / "old" / "Saves", temp / "new" / "Saves"
        old.mkdir(parents=True)
        new.mkdir(parents=True)
        (old / "slot1.sav").write_text("progress", encoding="utf-8")
        (new / "slot1.sav").write_text("empty", encoding="utf-8")
        with mock.patch.object(saves, "BACKUP_DIR", temp / "backups"):
            result = saves.cmd_copy(argparse.Namespace(appid=1, source=str(old), target=str(new)))
        self.assertEqual((new / "slot1.sav").read_text(encoding="utf-8"), "progress")
        self.assertTrue(Path(result["previous_saves_backup"]).is_file())


ui = load_script("steam", "ui")


class SteamUiTest(unittest.TestCase):
    def test_places_map_to_game_mode_routes(self):
        self.assertEqual(ui.route(["settings", "Display"]), "/settings/display")
        self.assertEqual(ui.route(["properties", "1145360"]), "/app/1145360/properties")
        self.assertEqual(ui.route(["game", "1145360"]), "/library/app/1145360")
        self.assertEqual(ui.route(["/library/home"]), "/library/home")
        with self.assertRaises(SystemExit):
            ui.route(["nowhere"])

    def test_typed_and_clicked_text_is_quoted_into_the_script(self):
        text = 'say "hi"\n'
        self.assertIn(json.dumps(text.lower()), ui.js_click(text, None, False))
        self.assertIn(json.dumps("a\b"), ui.js_type("a\b", None, False))


context = load_script("player-context", "context")


class PlayerContextRecordTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.now = 1_800_000_000

    def write(self, category, *entries):
        with (self.folder / f"{category}.jsonl").open("a", encoding="utf-8") as handle:
            for ago, entry in entries:
                handle.write(json.dumps({"t": self.now - ago, **entry}) + "\n")

    def call(self, handler, **options):
        args = argparse.Namespace(**{"since": "1d", "limit": 30, "appid": None, "only": None, "samples": 0, **options})
        with mock.patch.object(context, "ACTIVITY", self.folder), mock.patch.object(context.time, "time", return_value=self.now):
            return handler(args)

    def test_spans_read_as_seconds(self):
        self.assertEqual([context.since_seconds(s) for s in ("90s", "30m", "2h", "3d", "15")], [90, 1800, 7200, 259200, 900])
        with self.assertRaises(SystemExit):
            context.since_seconds("yesterday")

    def test_games_pair_starts_and_exits_and_flag_quick_quits(self):
        self.write("games",
                   (7200, {"kind": "start", "appid": 1, "name": "Hades"}),
                   (3600, {"kind": "exit", "appid": 1, "name": "Hades", "seconds": 3600}),
                   (600, {"kind": "start", "appid": 2, "name": "Slay the Spire 2"}),
                   (580, {"kind": "exit", "appid": 2, "name": "Slay the Spire 2", "seconds": 20}),
                   (500, {"kind": "launch_error", "appid": 2}),
                   (60, {"kind": "start", "appid": 2, "name": "Slay the Spire 2"}),
                   (200000, {"kind": "start", "appid": 9, "name": "Too old"}))
        result = self.call(context.cmd_games)
        self.assertEqual([(s["name"], s["minutes"]) for s in result["sessions"]], [("Hades", 60.0), ("Slay the Spire 2", 0.3)])
        self.assertTrue(result["sessions"][1]["quit_within_a_minute"])
        self.assertNotIn("quit_within_a_minute", result["sessions"][0])
        self.assertEqual([(r["appid"], r["minutes"]) for r in result["running"]], [(2, 1.0)])
        self.assertEqual([e["kind"] for e in result["events"]], ["launch_error"])
        self.assertEqual(len(self.call(context.cmd_games, appid=1)["sessions"]), 1)

    def test_steam_and_system_read_only_their_own_span(self):
        self.write("steam", (4000, {"kind": "page", "path": "/library"}), (100, {"kind": "dialog", "text": "Error"}),
                   (50, {"kind": "page", "path": "/settings"}))
        self.assertEqual([e["kind"] for e in self.call(context.cmd_steam, since="30m")["events"]], ["dialog", "page"])
        self.assertEqual(len(self.call(context.cmd_steam, since="30m", only="dialog")["events"]), 1)
        self.write("system", (180, {"kind": "sample", "battery": 80, "hottest_c": 60.0}),
                   (120, {"kind": "suspend"}), (60, {"kind": "sample", "battery": 78, "hottest_c": 85.5}))
        result = self.call(context.cmd_system, since="1h", samples=1)
        self.assertEqual(result["summary"]["battery"], {"min": 78, "max": 80, "latest": 78})
        self.assertEqual(result["summary"]["hottest_c"]["max"], 85.5)
        self.assertEqual([e["kind"] for e in result["events"]], ["suspend"])
        self.assertEqual(len(result["samples"]), 1)

    def test_an_empty_record_says_so(self):
        self.assertFalse(self.call(context.cmd_downloads)["recorded"])


class SkillManagementTest(unittest.TestCase):
    def setUp(self):
        home = Path(tempfile.mkdtemp())
        patches = [mock.patch.object(agent_context, "USER_SKILLS_DIR", home / "skills"),
                   mock.patch.object(agent_context, "USER_DISABLED_DIR", home / "skills-disabled")]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        mine = home / "skills" / "my-notes"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("---\nname: my-notes\ndescription: The player's notes.\n---\n", encoding="utf-8")

    def entry(self, skill_id, disabled=()):
        return next(s for s in agent_context.list_skills(disabled) if s["id"] == skill_id)

    def test_shipped_and_own_skills_are_listed_with_their_state(self):
        self.assertEqual(self.entry("steam")["source"], "bundled")
        self.assertFalse(self.entry("steam", ["steam"])["enabled"])
        self.assertEqual((self.entry("my-notes")["source"], self.entry("my-notes")["enabled"]), ("user", True))

    def test_own_skills_turn_off_and_on_by_moving_and_can_be_deleted(self):
        agent_context.set_user_skill("my-notes", False)
        self.assertFalse(self.entry("my-notes")["enabled"])
        self.assertNotIn("my-notes", agent_context.skill_lines((agent_context.USER_SKILLS_DIR,)))
        agent_context.set_user_skill("my-notes", True)
        self.assertTrue(self.entry("my-notes")["enabled"])
        agent_context.delete_user_skill("my-notes")
        self.assertFalse(any(s["id"] == "my-notes" for s in agent_context.list_skills()))
        for bad in ("../skills", "steam"):
            with self.assertRaises(ValueError):
                agent_context.delete_user_skill(bad)


class ChatScreenshotTest(unittest.TestCase):
    def test_the_plus_menu_screenshot_runs_the_skill_script_and_returns_its_path(self):
        import agent_context
        calls = []

        def run(argv, env, **kwargs):
            calls.append((argv, env))
            return mock.Mock(stdout=json.dumps({"path": "/home/deck/DeckyDSH/screenshots/screen-1.png"}), stderr="")

        self.assertEqual(agent_context.take_screenshot("/home/deck/DeckyDSH", run), "/home/deck/DeckyDSH/screenshots/screen-1.png")
        argv, env = calls[0]
        self.assertEqual(argv[1:], [str(agent_context.SCREENSHOT_SCRIPT), "screenshot"])
        self.assertEqual(env["DSH_SCREENSHOT_DIR"], str(Path("/home/deck/DeckyDSH") / "screenshots"))

        def fail(argv, env, **kwargs):
            return mock.Mock(stdout="", stderr="error: no screenshot method worked")

        with self.assertRaisesRegex(RuntimeError, "no screenshot method"):
            agent_context.take_screenshot("/home/deck/DeckyDSH", fail)


class AddSkillTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.patches = [mock.patch.object(agent_context, "USER_SKILLS_DIR", root / "skills"),
                        mock.patch.object(agent_context, "USER_DISABLED_DIR", root / "skills-disabled")]
        for patch in self.patches:
            patch.start()
        self.source = root / "picked" / "my-skill"
        self.source.mkdir(parents=True)

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        self.temp.cleanup()

    def test_a_folder_with_a_named_skill_md_is_copied_in(self):
        (self.source / "SKILL.md").write_text("---\nname: my-skill\ndescription: Does a thing.\n---\nBody\n", encoding="utf-8")
        self.assertEqual(agent_context.add_user_skill(self.source), "my-skill")
        self.assertTrue((agent_context.USER_SKILLS_DIR / "my-skill" / "SKILL.md").is_file())
        with self.assertRaises(agent_context.SkillError) as again:
            agent_context.add_user_skill(self.source)
        self.assertEqual(again.exception.code, "exists")

    def test_a_folder_without_a_skill_is_refused(self):
        with self.assertRaises(agent_context.SkillError) as error:
            agent_context.add_user_skill(self.source)
        self.assertEqual(error.exception.code, "no_skill")
        with self.assertRaises(agent_context.SkillError) as error:
            agent_context.add_user_skill("relative/folder")
        self.assertEqual(error.exception.code, "not_folder")
