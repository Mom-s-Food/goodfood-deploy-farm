"""Offline boundary tests. No runner access, networking, Docker or child processes."""
import hashlib
import io
import os
from pathlib import Path
import runpy
import sys
import tarfile
import subprocess
import unittest
from unittest.mock import patch


def deny(event, _):
    if event.startswith("socket.") or event in ("subprocess.Popen","os.system"):
        raise RuntimeError()


if __name__ == "__main__":
    sys.addaudithook(deny)
p=Path(__file__).resolve().parent
driver=runpy.run_path(str(p/"mobile.py"))


class Mobile(unittest.TestCase):
    def test_verdicts_are_fixed(self):
        for code in [71,72,73,74,75,76,77,78,79,80,125]:
            err=subprocess.CalledProcessError(code,["hidden"],output=b"hidden")
            with patch.dict(driver["isolated"].__globals__,quiet=lambda *a,**k: (_ for _ in ()).throw(err)):
                with patch("builtins.print") as emit, self.assertRaises(subprocess.CalledProcessError):
                    driver["isolated"]([],1)
                emit.assert_called_once_with(driver["LABELS"].get(code,"Container launch or execution failed."),flush=True)

    def test_exact_policy(self):
        for file,pin in [(p/"job.py","62642541a2e147c5d0dea75a1f24d788af0444dd309dc2a2dc04a8d8c1d3d7d1"),
                         (p/"suite_gate.py","ac915bd67167ec8ce9e178c3762fddb02bf83cdc075fd69b5031da985eaaaba0"),
                         (p/"mobile.py","310c5fc14718b775e0881ac6349d7510a5f8421442003acb4f52d2a9ca720020"),
                         (p.parent/".github/workflows/mobile.yml","70e2df8b69173048df7c5a09362c6b2360bd0c97c15c69ab9fd742dc500c2aa4")]:
            self.assertEqual(file.resolve(),file)
            self.assertEqual(hashlib.sha256(file.read_bytes().replace(b"\r\n",b"\n")).hexdigest(),pin)

    def test_export(self):
        scope=driver["inputs"]
        with patch.dict(scope.__globals__,EXTRA={hashlib.sha256(f"contracts/{n}".encode()).hexdigest() for n in range(12)}):
            paths=["android/gradlew","design/tokens/generated/x"]+[f"contracts/{n}" for n in range(12)]
            row=lambda s:b"100644 blob "+b"0"*40+b"\t"+s.encode()+b"\0"
            raw=b"".join(map(row,paths))
            files,_=scope(raw+row("other/x")+row("contracts/other"))
            self.assertEqual(set(files),set(paths))
            for invalid in (raw+row("android/../escape"),raw.replace(b"100644",b"120000"),
                            raw+row("android/gradlew"),raw.replace(b"contracts/0",b"other/0")):
                with self.assertRaises(ValueError):
                    scope(invalid)
        with self.assertRaises(ValueError):
            driver["verify_tree"](p,{"mobile.py":("0"*40,False)})

    def test_destinations(self):
        resolve=driver["destination"]
        self.assertEqual(resolve(b"CONNECT dl.google.com:443 HTTP/1.1\r\n"),"dl.google.com")
        for host in ["127.0.0.1","dl.google.com.invalid","dl.google.com:443@evil","169.254.169.254",
                     "dl.google.com.","[::1]","example.com","dl.google.com\r\nGET /"]:
            with self.assertRaises(ValueError):
                resolve(f"CONNECT {host}:443 HTTP/1.1\r\n".encode())
        for line in [b"CONNECT dl.google.com:80 HTTP/1.1\r\n",b"GET https://dl.google.com/ HTTP/1.1\r\n"]:
            with self.assertRaises(ValueError):
                resolve(line)

    def test_boundaries(self):
        with patch.object(os,"getuid",return_value=1010,create=True),patch.object(os,"getgid",return_value=1011,create=True):
            with tarfile.open(fileobj=io.BytesIO(driver["rootfs"]())) as tar:
                self.assertEqual(set(tar.getnames()),{"bin","sbin","lib","lib64","etc/passwd","etc/group","etc/nsswitch.conf"})
            with patch.dict(driver["command"].__globals__,mounts=lambda _,target,writable=False:[target]):
                for phase in ("prepare","verify"):
                    args=driver["command"](p,p,p,phase)
                    self.assertEqual("/gateway" in args,phase=="prepare")
                    self.assertEqual([a for a in args if a.startswith("--network")],["--network=none"])
                    for option in ("--read-only","--log-driver=none","--cap-drop=ALL","--security-opt=no-new-privileges","1010:1011"):
                        self.assertIn(option,args)
                    self.assertFalse(any(word in " ".join(args) for word in ("GITHUB","GH_TOKEN","docker.sock","--privileged","--env-file")))
                with self.assertRaises(ValueError):
                    driver["command"](p,p,p,"verify; echo bad")
        self.assertEqual(set(driver["EXEC"]),{"PATH","LANG"})


if __name__=="__main__":
    unittest.main()
