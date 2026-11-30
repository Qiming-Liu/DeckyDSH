import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import activity
import plugin_settings


class ActivityLogTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp()) / "activity"
        self.now = 1_800_000_000.0
        self.on = True
        self.log = activity.ActivityLog(self.folder, enabled=lambda: self.on, clock=lambda: self.now)

    def lines(self, category):
        return [json.loads(line) for line in (self.folder / f"{category}.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_events_go_to_their_category_file_with_a_time(self):
        self.assertTrue(self.log.record("games", "start", {"appid": 10, "name": "Hades", "t": 1}))
        self.assertEqual(self.lines("games"), [{"t": self.now, "kind": "start", "appid": 10, "name": "Hades"}])

    def test_unknown_categories_bad_kinds_and_huge_data_are_refused(self):
        self.assertFalse(self.log.record("browser", "page", {}))
        self.assertFalse(self.log.record("steam", "", {}))
        self.assertFalse(self.log.record("steam", "dialog", {"text": "x" * 5000}))
        self.assertFalse(self.folder.exists())

    def test_nothing_is_written_while_turned_off_and_clear_deletes_it_all(self):
        self.log.record("steam", "page", {"path": "/library"})
        self.on = False
        self.assertFalse(self.log.record("steam", "page", {"path": "/settings"}))
        self.assertEqual(len(self.lines("steam")), 1)
        self.log.clear()
        self.assertFalse((self.folder / "steam.jsonl").exists())

    def test_old_entries_and_extra_lines_are_dropped(self):
        with mock.patch.object(activity, "KEEP_LINES", 5), mock.patch.object(activity, "TRIM_EVERY", 1):
            self.now -= activity.KEEP_SECONDS + 10
            self.log.record("system", "sample", {"battery": 90})
            self.now += activity.KEEP_SECONDS + 10
            for battery in range(8):
                self.log.record("system", "sample", {"battery": battery})
        self.assertEqual([e["battery"] for e in self.lines("system")], [3, 4, 5, 6, 7])

    def test_sample_reads_battery_heat_load_and_memory(self):
        root = Path(tempfile.mkdtemp())
        battery = root / "sys/class/power_supply/BAT0"
        battery.mkdir(parents=True)
        for name, value in (("type", "Battery"), ("capacity", "57"), ("status", "Discharging"), ("power_now", "12500000")):
            (battery / name).write_text(value)
        hwmon = root / "sys/class/hwmon/hwmon0"
        hwmon.mkdir(parents=True)
        (hwmon / "temp1_input").write_text("71000")
        (hwmon / "temp2_input").write_text("45000")
        (root / "proc").mkdir()
        (root / "proc/loadavg").write_text("2.50 1.00 0.50 1/100 1")
        (root / "proc/meminfo").write_text("MemTotal: 16000000 kB\nMemAvailable: 4000000 kB\n")
        self.assertEqual(activity.sample(root / "sys", root / "proc"),
                         {"battery": 57, "charging": False, "draw_watts": 12.5, "hottest_c": 71.0, "load": 2.5,
                          "memory_used_pct": 75})


class ActivitySettingTest(unittest.TestCase):
    def test_recording_is_on_by_default_and_can_be_turned_off(self):
        path = Path(tempfile.mkdtemp()) / "settings.json"
        self.assertTrue(plugin_settings.load(path)["record_activity"])
        self.assertFalse(plugin_settings.save({"record_activity": 0}, path)["record_activity"])


if __name__ == "__main__":
    unittest.main()
