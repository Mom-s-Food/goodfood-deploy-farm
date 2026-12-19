"""Offline process controls only. No Android job, downloads or device access."""
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET


def deny(event, _):
    if event.startswith("socket.") or event in ("subprocess.Popen","os.system"):
        raise RuntimeError()


if __name__=="__main__":
    sys.addaudithook(deny)
here=Path(__file__).resolve().parent
driver=runpy.run_path(str(here/"job.py"))
audit=runpy.run_path(str(here/"suite_gate.py"))["audit"]


class Check(unittest.TestCase):
    def test_pinned_downloads(self):
        url=driver["dependency_url"]
        pins=driver["PINS"]
        self.assertEqual(len(pins),2)
        for version,checks in pins.items():
            path=f"org/robolectric/android-all-instrumented/{version}/android-all-instrumented-{version}"
            self.assertEqual(url(version,"jar"),"https://storage.googleapis.com/maven-central/maven2/"+path+".jar")
            self.assertEqual(url(version,"pom"),"https://repo.maven.apache.org/maven2/"+path+".pom")
            self.assertTrue(all(len(v)==128 for v in checks))
        for version,ext in [("untracked","jar"),(next(iter(pins)),"jar?x"),(next(iter(pins)),"zip")]:
            with self.assertRaises(ValueError):
                url(version,ext)
        self.assertIsNone(driver["NoRedirect"]().redirect_request(None,None,302,"",{}, "https://example.com/"))

    def test_fixed_categories(self):
        category=driver["category"]
        self.assertEqual(category(b"arbitrary"),73)
        self.assertEqual(category(b"Could not resolve all files for configuration"),77)
        self.assertEqual(category(b"gcp.mirrors.maven.org"),76)
        self.assertEqual(category(b"Java heap space"),78)
        self.assertEqual(category(b"Compilation error"),79)
        self.assertEqual(category(b"No tests found"),80)

    def test_private_native_mirror(self):
        self.assertEqual(set(driver["NATIVE_PINS"]),{"jar","pom"})
        self.assertTrue(all(len(v)==128 for v in driver["NATIVE_PINS"].values()))
        path="org/robolectric/nativeruntime-dist-compat/1.0.19/nativeruntime-dist-compat-1.0.19."
        for ext,host in (("jar","storage.googleapis.com/maven-central"),("pom","repo.maven.apache.org")):
            self.assertEqual(driver["native_url"](ext),"https://"+host+"/maven2/"+path+ext)
        for invalid in ("jar?x","module","pom/..",""):
            with self.assertRaises(ValueError):
                driver["native_url"](invalid)
        script=driver["NATIVE_INIT"]
        self.assertIn('includeVersion("org.robolectric", "nativeruntime-dist-compat", "1.0.19")',script)
        self.assertIn("exclusiveContent",script)
        self.assertNotIn("https:",script)
        self.assertNotIn("mavenLocal",script)

    def test_phases(self):
        for mode in (True,False):
            with patch("subprocess.Popen" if mode else "subprocess.run") as run, patch.object(Path,"read_text",return_value=""), patch.dict(
                driver["gradle"].__globals__,origin=lambda _:"-Ptest=value"
            ):
                if mode:
                    child=run.return_value.__enter__.return_value
                    child.stdout.read.return_value=b""
                    child.wait.return_value=0
                driver["gradle"](mode)
                run.assert_called_once()
                args=run.call_args.args[0]
                self.assertIn(":app:testProdDebugUnitTest",args)
                self.assertEqual(args[args.index("--init-script")+1],"/tmp/native.init.gradle")
                self.assertNotIn("--tests",args)
                self.assertIn("--no-build-cache",args)
                if mode:
                    self.assertEqual(run.call_args.kwargs["stdout"],driver["subprocess"].PIPE)
                else:
                    self.assertTrue(run.call_args.kwargs["check"])
                self.assertEqual("--test-dry-run" in args,mode)
                self.assertEqual("--offline" in args,not mode)
                self.assertEqual("--rerun" in args,not mode)

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            driver["run"]("arbitrary")
        with self.assertRaises(ValueError):
            audit(here)
        with self.assertRaises(ValueError):
            audit(here/".."/"ci")

    def test_inventory(self):
        reports=here.parent/"no-reports"
        if not reports.exists():
            # A fresh checkout has no test evidence.
            with self.assertRaises(ValueError):
                audit(reports)
            return
        self.assertEqual(audit(reports),(0,0))
        files=list(reports.glob("TEST-*.xml"))
        file=files[0]
        raw=file.read_bytes()
        reader=Path.read_bytes
        for kind in ("skipped","failure","error","duplicate","wrong"):
            doc=ET.fromstring(raw)
            case=doc.find("testcase")
            if kind=="duplicate":
                doc.append(case)
                doc.set("tests",str(1+int(doc.get("tests"))))
            elif kind=="wrong":
                case.set("name","replaced")
            else:
                ET.SubElement(case,kind)
                doc.set({"skipped":"skipped","failure":"failures","error":"errors"}[kind],"1")
            with patch.object(Path,"read_bytes",lambda p:ET.tostring(doc) if p==file else reader(p)):
                if kind in ("duplicate","wrong"):
                    with self.assertRaises(ValueError):
                        audit(reports)
                else:
                    self.assertNotEqual(audit(reports),(0,0))


if __name__=="__main__":
    unittest.main()
