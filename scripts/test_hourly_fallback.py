"""Offline tests for the retired, verification-only local poller."""
import unittest
from unittest.mock import patch

import hourly_fallback as poll


class FallbackTest(unittest.TestCase):
    def check(self, *, scheduled=(), caches=(), runs=(), dispatch=True, cutover="true", expected):
        variables = [] if cutover is None else [{"name": "PRODUCTION_CUTOVER", "value": cutover}]
        with patch.object(poll, "get", side_effect=[
            {"workflow_runs": list(scheduled)},
            {"variables": variables, "total_count": len(variables)},
            {"object": {"sha": "a" * 40}},
            {"object": {"sha": "b" * 40}},
            {"actions_caches": list(caches)}, {"workflow_runs": list(runs)},
        ]) as read, patch.object(poll.subprocess, "run") as send:
            self.assertEqual(poll.check(dispatch), expected)
            if expected == "dispatched":
                send.assert_called_once_with([
                    "gh", "workflow", "run", "verify.yml", "--repo",
                    "Mom-s-Food/goodfood-deploy-farm", "--ref", "main",
                ], check=True)
            else:
                send.assert_not_called()
            if expected == "retire":
                self.assertEqual(read.call_count, 1)
            elif expected == "blocked":
                self.assertEqual(read.call_count, 2)
            else:
                key = "checked-" + "b" * 40 + "-" + poll.digest("a" * 40)
                self.assertIn(f"&key={key}&", read.call_args_list[4].args[0])

    def test_only_exact_cutover_allows_checking_private_main(self):
        for value in (None, "", "false", "FALSE", "TRUE", " true", "true ", True):
            with self.subTest(value=value):
                self.check(cutover=value, expected="blocked")

    def test_incomplete_or_ambiguous_cutover_listing_fails_closed(self):
        variable = {"name": "PRODUCTION_CUTOVER", "value": "true"}
        for entries in ([variable], [variable, variable]):
            with self.subTest(entries=entries), patch.object(poll, "get", side_effect=[
                {"workflow_runs": []}, {"variables": entries, "total_count": 2},
            ]), patch.object(poll.subprocess, "run") as send:
                self.assertEqual(poll.check(True), "blocked")
                send.assert_not_called()

    def test_old_delivery_and_manual_markers_do_not_count_as_verification(self):
        suffix = "-" + "b" * 40 + "-" + poll.digest("a" * 40)
        self.check(caches=[{"key": "staged" + suffix}], expected="dispatched")
        self.check(caches=[{"key": "tested" + suffix}], expected="dispatched")
        self.check(caches=[{"key": "checked-" + "c" * 40 + "-" + poll.digest("a" * 40)}], expected="dispatched")

    def test_two_distinct_successful_schedules_stop(self):
        self.check(scheduled=[{"id": 1}, {"id": 2}], cutover=None, expected="retire")
        self.check(scheduled=[{"id": 1}, {"id": 1}], expected="dispatched")

    def test_pinned_application_already_verified(self):
        key = "checked-" + "b" * 40 + "-" + poll.digest("a" * 40)
        self.check(caches=[{"key": key}], expected="verified")
        self.check(caches=[{"key": key + "-other"}], expected="dispatched")

    def test_any_unfinished_farm_run_blocks_dispatch(self):
        for state in ("queued", "waiting", "in_progress", "requested", "pending"):
            self.check(runs=[{"status": state}], expected="busy")

    def test_idle_dry_run_and_dispatch(self):
        self.check(dispatch=False, expected="would-dispatch")
        self.check(runs=[{"status": "completed"}], expected="dispatched")

    def test_unknown_revision_fails_closed(self):
        with self.assertRaises(ValueError):
            poll.digest("unknown")
