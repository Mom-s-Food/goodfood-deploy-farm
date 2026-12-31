"""Keep source paths, compiler text, test names and device logs private."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class Progress(unittest.TestCase):
    def counts(self, root):
        tool = Path(__file__).with_name("ios-progress.py")
        return subprocess.check_output([sys.executable, "-IB", str(tool), root], text=True)

    def test_missing_reports(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(self.counts(root),
                             "iOS log counts: compile=0 link=0 tests_started=0 tests_finished=0 errors=0\n")

    def test_fixed_labels_only(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "build.log").write_bytes(
                b"SwiftCompile normal arm64 /private/secret.swift\n"
                b"CompileC path to source\nLd /secret/app\n"
                b"secret.swift:45:22: error: user data here\xff\n")
            Path(root, "test.log").write_text(
                "Test Case '-[SecretTest canary]' started.\n"
                "Test Case '-[SecretTest canary]' passed (0.001 seconds).\n"
                "◇ Test private() started.\n"
                "✘ Test private() failed after 0.01 seconds with 1 issue.\n"
                "◇ Test private2() started.\n"
                "untrusted ::warning:: do not print")
            self.assertEqual(self.counts(root),
                             "iOS log counts: compile=2 link=1 tests_started=3 tests_finished=2 errors=1\n")


if __name__ == "__main__":
    unittest.main()
