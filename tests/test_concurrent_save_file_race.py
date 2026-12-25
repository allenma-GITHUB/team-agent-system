#!/usr/bin/env python3
"""
Regression test: BudgetManager.save()/AgentRegistry.save()/
PerformanceAnalytics.save() no longer race when called concurrently by
many department-head threads sharing one manager instance.

Named in this project's backlog as "the cross-department file-write race"
for over a dozen checkpoints (100-112), every time marked "never proven
live" and left open. Proven live this session: each of these three
classes does a plain "read shared in-memory state -> open(path, 'w') ->
json.dump()" with no synchronization at all. `open(path, 'w')` truncates
on open and each concurrent call gets its own file descriptor with its
own independent write offset into the same inode - two threads' save()
calls genuinely interleaving their write() syscalls (which Python's GIL
does release around, during the real blocking I/O) produces a file that
mixes bytes from two different JSON documents.

Concrete repro (budgets.py, pre-fix): 200 brand-new departments each
pre-loaded with 20,000 padding ExpenseRecords (to make each save()'s
json.dump() slow enough to widen the interleaving window), then 400
threads each committing one real $1.00 expense via request_expense() to
a department chosen round-robin. Reliably produced one of two failures
across a handful of runs:
  - `json.decoder.JSONDecodeError: Extra data` - the file literally
    fails to parse; two full writes landed back-to-back in one file.
  - Parses fine, but the on-disk total `spent` across departments is
    LOWER than the real in-memory total (e.g. 395.0 vs. the true 400.0)
    with the expense_log length matching the in-memory length exactly -
    an earlier, less-complete save() snapshot's write finished landing
    on disk strictly after a later, more-complete one, clobbering it.
    Never a corrupted parse, but a real, silent loss of persisted spend
    data: a restart would reload a budget that is spent less than it
    really was.

Fixed by giving each of the three classes an RLock that save() (and, in
budgets.py/agent_state.py, every method that mutates state ahead of
calling save()) now holds for its full body - no two save() calls on the
same instance can ever have their writes interleave, and a once-locked
save() always captures the then-current, monotonically-complete state of
the shared in-memory structures (nothing in any of the three ever
removes an already-added entry), so serializing the writes is also
sufficient to guarantee the final on-disk state matches the final
in-memory state, not just a non-corrupt file.

This test keeps the same shape as the real corruption repro above but at
a size that still finishes in a few seconds (smaller padding / thread
count) - the goal is proving the now-locked save() path stays correct
under real concurrent contention, not re-manufacturing the original
multi-minute stress run; that one was done by hand once, interactively,
to produce the evidence quoted in DAILY_PROGRESS.md.
"""

import json
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent_state import AgentProfile, AgentRegistry
from budgets import BudgetManager, ExpenseRecord
from performance import PerformanceAnalytics


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def test_budget_manager_save_does_not_corrupt_under_concurrent_load():
    """Many threads committing real expenses against many departments at
    once, with a padded expense_log to make each save() slow enough to
    exercise real contention on the lock, must leave data/*.json parseable
    and exactly matching the real in-memory totals - not merely "didn't
    crash"."""
    print_section("1. BudgetManager.save() Under Concurrent Load")

    path = "data/test_cbsfr_budgets.json"
    if os.path.exists(path):
        os.remove(path)

    bm = BudgetManager(data_file=path)
    n_depts = 60
    n_threads = 180
    for d in range(n_depts):
        bm.allocate(f"dept_{d}", 10_000_000)

    # Pad the shared expense_log so each save() has real work to do -
    # widens the window a pre-fix save() would have raced in. Persisted
    # with an explicit save(): request_expense() below is a mutator and
    # now reloads fresh from disk before each of its 180 threaded calls
    # (see budgets.py's cross-process-lock fix), so unsaved padding would
    # simply vanish the moment the first worker thread ran.
    for _ in range(4000):
        bm.expense_log.append(ExpenseRecord(department="dept_0", amount=1.0, category="pad", description="x" * 200))
    bm.save()

    def worker(i):
        bm.request_expense(f"dept_{i % n_depts}", 1.0, "test", description="race-test")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    with open(path) as f:
        raw = f.read()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise AssertionError(f"data/*.json was corrupted by concurrent save() calls: {e}")

    mem_total = sum(b.spent for b in bm.budgets.values())
    disk_total = sum(b["spent"] for b in data["budgets"].values())
    print(f"  mem_total={mem_total} disk_total={disk_total} "
          f"mem_log={len(bm.expense_log)} disk_log={len(data['expenses'])}")

    assert mem_total == float(n_threads)
    assert disk_total == mem_total, "on-disk spend lagged real in-memory spend - a save() landed out of order"
    assert len(bm.expense_log) == 4000 + n_threads
    assert len(data["expenses"]) == len(bm.expense_log), "on-disk expense_log lost entries to a save() race"

    os.remove(path)


