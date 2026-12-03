#!/usr/bin/env python3
"""
AgentMetrics.get_quality_trend() compares a recent window of quality scores
against an older one. Checkpoint 94's research fork constructed cases in the
window < total < window*2 band, found the comparison "dampens the trend
signal... but no constructed case flipped its direction vs. the true
signal", and explicitly ruled it "could be nicer, not provably wrong" -
left alone.

That verdict didn't hold at the one point it never tried: total == window
exactly. Pre-fix, `older` fell back to `self.quality_scores[:window]`
whenever `total < window*2` - at `total == window`, that slice is the
*entire* history, identical to `recent = scores[-window:]` (also the entire
history). Not overlapping, not dampened - the exact same values on both
sides, so `recent_avg - older_avg == 0.0` was mathematically guaranteed
regardless of what those `window` scores actually were.

Confirmed live before fixing: five strictly decreasing scores (5,4,3,2,1 -
as unambiguous a decline as a trend detector will ever see) read
`(0.0, "stable")`. Worse, this is exactly the boundary where the method
stops returning "insufficient_data" and starts being trusted by
get_recommendations()'s quality_decline check (see
tests/test_quality_trend_recommendation.py) - so a newly-ramped-up agent's
very first trend reading is the one guaranteed to be wrong in this way.

Fixed: the "insufficient data" cutoff is now `window + 1`, not `window` -
you need at least one score *before* the recent window to have any older
reference point at all. And below `window*2` total scores, `older` now
draws only from `scores[:-window]` (strictly before `recent`) instead of
`scores[:window]`, so the two windows can never overlap at any count, not
just not-identically-overlap at the one boundary this test targets.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from performance import AgentMetrics, PerformanceAnalytics


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def _agent_with_scores(agent_id: str, scores) -> AgentMetrics:
    m = AgentMetrics(agent_id=agent_id, name=agent_id, department="engineering")
    for q in scores:
        m.update(quality=q, duration=1.0, cost=10.0, success=True)
    return m


def test_exactly_window_scores_is_insufficient_data_not_a_false_stable():
    print_section("1. Exactly `window` Scores: No Older Reference Exists Yet")

    agent = _agent_with_scores("a1", [5.0, 4.0, 3.0, 2.0, 1.0])
    trend, direction = agent.get_quality_trend()
    print(f"  scores: {agent.quality_scores}")
    print(f"  get_quality_trend(): ({trend}, {direction!r})")

    # Pre-fix this was (0.0, "stable") - a guaranteed false reading, not a
    # measured one, because `recent` and `older` were the same 5 elements.
    assert direction == "insufficient_data"
    assert trend == 0.0


def test_window_plus_one_scores_correctly_reads_declining():
    print_section("2. One Score Past The Boundary: A Real Older Reference Now Exists")

    # 6 scores, window=5: recent = last 5 ([5,4,3,2,1]), older = the one
    # score before them ([5]). A genuine decline, and now measurable.
    agent = _agent_with_scores("a2", [5.0, 5.0, 4.0, 3.0, 2.0, 1.0])
    trend, direction = agent.get_quality_trend()
    print(f"  scores: {agent.quality_scores}")
    print(f"  get_quality_trend(): ({trend}, {direction!r})")
    assert direction == "declining"
    assert trend < -0.1


def test_window_plus_one_scores_correctly_reads_improving():
    print_section("3. Same Boundary, Mirrored: A Real Improvement Is Also Caught")

    agent = _agent_with_scores("a3", [1.0, 1.0, 2.0, 3.0, 4.0, 5.0])
    trend, direction = agent.get_quality_trend()
    print(f"  scores: {agent.quality_scores}")
    print(f"  get_quality_trend(): ({trend}, {direction!r})")
    assert direction == "improving"
    assert trend > 0.1


def test_fewer_than_window_scores_still_insufficient_data():
    print_section("4. Fewer Than `window` Scores: Unchanged Behavior")

    agent = _agent_with_scores("a4", [5.0, 1.0])
    assert agent.get_quality_trend()[1] == "insufficient_data"


def test_window_times_two_regime_unchanged():
    print_section("5. Full Double-Window Case: Byte-Identical To Before This Fix")

    # The exact fixture tests/test_quality_trend_recommendation.py already
    # pins at 10 scores (window*2) - that branch of the code didn't change,
    # so this must keep reading exactly as it always has.
    agent = _agent_with_scores("a5", [4.8, 4.7, 4.9, 4.6, 4.8, 3.2, 3.0, 2.8, 3.1, 2.9])
    trend, direction = agent.get_quality_trend()
    print(f"  get_quality_trend(): ({trend}, {direction!r})")
    assert direction == "declining"
    assert abs(trend - (-1.76)) < 0.01


def test_boundary_decline_now_reaches_get_recommendations_once_past_it():
    print_section("6. The Real Consumer: get_recommendations() At And Past The Boundary")

    analytics = PerformanceAnalytics(data_file="data/test_quality_trend_boundary.json")

    # Exactly `window` tasks: genuinely not enough history yet - correctly
    # silent, same as it always was below the threshold.
    for q in [5.0, 4.0, 3.0, 2.0, 1.0]:
        analytics.record_task("b1", "Boundary-Agent", "engineering",
                               quality=q, duration=1.0, cost=10.0, success=True)
    recs = analytics.get_recommendations()
    decline = [r for r in recs if r["type"] == "quality_decline" and r["agent"] == "Boundary-Agent"]
    print(f"  at exactly window(5) tasks, quality_decline recs: {decline}")
    assert decline == []

    # One more real task, still declining: now there's a genuine older
    # reference point, and the signal reaches the recommendation engine.
    analytics.record_task("b1", "Boundary-Agent", "engineering",
                           quality=0.5, duration=1.0, cost=10.0, success=True)
    recs = analytics.get_recommendations()
    decline = [r for r in recs if r["type"] == "quality_decline" and r["agent"] == "Boundary-Agent"]
    print(f"  at window+1(6) tasks, quality_decline recs: {decline}")
    assert len(decline) == 1


def main():
    print("\n" + "=" * 60)
    print("  QUALITY TREND WINDOW-BOUNDARY REGRESSION TEST")
    print("=" * 60)

    test_exactly_window_scores_is_insufficient_data_not_a_false_stable()
    test_window_plus_one_scores_correctly_reads_declining()
    test_window_plus_one_scores_correctly_reads_improving()
    test_fewer_than_window_scores_still_insufficient_data()
    test_window_times_two_regime_unchanged()
    test_boundary_decline_now_reaches_get_recommendations_once_past_it()

    print("\n" + "=" * 60)
    print("  [OK] All quality trend window-boundary tests passed!")
    print("=" * 60 + "\n")

    import pathlib
    pathlib.Path("data/test_quality_trend_boundary.json").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
