"""Synthetic stage and process boundary checks. No private checkout or network."""
from io import BytesIO, StringIO
from contextlib import redirect_stdout
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

driver = runpy.run_path("scripts/catalog.py")
lines = [f"Catalog stage {n} passed" for n in range(1, 16)]
complete = ("\n".join(lines)+"\n").encode()


class Catalog(unittest.TestCase):
    def scrub(self, raw, code=0):
        out = StringIO()
        with redirect_stdout(out):
            status = driver["summary"](BytesIO(raw), code)
        self.assertNotIn("private", out.getvalue())
        return status, out.getvalue().splitlines()

    def test_complete_with_untrusted_noise(self):
        noise = (b"::warning::private\nCatalog stage 00 passed\nCatalog stage 16 passed\n"
                 b"Catalog stage 1 passed private\nprivate\rCatalog stage 1 passed\n"
                 b"\xff\x00" + b"x"*65536 + b"Catalog stage 1 passed\n")
        self.assertEqual(self.scrub(noise+complete+noise), (0, lines))

    def test_import_categories_are_bounded_and_fail_closed(self):
        start = ("\n".join(lines[:12]) + "\n").encode()
        for token, label in ((b"deadline", "deadline reached"), (b"refused", "command refused")):
            indicator = b"Catalog import " + token + b"\n"
            self.assertEqual(self.scrub(start+indicator+complete),
                             (1, lines[:12]+["Catalog stage 13: "+label, "Catalog stage 13 failed"]))
            self.assertEqual(self.scrub(indicator+complete), (0, lines))
        self.assertEqual(self.scrub(start+b"Catalog import private\n", 1),
                         (1, lines[:12]+["Catalog stage 13 failed"]))

    def test_closed_on_missing_duplicate_failure_or_timeout(self):
        for raw, code, stage in (
            (b"", 0, 1), (b"Catalog stage 2 passed\n", 0, 1),
            (b"Catalog stage 1 passed\n", 0, 2),
            (b"Catalog stage 1 passed\n"+complete, 0, 2),
            (b"Catalog stage 1 failed\n"+complete, 0, 1),
            (complete.replace(b"8 passed", b"8 failed"), 1, 8),
            (complete.replace(b"9 passed", b"9 passed private"), 0, 9),
            (complete.rstrip(), 0, 15), (complete, 124, 15), (complete, 1, 15),
            (complete+b"Catalog stage 15 failed\n", 0, 15),
        ):
            with self.subTest(stage=stage,code=code):
                self.assertEqual(self.scrub(raw,code), (1, lines[:stage-1]+[f"Catalog stage {stage} failed"]))

    def test_elapsed_buckets_are_bounded_and_optional(self):
        marked = complete.replace(b"stage 2 passed\n", b"stage 2 passed\nCatalog minute 0 stage 2\n")
        marked = marked.replace(b"stage 12 passed\n", b"stage 12 passed\nCatalog minute 13 stage 12\n"
                                b"Catalog minute 13 source 1\nCatalog minute 16 source 4\n")
        marked = marked.replace(b"stage 14 passed\n", b"stage 14 passed\nCatalog minute 40 stage 14\n")
        status, rows = self.scrub(marked)
        self.assertEqual(status, 0)
        self.assertEqual(rows, lines[:2]+["Catalog stage 2 finished in minute 0"]+lines[2:12]+[
            "Catalog stage 12 finished in minute 13", "Catalog input 1 observed in minute 13",
            "Catalog input 4 observed in minute 16"]+lines[12:14]+[
            "Catalog stage 14 finished in minute 40",lines[-1]])
        start = marked.split(b"Catalog stage 13 passed")[0]
        self.assertEqual(self.scrub(start+b"Catalog import deadline\n",1),
                         (1, rows[:16]+["Catalog stage 13: deadline reached","Catalog stage 13 failed"]))
        self.assertEqual(self.scrub(complete), (0,lines))

    def test_bucket_abuse_never_leaks_or_marks_a_pass(self):
        for item in (b"0 stage 2",b"41 stage 12", b"01 source 1", b"-1 source 2", b"1 source 0",
                     b"1 source 5", b"1 source 3 private", b"1 source 2\r", b"::notice::private",
                     b"1 source 2 "+b"x"*512+b"Catalog stage 13 passed",
                     b"1 source 2\nCatalog minute 1 source 2", b"1 source 3\nCatalog minute 1 source 1",
                     b"2 stage 12\nCatalog minute 1 source 1",b"3 stage 12\nCatalog minute 4 stage 12"):
            raw = complete.replace(b"Catalog stage 13 passed", b"Catalog minute "+item+b"\nCatalog stage 13 passed")
            status, printed = self.scrub(raw)
            self.assertEqual(status, 1)
            self.assertEqual(printed[-1], "Catalog stage 13 failed")
            self.assertNotIn("::notice::", str(printed))
        self.assertEqual(self.scrub(b"Catalog minute 0 source 1\n"+complete),(1,["Catalog stage 1 failed"]))
        self.assertEqual(self.scrub(complete+b"Catalog minute 3 stage 15\n"),(1,lines[:-1]+["Catalog stage 15 failed"]))

    def test_filtered_environment_and_scoped_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root/"runner"
            home.mkdir()
            env = driver["environment"](root, home)
            self.assertEqual(set(env), {"PATH","HOME","TMPDIR","CARGO_HOME","RUSTUP_HOME",
                                        "RUSTUP_TOOLCHAIN","LANG","LC_ALL"})
            for key in ("HOME","TMPDIR","CARGO_HOME"):
                self.assertTrue(Path(env[key]).is_dir())
                self.assertEqual(Path(env[key]).parent, root)
            self.assertEqual(env["RUSTUP_TOOLCHAIN"],"1.99.1")
            self.assertIn(str(home/".cargo/bin"), env["PATH"])
            self.assertIn("/usr/bin",env["PATH"])
            runner = root/"temporary"
            checkout = runner/"goodfood/source"
            checkout.mkdir(parents=True)
            (checkout/"private").write_text("private")
            (runner/"goodfood/catalog-work").mkdir()
            (runner/"check-main.log").write_text("private")
            marker = runner/"keep"
            marker.touch()
            driver["cleanup"](runner)
            self.assertTrue(marker.exists())
            self.assertFalse((runner/"check-main.log").exists())
            self.assertFalse(checkout.exists())
            self.assertFalse((runner/"goodfood/catalog-work").exists())

    def test_process_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = Path(tmp).resolve()
            source = runner/"goodfood/source"
            (source/"tests/drills").mkdir(parents=True)
            (source/"tests/drills/catalog_arm64.py").touch()
            home = runner/"home"
            home.mkdir()
            (runner/"check-main.log").write_text("private")
            def invoke(argv, *, cwd, env, stdin, stdout, stderr):
                self.assertEqual(argv, ["timeout","--kill-after=30s","41m","/usr/bin/python3","-IB",
                                        "tests/drills/catalog_arm64.py","--disposable"])
                self.assertEqual(cwd,source)
                self.assertEqual((stdin,stderr),(subprocess.DEVNULL,subprocess.STDOUT))
                self.assertFalse((runner/"check-main.log").exists())
                self.assertNotIn("private",str(env))
                for key in ("HOME","CARGO_HOME","TMPDIR"):
                    self.assertTrue(Path(env[key]).is_dir())
                stdout.write(b"::error::private\n"+complete)
                return subprocess.CompletedProcess(argv,0)
            output = StringIO()
            with patch.dict("os.environ", {"RUNNER_TEMP":str(runner),"HOME":str(home),
                                            "GH_TOKEN":"private","GITHUB_ENV":"private",
                                            "GITHUB_OUTPUT":"private","GITHUB_TOKEN":"private"},
                            clear=True), patch.object(sys,"argv",["catalog.py"]), \
                    patch.object(subprocess,"run",side_effect=invoke) as command, redirect_stdout(output):
                self.assertEqual(driver["run"](),0)
                command.assert_called_once()
            self.assertEqual(output.getvalue().splitlines(),lines)
            self.assertFalse((runner/"goodfood/catalog-work").exists())

    def test_unknown_mode_and_missing_environment_fail_quietly(self):
        for args in (["--untrusted"], [], ["--clean"]):
            proc = subprocess.run([sys.executable,"-IB","scripts/catalog.py",*args],
                                  env={},capture_output=True,timeout=10)
            self.assertEqual(proc.returncode,1)
            self.assertEqual(proc.stdout+proc.stderr,b"")


if __name__ == "__main__":
    unittest.main()
