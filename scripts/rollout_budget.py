"""Share the verification deadline with the staging runner."""
import os
import time


def rollout_minutes(deadline: int, now: int) -> int:
    remaining = deadline - now
    # Leave a minute for cleanup and runner handoff. deploy.sh also checks
    # the absolute deadline on the next runner, including after queue delays.
    if not 120 <= remaining <= 45 * 60:
        raise ValueError("Invalid or exhausted farm deadline")
    return remaining // 60 - 1


if __name__ == "__main__":
    print("minutes=" + str(rollout_minutes(int(os.environ["FARM_DEADLINE"]), int(time.time()))))
