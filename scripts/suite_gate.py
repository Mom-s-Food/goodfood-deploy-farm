"""Offline review tool. Print only fixed verdicts. No network, subprocesses or writes."""
import hashlib
from pathlib import Path
import sys
from xml.etree import ElementTree as ET

def require(value):
    if not value:
        raise ValueError()

def audit(directory):
    require(directory.resolve()==directory and directory.is_dir())
    files=list(directory.glob("TEST-*.xml"))
    require(len(files)==32)
    classes=set()
    cases=set()
    failed=skipped=0
    for file in files:
        require(file.resolve()==file and file.is_file() and file.stat().st_size<20_000_000)
        raw=file.read_bytes()
        require(b"<!DOCTYPE" not in raw and b"<!ENTITY" not in raw)
        root=ET.fromstring(raw)
        cls=root.attrib["name"]
        require(root.tag=="testsuite" and cls not in classes and file.name=="TEST-"+cls+".xml")
        classes.add(cls)
        tests=root.findall("testcase")
        require(len(tests)==int(root.attrib["tests"])>0)
        count=[0,0,0]
        for test in tests:
            name=cls+"#"+test.attrib["name"]
            require(test.attrib["classname"]==cls and name not in cases and "\n" not in name)
            cases.add(name)
            require(all(c.tag in ("failure","error","skipped","system-out","system-err") for c in test))
            flags=[len(test.findall(k)) for k in ("failure","error","skipped")]
            require(sum(flags)<=1)
            count=[a+b for a,b in zip(count,flags)]
        require(count==[int(root.attrib[k]) for k in ("failures","errors","skipped")])
        failed+=count[0]+count[1]
        skipped+=count[2]
    require(len(cases)==184)
    require(hashlib.sha256("\n".join(sorted(cases)).encode()).hexdigest()=="72093e0d7fe448b3d25a8e93dbc79cfd54b59948a2ef1fceec4fc6c78b75121e")
    return failed,skipped

if __name__=="__main__":
    try:
        require(len(sys.argv)==2)
        failed,skipped=audit(Path(sys.argv[1]).absolute().resolve())
        require((failed,skipped)==(0,0))
    except Exception:
        print("Verification incomplete.")
        sys.exit(1)
    print("Verification passed.")
