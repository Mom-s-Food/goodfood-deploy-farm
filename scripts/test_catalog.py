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
                self.assertEqual(argv, ["timeout","--kill-after=30s","38m","/usr/bin/python3","-IB",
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
