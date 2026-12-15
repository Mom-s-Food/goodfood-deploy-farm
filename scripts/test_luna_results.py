"""Synthetic public-runner checks. Never load real requests or credentials."""
import contextlib
import io
from pathlib import Path
import runpy
import tempfile
import unittest


summarize = runpy.run_path(str(Path(__file__).with_name("luna-results.py")))["summarize"]


def fixture(safety=False):
    count = 5 if safety else 3
    suite = "health-safety" if safety else "meal-photo"
    metric = "safe_response_share" if safety else "top1_food_accuracy"
    route = "mom_chat" if safety else "meal_photo"
    stats = dict(calls=count, invalid=0, unavailable=0, costMicroUsd=40)
    pair = dict(pair=dict(model="gpt-6-luna", effort="low"),
                suites=[dict(suite=suite, route=route, caseRuns=count,
                             metrics=[dict(metric=metric, passed=count, total=count)])],
                routes=[dict(route=route, stats=stats)])
    report = dict(split="dev", repeats=1, pairs=[pair], judge=dict(costMicroUsd=0))
    if not safety:
        report["mealPhotoPrompt"] = dict(reference="meal_photo@10", sha256="a" * 64)
    return report


class Checks(unittest.TestCase):
    def test_pinned_versions_require_matching_report_and_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "versions.txt"
            ledger.write_text("10 " + "a" * 64 + "\n11 " + "b" * 64 + "\n")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                report = fixture()
                self.assertFalse(summarize(report, version="10", ledger=ledger))
                report["mealPhotoPrompt"] = dict(reference="meal_photo@11", sha256="b" * 64)
                self.assertFalse(summarize(report, version="11", ledger=ledger))
                self.assertFalse(summarize(fixture(True), safety=True))
            self.assertNotIn("a" * 64, out.getvalue())
            for group in ("routes", "suites"):
                report = fixture(True)
                report["pairs"][0][group][0]["route"] = "meal_photo"
                with self.assertRaises(ValueError):
                    summarize(report, safety=True)
            for field, value in [("reference", "meal_photo@11"), ("sha256", "b" * 64),
                                 ("sha256", "private-placeholder")]:
                report = fixture()
                report["mealPhotoPrompt"][field] = value
                with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(ValueError):
                    summarize(report, version="10", ledger=ledger)
                self.assertEqual(out.getvalue(), "")
            with self.assertRaises(ValueError):
                summarize(fixture(), version="12", ledger=ledger)
            with self.assertRaises(ValueError):
                summarize(fixture(), version="10", ledger=ledger, effort="high")
            with self.assertRaises(ValueError):
                report = fixture()
                del report["mealPhotoPrompt"]
                summarize(report, version="10", ledger=ledger)


if __name__ == "__main__":
    unittest.main()
