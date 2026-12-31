"""Exercise the public crash locator without reading a real build log."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class CrashLocation(unittest.TestCase):
    def locate(self, contents):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "test.log"
            log.write_text(contents)
            tool = Path(__file__).with_name("ios-crash.py")
            return subprocess.check_output(
                [sys.executable, "-I", str(tool), str(log), str(log), str(log.parent / "absent")],
                text=True, stderr=subprocess.DEVNULL,
            ).splitlines()

    def test_locations_without_paths_or_source(self):
        result = self.locate("""
Unrelated /secret/Unrelated.swift:2:5
Stack dump:
0. Program arguments: /tmp/swift-frontend -primary-file /private/Secret.swift -module-name PRIVATE
1. While evaluating request TypeCheckFunctionBodyRequest(source_file "/src/Secret.swift")
2. While type-checking expression at [/private/Secret.swift:22:17 - line:22:42] confidential
3. While emitting SIL for 'private' (at /private/Secret.swift:21:4)
""")
        key = hashlib.sha256(b"Secret.swift").hexdigest()[:12]
        self.assertEqual(set(result), {
            f"Swift crash primary {key} 0 0", f"Swift crash source {key} 0 0",
            f"Swift crash typecheck {key} 22 17", f"Swift crash sil {key} 21 4",
        })
        self.assertEqual(len(result), 4)

    def test_without_dump_and_output_limit(self):
        self.assertFalse(self.locate("While emitting SIL at /tmp/Secret.swift:1:1"))
        lines = self.locate("Stack dump:\n" + "".join(
            f"While evaluating request at /private/F{n}.swift:{n}:2\n" for n in range(80)))
        self.assertTrue(0 < len(lines) <= 32)
        for line in lines:
            self.assertRegex(line, r"^Swift crash source [a-f0-9]{12} [0-9]{1,7} [0-9]{1,7}$")


if __name__ == "__main__":
    unittest.main()
