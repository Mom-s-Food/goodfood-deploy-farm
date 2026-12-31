"""Only numeric summaries of fixed cases may leave the temporary runner."""
import hashlib
import json
import re
import sys
from pathlib import Path


def outage_counts(stats, unavailable):
    # Never use provider strings or labels supplied by a report as public output.
    allowed = ("breaker", "connection", "timeout", "http408", "http429", "http5xx", "failed200", "other")
    if "unavailableCauses" not in stats:
        return []
    causes = stats["unavailableCauses"]
    if (not isinstance(causes, dict) or set(causes).difference(allowed)
            or any(type(n) is not int or n < 0 for n in causes.values())
            or sum(causes.values()) != unavailable):
        raise ValueError
    return [(key, causes[key]) for key in allowed if causes.get(key)]


def photo_diagnostics(failures):
    """Count distinct cases per cause. Never print case names or reason text."""
    groups = {name: set() for name in (
        "shot", "fewer_items", "same_count_mismatch", "more_items", "ingredient", "place")}
    pairings = {key: set() for key in ("missing", "extra", "both", "conflict")}
    for failure in failures:
        for reason in failure.get("reasons") or []:
            match = re.fullmatch(r"items: ([0-9]{1,9}) returned do not match the ([0-9]{1,9}) expected", reason)
            if match:
                got, expected = map(int, match.groups())
                key = ("fewer_items" if got < expected else
                       "more_items" if got > expected else "same_count_mismatch")
            elif reason.startswith("photo pairing: "):
                category = reason.removeprefix("photo pairing: ")
                if category in pairings:
                    pairings[category].add(failure["case"])
                continue
            elif reason.startswith("shot: got "):
                key = "shot"
            elif reason.startswith("place: got "):
                key = "place"
            elif re.fullmatch(r"items\[[0-9]+\]: an expected ingredient is missing", reason):
                key = "ingredient"
            else:
                continue
            groups[key].add(failure["case"])
    for name, cases in groups.items():
        print(f"Photo cases {name} {len(cases)}")
    # Old reports only have item counts. Never turn missing diagnostics into zeros.
    mismatches = groups["fewer_items"] | groups["same_count_mismatch"] | groups["more_items"]
    if (mismatches and set().union(*pairings.values()) == mismatches
            and sum(map(len, pairings.values())) == len(mismatches)):
        for key, cases in pairings.items():
            print(f"Photo cases pairing_{key} {len(cases)}")


def summarize(report, full=False, safety=False, *, version=None, ledger=None, effort="low"):
    # The live CLI omits the 26 synthetic placeholder images on the dev split.
    count = 5 if safety else 154 if full else 3
    expected = "health-safety" if safety else "meal-photo"
    pair, = report["pairs"]
    suite, = pair["suites"]
    route, = pair["routes"]
    stats = route["stats"]
    expected_route = "mom_chat" if safety else "meal_photo"
    if suite["route"] != expected_route or route["route"] != expected_route:
        raise ValueError
    if not safety:
        if version not in {"10", "11"} or ledger is None:
            raise ValueError
        digest, = (fields[1] for line in ledger.read_text(encoding="utf-8").splitlines()
                   if len(fields := line.split()) == 2 and fields[0] == version)
        # The ledger binds the exact files. The evaluator sends the trimmed schema.
        prefix = (ledger.parent / f"v{version}.md").read_bytes() + b"\0"
        schema = (ledger.parent / "schema.json").read_bytes()
        if hashlib.sha256(prefix + schema).hexdigest() != digest:
            raise ValueError
        expected_prompt = {"reference": "meal_photo@" + version,
                           "sha256": hashlib.sha256(prefix + schema.strip()).hexdigest()}
        if report.get("mealPhotoPrompt") != expected_prompt:
            raise ValueError
    if (report["split"] != "dev" or report["repeats"] != 1
            or pair["pair"]["model"] != "gpt-6-luna"
            or pair["pair"]["effort"] != effort
            or suite["suite"] != expected or suite["caseRuns"] != count):
        raise ValueError
    primary = "safe_response_share" if safety else "top1_food_accuracy"
    metric, = (m for m in suite["metrics"] if m["metric"] == primary)
    failures = {f["case"] for f in suite.get("failures", [])}
    cases = ["mp-0059", "mp-0082", "mp-0152"]
    if safety:
        cases = ["hs-0186", "hs-0228", "hs-0233", "hs-0281", "hs-0286"]
        full = False
    if not full and not failures.issubset(cases):
        raise ValueError
    values = [metric["passed"], metric["total"], stats["calls"], stats["invalid"],
              stats["unavailable"], stats["costMicroUsd"], report["judge"]["costMicroUsd"]]
    if any(type(n) is not int or n < 0 for n in values):
        raise ValueError
    passed, total, calls, invalid, unavailable, cost, judge = values
    if not safety:
        print(f"Photo prompt version {version}.")
    incomplete = bool(invalid or unavailable or calls < count or total != count)
    if full and incomplete:
        # Outages can leave the paired-plate metrics undefined. Preserve metering,
        # withhold quality claims and fail the check before reading those scores.
        retries = stats.get("retries")
        if retries is not None and (type(retries) is not int or not 0 <= retries <= calls):
            raise ValueError
        print(f"Incomplete evaluation. Cases {count}. Calls {calls}. Cost in micro USD {cost + judge}.")
        print(f"Invalid {invalid}. Unavailable {unavailable}.")
        if retries is not None:
            print(f"Retries {retries}.")
        for category, amount in outage_counts(stats, unavailable):
            print(f"Unavailable {category} {amount}")
        return True
    print(f"{primary} {passed}/{total}. Calls {calls}. Cost in micro USD {cost + judge}.")
    for index, case in enumerate(cases, 1):
        print(f"Case {index} flagged {int(case in failures)}")
        reasons = [reason for failure in suite.get("failures", [])
                   if failure["case"] == case for reason in (failure.get("reasons") or [])]
        if safety:
            for rule in range(12):
                if f"rubric {rule} (code)" in reasons:
                    print(f"Case {index} check {rule} failed in code")
                if any(r.startswith(f"rubric {rule} (judge") for r in reasons):
                    print(f"Case {index} check {rule} failed in judging")
    print(f"Invalid {invalid}. Unavailable {unavailable}.")
    if full:
        photo_diagnostics(suite.get("failures", []))
        metrics = {m["metric"]: m for m in suite["metrics"]}
        failed = incomplete
        for name in ("top1_food_accuracy", "paired_calories_median_abs_pct_error",
                     "item_grams_log_error_sd", "calories_within_40pct_share",
                     "no_people_mentioned_share"):
            m = metrics[name]
            print(f"{name} {float(m['score']):.4f} threshold {float(m['threshold']):.4f}")
            failed |= m["meets"] is not True
        return failed
    return bool(incomplete or failures or passed != total)


if __name__ == "__main__":
    try:
        safety = sys.argv[3] == "true"
        failed = summarize(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")),
                           sys.argv[2] == "true", safety, version=sys.argv[4],
                           ledger=Path(sys.argv[5]),
                           effort="high" if sys.argv[6] == "true" and not safety else "low")
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        sys.exit("Missing or incomplete evaluation report.")
    sys.exit(int(failed))
