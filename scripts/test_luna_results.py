"""Synthetic public-runner checks. Never load real requests or credentials."""
import contextlib
import hashlib
import io
from pathlib import Path
import runpy
import tempfile
import unittest


summarize = runpy.run_path(str(Path(__file__).with_name("luna-results.py")))["summarize"]


def digest(version, schema=b"{}"):
    return hashlib.sha256(version.encode() + b"\n\0" + schema).hexdigest()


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
        report["mealPhotoPrompt"] = dict(reference="meal_photo@10", sha256=digest("10"))
    return report


class Checks(unittest.TestCase):
    def test_photo_pairing_diagnostics_require_complete_unique_categories(self):
        diagnose = runpy.run_path(str(Path(__file__).with_name("luna-results.py")))["photo_diagnostics"]
        failures = [dict(case=f"private{i}", reasons=[
            "items: 2 returned do not match the 2 expected", "photo pairing: " + cause])
            for i, cause in enumerate(("missing", "extra", "both", "conflict"))]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            diagnose(failures)
        for category in ("missing", "extra", "both", "conflict"):
            self.assertIn(f"Photo cases pairing_{category} 1\n", out.getvalue())
        self.assertNotIn("private", out.getvalue())
        for invalid in ([], ["photo pairing: private"],
                        ["photo pairing: missing", "photo pairing: both"]):
            failures[0]["reasons"][1:] = invalid
            with contextlib.redirect_stdout(io.StringIO()) as out:
                diagnose(failures)
            self.assertNotIn("pairing_", out.getvalue())
            self.assertNotIn("private", out.getvalue())

    def test_full_development_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "versions.txt"
            schema = b"{}\n"
            (ledger.parent / "v10.md").write_bytes(b"10\n")
            (ledger.parent / "schema.json").write_bytes(schema)
            ledger.write_text("10 " + digest("10", schema) + "\n")
            report = fixture()
            pair = report["pairs"][0]
            pair["routes"][0]["stats"]["calls"] = 154
            suite = pair["suites"][0]
            suite["caseRuns"] = 154
            suite["failures"] = [
                dict(case="PRIVATE1", reasons=["shot: got PRIVATE, want meal",
                     "items: 2 returned do not match the 2 expected", "place: got PRIVATE"]),
                dict(case="PRIVATE2", reasons=["items: 1 returned do not match the 2 expected"]),
                dict(case="PRIVATE3", reasons=["items: 3 returned do not match the 2 expected"]),
                dict(case="PRIVATE4", reasons=["items[0]: an expected ingredient is missing",
                     "items[1]: an expected ingredient is missing", "PRIVATE"]),
            ]
            names = ("top1_food_accuracy", "paired_calories_median_abs_pct_error",
                     "item_grams_log_error_sd", "calories_within_40pct_share",
                     "no_people_mentioned_share")
            suite["metrics"] = [dict(metric=n, passed=77, total=154, score=.5,
                                     threshold=.65, meets=False) for n in names]
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertTrue(summarize(report, full=True, version="10", ledger=ledger))
            self.assertIn("77/154. Calls 154. Cost in micro USD 40.", out.getvalue())
            self.assertEqual(out.getvalue().count(" threshold "), 5)
            self.assertNotIn("PRIVATE", out.getvalue())
            for cause in ("shot", "fewer_items", "same_count_mismatch", "more_items",
                          "ingredient", "place"):
                self.assertIn(f"Photo cases {cause} 1\n", out.getvalue())

    def test_incomplete_photo_run_keeps_usage_without_claiming_accuracy(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "versions.txt"
            (ledger.parent / "v10.md").write_bytes(b"10\n")
            (ledger.parent / "schema.json").write_bytes(b"{}")
            ledger.write_text("10 " + digest("10") + "\n")
            report = fixture()
            pair = report["pairs"][0]
            pair["pair"]["effort"] = "high"
            stats = pair["routes"][0]["stats"]
            suite = pair["suites"][0]
            suite.update(caseRuns=154, failures=[dict(case="PRIVATE", reasons=["PRIVATE"])])
            suite["metrics"][0].update(passed=0, total=154, score=0, threshold=.7, meets=False)
            # With no paired plates the remaining metrics may be absent or undefined.
            suite["metrics"].append(dict(metric="paired_calories_median_abs_pct_error", score=None))
            for calls, unavailable, cost in ((308, 308, 0), (155, 1, 30)):
                stats.update(calls=calls, unavailable=unavailable, costMicroUsd=cost, retries=calls - 154)
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertTrue(summarize(report, full=True, version="10", ledger=ledger, effort="high"))
                message = out.getvalue()
                self.assertIn(f"Calls {calls}. Cost in micro USD {cost}.", message)
                self.assertIn(f"Unavailable {unavailable}.", message)
                self.assertIn(f"Retries {calls - 154}.", message)
                self.assertIn("Incomplete", message)
                for label in ("top1_food_accuracy", "threshold", "flagged", "PRIVATE"):
                    self.assertNotIn(label, message)
            stats.update(calls=308, unavailable=308, retries=154, unavailableCauses={"http429": 5, "breaker": 303})
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertTrue(summarize(report, full=True, version="10", ledger=ledger, effort="high"))
            self.assertIn("Unavailable http429 5", out.getvalue())
            self.assertIn("Unavailable breaker 303", out.getvalue())
            self.assertNotIn("PRIVATE", out.getvalue())
            for bad in ({"PRIVATE": 308}, {"other": 307}, {"http408": True, "timeout": 307},
                        {"connection": -1, "http5xx": 309}, {"failed200": "PRIVATE"}, []):
                stats["unavailableCauses"] = bad
                with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(ValueError):
                    summarize(report, full=True, version="10", ledger=ledger, effort="high")
                self.assertNotIn("PRIVATE", out.getvalue())
            del stats["unavailableCauses"]
            stats["retries"] = "PRIVATE"
            with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(ValueError):
                summarize(report, full=True, version="10", ledger=ledger, effort="high")
            self.assertNotIn("PRIVATE", out.getvalue())

    def test_pinned_versions_require_matching_report_and_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "versions.txt"
            schema = b"  {}\n"
            (ledger.parent / "schema.json").write_bytes(schema)
            for v in ("10", "11"):
                (ledger.parent / f"v{v}.md").write_bytes(v.encode() + b"\n")
            ledger.write_text("10 " + digest("10", schema) + "\n11 " + digest("11", schema) + "\n")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                report = fixture()
                self.assertFalse(summarize(report, version="10", ledger=ledger))
                report["mealPhotoPrompt"] = dict(reference="meal_photo@11", sha256=digest("11"))
                self.assertFalse(summarize(report, version="11", ledger=ledger))
                self.assertFalse(summarize(fixture(True), safety=True))
            self.assertNotIn(digest("10"), out.getvalue())
            with self.assertRaises(ValueError):
                report = fixture()
                report["mealPhotoPrompt"]["sha256"] = digest("10", schema)
                summarize(report, version="10", ledger=ledger)
            (ledger.parent / "schema.json").write_bytes(schema.strip())
            with self.assertRaises(ValueError):
                summarize(fixture(), version="10", ledger=ledger)
            (ledger.parent / "schema.json").write_bytes(schema)
            for group in ("routes", "suites"):
                report = fixture(True)
                report["pairs"][0][group][0]["route"] = "meal_photo"
                with self.assertRaises(ValueError):
                    summarize(report, safety=True)
            for field, value in [("reference", "meal_photo@11"), ("sha256", digest("11")),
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
