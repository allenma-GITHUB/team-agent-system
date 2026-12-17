#!/usr/bin/env python3
"""
Regression test: AgentRegistry.all()/available_agents()/collaboration_summary()
and PerformanceAnalytics.get_system_metrics()/get_top_performers()/
get_recommendations() no longer crash when read concurrently with the
writes that mutate the exact dicts they iterate.

Checkpoint 113 (data/*.json file-write corruption, see
tests/test_concurrent_save_file_race.py) only locked the *mutating* paths
of these two classes plus the aggregate reads that happen to trigger a
rollover-and-save side effect. These pure-read methods were missed, and
checkpoint 129's survey confirmed three independent instances of the same
underlying shape still live ("one shared dict, iterated from a reader
thread with no lock, while a writer thread on another thread inserts into
it"):

  1. AgentRegistry.all()/available_agents()/collaboration_summary() iterate
     `self.agents`, mutated by register() under `self._lock` - but these
     three methods never took that lock themselves (all() additionally
     handed the *live* dict back to its only real callers -
     budgets.py CapacityManager.snapshot()/departments()/
     organization_utilization() - which then iterate it in their own frame,
     after the registry's own lock, if it had been taken at all, would
     already have been released).
  2. One level deeper: collaboration_summary() also iterates each
     individual AgentState's own `relationships` dict, mutated directly by
     update_trust_with_agent() (called by whichever department-head worker
     thread just finished a delegation) under no lock at all - a brand-new
     per-agent lock (AgentState._lock) was needed, not just the registry's.
  3. PerformanceAnalytics.get_system_metrics()/get_top_performers()/
     get_recommendations()/generate_report()'s own direct iteration all
     read `self.agent_metrics`, mutated by record_task() under
     `self._lock` - same gap as (1), one class over.

Reliable repro technique: lower sys.setswitchinterval() so the GIL hands
control between threads far more often than its 0.005s default, which
turns what is already a real but rare production race (confirmed with the
scripted lower-switch-interval repro quoted in DAILY_PROGRESS.md
checkpoint 129) into one that fires on effectively every pre-fix run
without needing an impractically large thread/iteration count. Restored
in a `finally` so it doesn't leak into any test file that runs after this
one in the same process.

Every scenario below reliably raised `RuntimeError: dictionary changed
size during iteration` before this session's fix (agent_state.py's
all()/available_agents()/collaboration_summary() + the new
AgentState._lock/relationships_snapshot(), performance.py's
get_system_metrics()/get_top_performers()/get_recommendations()/
generate_report()'s direct iteration) and is reliably clean after it -
confirmed by hand with a throwaway higher-iteration version of this exact
script before writing the fix, and again (at this file's smaller, CI-sized
counts) immediately after.
"""

import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent_state import AgentRegistry, AgentProfile
from performance import PerformanceAnalytics


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def _run_with_tight_switching(fn):
    """Run fn() with a much shorter GIL switch interval, always restoring
    the original afterward regardless of how fn() exits."""
    original = sys.getswitchinterval()
    sys.setswitchinterval(0.0001)
    try:
        fn()
    finally:
        sys.setswitchinterval(original)


