#!/usr/bin/env python3
"""
get_recommendations()'s "training_needed" check fires when an agent's
success_rate drops below 0.7 (performance.py's own comparison), but the
"issue" text it wrote told the reader the target was 95% - a number
nothing in this method ever actually checks against. Every single firing
of this recommendation stated a false threshold, unconditionally; it was
never about one bad input, the disclosed number was just wrong.

Confirmed live before fixing: an agent at 80% success - below the text's
claimed 95% target, above the code's real 0.7 threshold - got no
recommendation at all, proving 95% was never the operative number:

    >>> m = AgentMetrics(agent_id="bob", name="Bob", department="engineering")
    >>> m.success_rate = 0.8
    >>> analytics.agent_metrics["bob"] = m
    >>> analytics.get_recommendations()
    []  # nothing flagged, even though 80% < the claimed 95% target

And an agent genuinely below the real threshold (0.6) got a recommendation
whose own text read "Success rate 60% below target 95%" - internally
inconsistent with the 0.7 the code actually used to decide to fire at all.

Fixed by naming the threshold once (`low_success_rate_threshold = 0.7`)
and using that same value in both the comparison and the disclosed target,
per CLAUDE.md's "if a number is not what its name claims, say so where
it is computed" rule - applied here by making the claim true instead,
since the code's own behavior (who gets flagged) is the real, already-live
threshold; changing 0.7 itself would be a policy call for the owner, not
a text-accuracy fix.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import glob
import pathlib

from performance import PerformanceAnalytics


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def _agent_with_success_rate(analytics: PerformanceAnalytics, agent_id: str, name: str,
                              successes: int, failures: int):
    """Drive success_rate to successes/(successes+failures) through the
    real record_task() path, not by poking the field directly."""
    for _ in range(successes):
        analytics.record_task(agent_id, name, "engineering", quality=4.0, duration=2.0, cost=10.0, success=True)
    for _ in range(failures):
        analytics.record_task(agent_id, name, "engineering", quality=4.0, duration=2.0, cost=10.0, success=False)


def _training_recs(analytics: PerformanceAnalytics, agent_name: str):
    return [r for r in analytics.get_recommendations()
            if r["type"] == "training_needed" and r["agent"] == agent_name]


def test_below_threshold_discloses_the_real_target():
    print_section("1. Below The Real 0.7 Threshold - Flagged, With The Real Target In The Text")

    analytics = PerformanceAnalytics(data_file="data/test_training_needed1.json")
    _agent_with_success_rate(analytics, "alice", "Alice", successes=4, failures=6)  # 40%

    flagged = _training_recs(analytics, "Alice")
    print(f"  recommendations: {flagged}")
    assert len(flagged) == 1
    assert "40%" in flagged[0]["issue"]
    assert "70%" in flagged[0]["issue"], "the disclosed target must match the threshold the code actually used"
    assert "95%" not in flagged[0]["issue"], "95% was never the real threshold - the old text lied about it"


def test_between_old_and_new_threshold_is_not_flagged():
    print_section("2. 80% Success - Below The Old (Fictional) 95% Target, Above The Real 0.7 One")

    analytics = PerformanceAnalytics(data_file="data/test_training_needed2.json")
    _agent_with_success_rate(analytics, "bob", "Bob", successes=8, failures=2)  # 80%

    flagged = _training_recs(analytics, "Bob")
    print(f"  recommendations: {flagged}")
    assert flagged == [], (
        "80% success is above the real 0.7 threshold and must not be flagged - "
        "if this fires, 0.7 is no longer the operative threshold and the fix regressed"
    )


def test_exactly_at_threshold_is_not_flagged():
    print_section("3. Exactly 70% - The Boundary Itself Stays Quiet (Comparison Is Strict '<')")

    analytics = PerformanceAnalytics(data_file="data/test_training_needed3.json")
    _agent_with_success_rate(analytics, "carol", "Carol", successes=7, failures=3)  # exactly 70%

    flagged = _training_recs(analytics, "Carol")
    print(f"  recommendations: {flagged}")
    assert flagged == []


def main():
    print("\n" + "=" * 60)
    print("  TRAINING_NEEDED THRESHOLD-DISCLOSURE REGRESSION TEST")
    print("=" * 60)

    for f in glob.glob("data/test_training_needed*.json"):
        pathlib.Path(f).unlink(missing_ok=True)

    test_below_threshold_discloses_the_real_target()
    test_between_old_and_new_threshold_is_not_flagged()
    test_exactly_at_threshold_is_not_flagged()

    print("\n" + "=" * 60)
    print("  [OK] All training_needed threshold-disclosure tests passed!")
    print("=" * 60 + "\n")

    for f in glob.glob("data/test_training_needed*.json"):
        pathlib.Path(f).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
