"""Local dispatch fallback. No checkout, build, or deployment runs on this machine."""

import argparse
import hashlib
import json
import re
import subprocess


FARM = "Mom-s-Food/goodfood-deploy-farm"
APP = "Mom-s-Food/goodfood-main"


def get(path):
    return json.loads(subprocess.check_output(["gh", "api", path]))


def digest(sha):
    if not re.fullmatch("[a-f0-9]{40}", sha):
        raise ValueError("Invalid main revision")
    return hashlib.sha256(sha.encode("ascii")).hexdigest()


def dispatch():
    subprocess.run([
        "gh", "workflow", "run", "verify.yml", "--repo", FARM,
        "--ref", "main", "-f", "deploy=true",
    ], check=True)


def check(allow_dispatch):
    actions = f"repos/{FARM}/actions"
    scheduled = get(
        f"{actions}/workflows/verify.yml/runs?event=schedule&status=success"
        "&branch=main&per_page=2&created=%3E%3D2026-12-14T04%3A41%3A19Z"
    )["workflow_runs"]
    if len({run["id"] for run in scheduled}) >= 2:
        return "retire"

    revision = digest(get(f"repos/{APP}/git/ref/heads/main")["object"]["sha"])
    # This fallback covers private-only changes. Native triggers handle farm revisions.
    caches = get(f"{actions}/caches?ref=refs/heads/main&key=staged-&per_page=100")
    if any(re.fullmatch(r"staged-[a-f0-9]{40}-" + revision, item["key"])
           for item in caches["actions_caches"]):
        return "verified"
    # The workflow's shared concurrency group remains the final guard against races.
    runs = get(f"{actions}/runs?per_page=100")["workflow_runs"]
    if any(run["status"] != "completed" for run in runs):
        return "busy"
    if not allow_dispatch:
        return "would-dispatch"
    dispatch()
    return "dispatched"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dispatch", action="store_true", help="allow public verification and staging")
    print(check(parser.parse_args().dispatch))
