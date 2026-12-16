"""Translate private script failures to a bounded index. Never forward log text."""
from pathlib import Path
import re
import sys


def failure_line(log):
    match = re.search(r"^Unit script line ([1-9][0-9]{0,3}) failed$", log, re.MULTILINE)
    return int(match[1]) if match else None


def locate(log, files):
    numbers = {name: i for i, name in enumerate(sorted(files), 1)}
    in_tests = False
    for line in log.splitlines():
        if line.startswith(("FAIL: ", "ERROR: ")):
            in_tests = True
        shell = re.fullmatch(r"error: (scripts/[\w./-]+_test\.sh) failed", line)
        py = in_tests and re.fullmatch(
            r'  File "(?:[^"]*/)?(scripts/(?:ci|test|lib|secrets)/[\w-]+\.py)", line [1-9][0-9]*, in [\w<>]+',
            line,
        )
        if shell or py:
            n = numbers.get((shell or py)[1])
            if n and n <= 999:
                return n
    return None


if __name__ == "__main__":
    root = Path(sys.argv[1])
    files = [
        f.relative_to(root).as_posix()
        for f in (root / "scripts").rglob("*")
        if f.is_file() and (
            f.name.endswith("_test.sh") or
            (f.parent.name in {"ci", "test", "lib", "secrets"}
             and f.parent.parent == root / "scripts"
             and (f.match("test_*.py") or f.match("*_test.py")))
        )
    ]
    with Path(sys.argv[2]).open("rb") as log:
        log.seek(max(0, log.seek(0, 2) - 1024 * 1024))
        text = log.read().decode("utf-8", "replace")
    index = locate(text, files)
    if index:
        print(f"Unit script {index} failed.")
        number = failure_line(text)
        if number:
            print(f"Unit script line {number} failed.")
