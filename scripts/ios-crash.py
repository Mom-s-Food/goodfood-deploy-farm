"""Identify the compiler's active source locations without exposing a stack trace."""
from hashlib import sha256
from pathlib import Path
import re
import sys


LOCATION = re.compile(r"([\w.+-]+\.swift)\b(?::([0-9]{1,7}):([0-9]{1,7})\b)?")
PRIMARY = re.compile(r"-primary-file\s+(?:[^\s]+/)?([\w.+-]+\.swift)\b")
PHASES = (("emitting sil", "sil"), ("sil function", "sil"), ("type-checking", "typecheck"),
          ("typecheck", "typecheck"), ("ir generation", "ir"), ("irgen", "ir"))


def rows(path):
    if not path.is_file():
        return
    remaining = 0
    with path.open(errors="replace") as source:
        for line in source:
            if "Stack dump" in line:
                remaining = 75
                continue
            if not remaining:
                continue
            remaining -= 1
            if "Program arguments:" in line or "-primary-file" in line:
                for name in PRIMARY.findall(line):
                    yield "primary", name, 0, 0
                continue
            if not re.search(r"\b(?:While|at|source_file|Source file)\b", line):
                continue
            lower = line.lower()
            for name, row, col in LOCATION.findall(line):
                kind = "source"
                if row:
                    kind = next((k for key, k in PHASES if key in lower), kind)
                yield kind, name, int(row or 0), int(col or 0)


if __name__ == "__main__":
    seen = set()
    for arg in sys.argv[1:]:
        for kind, name, row, col in rows(Path(arg)):
            seen.add((kind, sha256(name.encode()).hexdigest()[:12], row, col))
    for item in sorted(seen, key=lambda x: (x[2] == 0, x))[:32]:
        print("Swift crash", *item)
