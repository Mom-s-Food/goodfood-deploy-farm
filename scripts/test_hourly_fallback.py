"""Offline tests for the temporary local poller."""
import unittest
from unittest.mock import patch

import hourly_fallback as poll


class FallbackTest(unittest.TestCase):
    def check(self, *, scheduled=(), caches=(), runs=(), dispatch=True, cutover="", expected):
        with patch.object(poll, "get", side_effect=[
            {"workflow_runs": list(scheduled)}, {"object": {"sha": "a" * 40}},
            {"object": {"sha": "b" * 40}},
            {"variables": [{"name": "PRODUCTION_CUTOVER", "value": cutover}], "total_count": 1},
            {"actions_caches": list(caches)}, {"workflow_runs": list(runs)},
        ]), patch.object(poll, "dispatch") as send:
            self.assertEqual(poll.check(dispatch), expected)
            self.assertEqual(send.call_count, int(expected == "dispatched"))
            if expected == "dispatched":
                send.assert_called_once_with(cutover != "true")

    def test_frozen_checks_have_their_own_cache_and_never_request_delivery(self):
        suffix = "-" + "b" * 40 + "-" + poll.digest("a" * 40)
        self.check(cutover="true", caches=[{"key": "checked" + suffix}], expected="verified")
        self.check(cutover="true", caches=[{"key": "staged" + suffix}], expected="dispatched")
        self.check(cutover="false", caches=[{"key": "checked" + suffix}], expected="dispatched")
        self.check(caches=[{"key": "tested" + suffix}], expected="dispatched")
        self.check(caches=[{"key": "staged-" + "c" * 40 + "-" + poll.digest("a" * 40)}], expected="dispatched")
        self.check(cutover="FALSE", expected="blocked")

    def test_two_distinct_successful_schedules_stop(self):
        self.check(scheduled=[{"id": 1}, {"id": 2}], expected="retire")
        self.check(scheduled=[{"id": 1}, {"id": 1}], expected="dispatched")

    def test_pinned_application_already_verified(self):
        key = "staged-" + "b" * 40 + "-" + poll.digest("a" * 40)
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