def test_agent_registry_save_does_not_corrupt_under_concurrent_load():
    """task_executor_v2.py calls agent_state_registry.save() directly
    (not just through register()) on every task's completion path, from
    whichever department-head thread just finished - the same shared
    full-file-rewrite shape as BudgetManager."""
    print_section("2. AgentRegistry.save() Under Concurrent Load")

    path = "data/test_cbsfr_agents.json"
    if os.path.exists(path):
        os.remove(path)

    registry = AgentRegistry(data_file=path)
    n_agents = 40
    for i in range(n_agents):
        registry.register(AgentProfile(
            agent_id=f"agent_{i}", name=f"Agent {i}", agent_type="SpecialistAgent",
            department="eng", expertise_areas=[], skill_level=3,
            capabilities=[], constraints=[],
        ))

    def worker(i):
        state = registry.get(f"agent_{i % n_agents}")
        state.learned_preferences[f"pref_{i}"] = 1.0
        registry.save()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(150)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    with open(path) as f:
        raw = f.read()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise AssertionError(f"data/*.json was corrupted by concurrent save() calls: {e}")

    assert len(data) == n_agents, "on-disk agent registry lost or duplicated an agent record"
    for i in range(n_agents):
        assert f"agent_{i}" in data

    os.remove(path)


def test_performance_analytics_save_does_not_corrupt_under_concurrent_load():
    """record_task() is called once per completed task from whichever
    department-head thread just finished it - same shared-instance,
    unsynchronized save() shape as the other two managers."""
    print_section("3. PerformanceAnalytics.save() Under Concurrent Load")

    path = "data/test_cbsfr_metrics.json"
    if os.path.exists(path):
        os.remove(path)

    analytics = PerformanceAnalytics(data_file=path)
    n_agents = 40
    n_threads = 150

    def worker(i):
        aid = f"agent_{i % n_agents}"
        analytics.record_task(aid, f"Agent {i % n_agents}", "eng", quality=4.0, duration=1.0, cost=10.0)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    with open(path) as f:
        raw = f.read()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise AssertionError(f"data/*.json was corrupted by concurrent save() calls: {e}")

    mem_total = sum(m.tasks_completed for m in analytics.agent_metrics.values())
    disk_total = sum(m["tasks_completed"] for m in data["agents"].values())
    print(f"  mem_total={mem_total} disk_total={disk_total}")
    assert mem_total == n_threads
    assert disk_total == mem_total, "on-disk tasks_completed lagged real in-memory count - a save() landed out of order"

    os.remove(path)


def main():
    print("\n" + "=" * 60)
    print("  CONCURRENT SAVE() FILE-WRITE RACE REGRESSION TEST")
    print("=" * 60)

    test_budget_manager_save_does_not_corrupt_under_concurrent_load()
    test_agent_registry_save_does_not_corrupt_under_concurrent_load()
    test_performance_analytics_save_does_not_corrupt_under_concurrent_load()

    print("\n" + "=" * 60)
    print("  [OK] All concurrent save() race tests passed!")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