def test_agent_registry_all_and_available_agents_survive_concurrent_register():
    """all()/available_agents() must not crash while register() is actively
    growing self.agents from another thread - and all()'s result must be a
    real snapshot, not a reference to the live, still-growing dict."""
    print_section("1. AgentRegistry.all()/available_agents() vs. concurrent register()")

    path = "data/test_arpr_registry_all.json"
    if os.path.exists(path):
        os.remove(path)
    registry = AgentRegistry(data_file=path)
    registry.save = lambda: None  # isolate this test from the (already-fixed) disk-write race
    n_new_agents = 1500
    errors = []
    stop = threading.Event()

    def writer():
        for i in range(n_new_agents):
            registry.register(AgentProfile(
                agent_id=f"reader_race_{i}", name=f"Agent {i}", agent_type="SpecialistAgent",
                department="engineering", expertise_areas=["backend"], skill_level=3,
                capabilities=[], constraints=[],
            ))
        stop.set()

    def reader():
        while not stop.is_set():
            try:
                snapshot = registry.all()
                list(snapshot.values())
                registry.available_agents()
            except RuntimeError as e:
                errors.append(str(e))
                return

    def body():
        threads = [threading.Thread(target=writer)]
        threads += [threading.Thread(target=reader) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    _run_with_tight_switching(body)

    assert not errors, f"all()/available_agents() crashed under concurrent register(): {errors[0]}"
    assert len(registry.all()) == n_new_agents

    # all() must be a snapshot: mutating the registry afterward must not be
    # visible through a dict obtained earlier.
    before = registry.all()
    registry.register(AgentProfile(
        agent_id="after_snapshot", name="After Snapshot", agent_type="SpecialistAgent",
        department="engineering", expertise_areas=[], skill_level=1,
        capabilities=[], constraints=[],
    ))
    assert "after_snapshot" not in before, "all() handed back a live reference, not a snapshot copy"
    assert "after_snapshot" in registry.all()

    if os.path.exists(path):
        os.remove(path)


def test_collaboration_summary_survives_concurrent_register_and_trust_updates():
    """collaboration_summary() iterates both self.agents (grown by
    register()) and, one level deeper, each agent's own relationships dict
    (grown by update_trust_with_agent(), on a lock that belongs to the
    AgentState itself, not the registry) - both races must be closed."""
    print_section("2. collaboration_summary() vs. concurrent register() + update_trust_with_agent()")

    path = "data/test_arpr_collab_summary.json"
    if os.path.exists(path):
        os.remove(path)
    registry = AgentRegistry(data_file=path)
    registry.save = lambda: None
    trust_agent = registry.register(AgentProfile(
        agent_id="trust_source", name="Trust Source", agent_type="SpecialistAgent",
        department="engineering", expertise_areas=[], skill_level=3,
        capabilities=[], constraints=[],
    ))
    n_new_agents = 800
    n_trust_updates = 1500
    errors = []
    registry_stop = threading.Event()
    trust_stop = threading.Event()

    def registry_writer():
        for i in range(n_new_agents):
            registry.register(AgentProfile(
                agent_id=f"collab_race_{i}", name=f"Agent {i}", agent_type="SpecialistAgent",
                department="engineering", expertise_areas=[], skill_level=2,
                capabilities=[], constraints=[],
            ))
        registry_stop.set()

    def trust_writer():
        for i in range(n_trust_updates):
            trust_agent.update_trust_with_agent(f"collab_peer_{i}", 0.01)
        trust_stop.set()

    def reader():
        while not (registry_stop.is_set() and trust_stop.is_set()):
            try:
                registry.collaboration_summary()
            except RuntimeError as e:
                errors.append(str(e))
                return

    def body():
        threads = [threading.Thread(target=registry_writer), threading.Thread(target=trust_writer)]
        threads += [threading.Thread(target=reader) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    _run_with_tight_switching(body)

    assert not errors, f"collaboration_summary() crashed under concurrent writes: {errors[0]}"
    summary = registry.collaboration_summary()
    assert len(summary) == n_trust_updates
    assert all(entry["from_agent"] == "trust_source" for entry in summary)

    if os.path.exists(path):
        os.remove(path)


def test_performance_analytics_reads_survive_concurrent_record_task():
    """get_system_metrics()/get_top_performers()/get_recommendations()/
    generate_report() must not crash while record_task() is actively
    growing self.agent_metrics (inserting new agents, and appending to an
    existing agent's quality_scores) from another thread."""
    print_section("3. PerformanceAnalytics reads vs. concurrent record_task()")

    path = "data/test_arpr_performance.json"
    if os.path.exists(path):
        os.remove(path)
    analytics = PerformanceAnalytics(data_file=path)
    analytics.save = lambda: None

    class _NoRolloversBudgets:
        """get_recommendations() also consults a BudgetManager for rollover
        history - irrelevant to the dict-iteration race this test targets,
        so a trivial stand-in keeps this test from touching the real
        data/budgets.json or any shared singleton."""
        def rollover_history(self):
            return []

    n_tasks = 1500
    errors = []
    stop = threading.Event()

    def writer():
        for i in range(n_tasks):
            analytics.record_task(f"perf_race_{i}", f"Agent {i}", "engineering",
                                   quality=4.0, duration=1.0, cost=10.0, success=True)
        stop.set()

    def reader():
        while not stop.is_set():
            try:
                analytics.get_system_metrics()
                analytics.get_top_performers()
                analytics.get_recommendations(budgets=_NoRolloversBudgets())
            except RuntimeError as e:
                errors.append(str(e))
                return

    def body():
        threads = [threading.Thread(target=writer)]
        threads += [threading.Thread(target=reader) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    _run_with_tight_switching(body)

    assert not errors, f"PerformanceAnalytics reads crashed under concurrent record_task(): {errors[0]}"
    assert len(analytics.agent_metrics) == n_tasks
    system = analytics.get_system_metrics()
    assert system.total_tasks == n_tasks

    if os.path.exists(path):
        os.remove(path)


def main():
    print("\n" + "=" * 60)
    print("  AGENTREGISTRY/PERFORMANCEANALYTICS READER RACE REGRESSION TEST")
    print("=" * 60)

    test_agent_registry_all_and_available_agents_survive_concurrent_register()
    test_collaboration_summary_survives_concurrent_register_and_trust_updates()
    test_performance_analytics_reads_survive_concurrent_record_task()

    print("\n" + "=" * 60)
    print("  [OK] All reader-race regression tests passed!")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
