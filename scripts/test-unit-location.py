"""The script index must never echo any part of the private log."""
from pathlib import Path
import runpy
import unittest

locate = runpy.run_path(str(Path(__file__).with_name("unit-location.py")))["locate"]


class UnitIndex(unittest.TestCase):
    files = ["scripts/test/a_test.sh", "scripts/ci/test_one.py", "scripts/lib/two_test.py"]

    def test_traceback_only_in_known_test(self):
        frame = '  File "/tmp/source/scripts/ci/test_one.py", line 14, in test_secret'
        self.assertEqual(locate("FAIL: private\n" + frame, self.files), 1)
        self.assertIsNone(locate(frame, self.files))
        self.assertIsNone(locate("ERROR: private\n" + frame.replace("one", "unknown"), self.files))
        self.assertIsNone(locate("FAIL: private\n" + frame + " ::error::private", self.files))

    def test_exact_shell_failure_only(self):
        msg = "error: scripts/test/a_test.sh failed"
        self.assertEqual(locate(msg, self.files), 3)
        self.assertIsNone(locate(msg + " private", self.files))
        self.assertIsNone(locate(msg, []))


if __name__ == "__main__":
    unittest.main()
