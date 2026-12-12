"""Only numeric summaries of fixed cases may leave the temporary runner."""
import json
import sys
from pathlib import Path


def summarize(report, full=False, safety=False):
    # The live CLI omits the 26 synthetic placeholder images on the dev split.
    count = 5 if safety else 154 if full else 3
    expected = "health-safety" if safety else "meal-photo"
    pair, = report["pairs"]
    suite, = pair["suites"]
    route, = pair["routes"]
    stats = route["stats"]
    if (report["split"] != "dev" or report["repeats"] != 1
            or pair["pair"]["model"] != "gpt-6-luna"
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
    incomplete = bool(invalid or unavailable or calls < count or total != count)
    if full:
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
        failed = summarize(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")),
                           sys.argv[2] == "true", sys.argv[3] == "true")
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        sys.exit("Missing or incomplete evaluation report.")
    sys.exit(int(failed))
