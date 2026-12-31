"""Periodic counts only. The final verdict always comes from the original test runner."""
from pathlib import Path
import sys
import time


def counts(root):
    compiling = links = started = finished = errors = 0
    for name in ("build.log", "test.log"):
        try:
            with (root / name).open(errors="replace") as source:
                for line in source:
                    if line.startswith(("SwiftCompile ", "CompileC ")):
                        compiling += 1
                    elif line.startswith("Ld "):
                        links += 1
                    elif line.startswith(("Test Case ", "◇ Test ", "✔ Test ", "✘ Test ")):
                        if line.rstrip().endswith(" started."):
                            started += 1
                        elif " passed " in line or " failed " in line:
                            finished += 1
                    elif line.startswith("error: ") or ": error: " in line:
                        errors += 1
        except OSError:
            continue
    return (f"iOS log counts: compile={compiling} link={links} tests_started={started} "
            f"tests_finished={finished} errors={errors}")


if __name__ == "__main__":
    reports = Path(sys.argv[1])
    if "--watch" in sys.argv:
        while True:
            time.sleep(180)
            print(counts(reports), flush=True)
    else:
        print(counts(reports))
