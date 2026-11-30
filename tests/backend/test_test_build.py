import tempfile
import unittest
from pathlib import Path

import test_build


class TestBuildNoticeTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "test_notice.json"

    def test_only_test_builds_have_a_notice(self):
        self.assertEqual(test_build.current("1.0.2-test3"), "1.0.2-test3")
        for release in ("1.0.2", "1.0.2-beta", ""):
            self.assertEqual(test_build.pending(release, self.path), "")

    def test_the_notice_shows_once_per_test_version(self):
        self.assertEqual(test_build.pending("1.0.2-test3", self.path), "1.0.2-test3")
        test_build.acknowledge("1.0.2-test3", self.path)
        self.assertEqual(test_build.pending("1.0.2-test3", self.path), "")
        self.assertEqual(test_build.pending("1.0.2-test4", self.path), "1.0.2-test4")

    def test_a_damaged_record_shows_the_notice_again(self):
        self.path.write_text("[1, 2", encoding="utf-8")
        self.assertEqual(test_build.pending("1.0.2-test3", self.path), "1.0.2-test3")


if __name__ == "__main__":
    unittest.main()
