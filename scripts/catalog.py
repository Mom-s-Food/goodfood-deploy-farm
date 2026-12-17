"""Run the verified private drill without inheriting runner credentials or emitting private text."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

LAST = 15
MARKER = re.compile(rb"Catalog stage ([1-9]|1[0-5]) (passed|failed)\n")
TIMING = re.compile(rb"Catalog minute (0|[1-9]|[1-3][0-9]|40) (?:stage (2|3|4|12|13|14)|source ([1-4]))\n")


def summary(log, code):
    """Publish the consecutive completed stages and at most one failure, never raw bytes."""
    passed = 0
    reason = None
    finished = {}
    observed = {}
    latest = 0
    while line := log.readline(128):
        if not line.endswith(b"\n"):
            # Ignore an entire oversized or unterminated record, including any apparent suffix.
            reserved = line.startswith(b"Catalog minute ")
            while line and not line.endswith(b"\n"):
                line = log.readline(128)
            if reserved:
                code = 1
                break
            continue
        # Optional elapsed timing never counts toward a stage. Reject duplicate, misplaced,
        # backwards or out-of-range markers. Output is always reconstructed from bounded ints.
        if line.startswith(b"Catalog minute "):
            mark = TIMING.fullmatch(line)
            if not mark or int(mark[1]) < latest:
                code = 1
                break
            latest = int(mark[1])
            if mark[2]:
                if int(mark[2]) != passed or passed in finished or (passed == 12 and observed):
                    code = 1
                    break
                finished[passed] = latest
            else:
                source = int(mark[3])
                if passed != 12 or source <= max(observed, default=0):
                    code = 1
                    break
                observed[source] = latest
            continue
        if passed == 12 and line in (b"Catalog import deadline\n", b"Catalog import refused\n"):
            reason = "deadline reached" if line == b"Catalog import deadline\n" else "command refused"
            break
        match = MARKER.fullmatch(line)
        if not match:
            continue
        if int(match[1]) != passed + 1 or match[2] != b"passed":
            code = 1
            break
        passed += 1
    success = code == 0 and passed == LAST
    if not success:
        passed = min(passed, LAST - 1)
    for number in range(1, passed + 1):
        print(f"Catalog stage {number} passed")
        if number in finished:
            print(f"Catalog stage {number} finished in minute {finished[number]}")
        if number == 12:
            for source, minute in observed.items():
                print(f"Catalog input {source} observed in minute {minute}")
    if not success:
        if reason is not None:
            print(f"Catalog stage 13: {reason}")
        print(f"Catalog stage {passed + 1} failed")
    return 0 if success else 1


def environment(work, home):
    env = {"PATH": f"{home / '.cargo/bin'}:/usr/local/bin:/usr/bin:/bin",
           "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
           "RUSTUP_HOME": str(home / ".rustup"), "RUSTUP_TOOLCHAIN": "1.99.1"}
    for key in ("HOME", "TMPDIR", "CARGO_HOME"):
        path = work / key
        path.mkdir(mode=0o700)
        env[key] = str(path)
    return env


def cleanup(runner):
    private = runner / "goodfood"
    if private.is_symlink() or private.resolve() != private:
        raise ValueError()
    for path in (private / "catalog-work", private / "source"):
        if path.exists():
            shutil.rmtree(path)
    (runner / "check-main.log").unlink(missing_ok=True)


def run():
    runner = Path(os.environ["RUNNER_TEMP"])
    if not runner.is_absolute() or runner.resolve() != runner or runner == runner.parent:
        raise ValueError()
    if sys.argv[1:] == ["--clean"]:
        cleanup(runner)
        return 0
    if sys.argv[1:]:
        raise ValueError()
    source = runner / "goodfood/source"
    driver = source / "tests/drills/catalog_arm64.py"
    if not driver.is_file() or driver.resolve() != driver:
        raise ValueError()
    # The checkout log is never needed by the private process.
    (runner / "check-main.log").unlink(missing_ok=True)
    # Keep scratch at a known private path so always() can clean interrupted runs.
    directory = source.parent / "catalog-work"
    directory.mkdir(mode=0o700)
    try:
        env = environment(directory, Path(os.environ["HOME"]))
        with tempfile.TemporaryFile(dir=directory) as log:
            result = subprocess.run(
                ["timeout", "--kill-after=30s", "41m", "/usr/bin/python3", "-IB",
                 "tests/drills/catalog_arm64.py", "--disposable"],
                cwd=source, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            )
            log.seek(0)
            return summary(log, result.returncode)
    finally:
        shutil.rmtree(directory)


if __name__ == "__main__":
    try:
        sys.exit(run())
    except Exception:
        sys.exit(1)
