#!/usr/bin/env python3
"""
Regression test: PerformanceAnalytics is safe against two separate OS
PROCESSES writing the same data/performance_metrics.json at once, not just
two threads sharing one in-memory instance.

test_concurrent_save_file_race.py (and checkpoint 113's fix in this module)
already proved and fixed the *threading* version of this race (many threads
sharing one PerformanceAnalytics instance, guarded by threading.RLock). That
lock is a Python-object-level lock: it does nothing at all across two
separate `python3` processes, each with its own PerformanceAnalytics and its
own in-memory copy of the same agent metrics, loaded once at construction
(via the module-level `analytics = PerformanceAnalytics()` singleton) and
never refreshed afterward. README.md's own `serve` row documents the exact
production scenario that needs this: `web_server.py` is meant to run
"reading and writing the exact same data/*.json" a separately invoked
`main_v2.py` CLI command does, each a distinct process - the identical shape
checkpoints 137/138/139 already closed for
budgets.py/workflows.py/agent_state.py.

Confirmed live before this fix (see DAILY_PROGRESS.md's checkpoint for it):
two real `python3` subprocesses, each a fresh PerformanceAnalytics, each
calling record_task() 60 times for distinct new agent_ids against one shared
data file with no coordination beyond the (process-local) threading.RLock
that already existed - one process's save() tore the other's mid-write
(`json.decoder.JSONDecodeError: Expecting value`), and even on runs that
didn't crash, whichever process's save() landed last silently overwrote the
file with only its own 60 agents, dropping the sibling's 60 outright (71 on
disk across three real runs, not the true 120).

Fixed with a cross-process fcntl.flock in performance.py, taken by every
PerformanceAnalytics method that can reach save() (record_task(), save()
itself, the constructor's initial load) via a new `_locked()` context
manager - with an OVERWRITE-on-reload `load()`, same as budgets.py's/
workflows.py's (not agent_state.py's merge-only variant): record_task() is
this class's only mutator of agent_metrics, and it always read-modifies-
writes fully inside the same `_locked()` critical section that reload is
part of, so there is no AgentState-style external direct mutation on an
already-held reference to discard. See performance.py's
`PerformanceAnalytics._locked()`/`load()` docstrings for the full reasoning.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from performance import PerformanceAnalytics

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

WORKER_SOURCE = """
import sys
sys.path.insert(0, {repo_root!r})
from performance import PerformanceAnalytics

pa = PerformanceAnalytics(data_file={data_file!r})
ok = 0
for i in range({n}):
    pa.record_task("{prefix}-" + str(i), "Worker " + str(i), "engineering",
                    quality=4.0, duration=1.0, cost=5.0, success=True)
    ok += 1
print(ok)
"""


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def _cleanup(data_file: str):
    for suffix in ("", ".lock"):
        try:
            os.remove(data_file + suffix)
        except FileNotFoundError:
            pass


def test_two_processes_hammering_record_task_lose_nothing():
    """Two real subprocesses, no shared Python object between them at all,
    each record_task()-ing 60 distinct new agent_ids against one shared
    data/performance_metrics.json, run both sequentially and then
    concurrently. Every agent either process created must still be on disk
    afterward - neither a torn file nor a quietly lower on-disk count."""
    print_section("1. Two Real Subprocesses Hammering record_task() On The Same File")

    data_file = "data/test_xproc_performance_metrics.json"
    _cleanup(data_file)

    seq_a = subprocess.run(
        [sys.executable, "-c", WORKER_SOURCE.format(repo_root=REPO_ROOT, data_file=data_file, n=60, prefix="seqA")],
        capture_output=True, text=True, timeout=60,
    )
    assert seq_a.returncode == 0, f"process A crashed:\n{seq_a.stderr}"
    seq_b = subprocess.run(
        [sys.executable, "-c", WORKER_SOURCE.format(repo_root=REPO_ROOT, data_file=data_file, n=60, prefix="seqB")],
        capture_output=True, text=True, timeout=60,
    )
    assert seq_b.returncode == 0, f"process B crashed:\n{seq_b.stderr}"
    print(f"  Sequential: A recorded {seq_a.stdout.strip()}, B recorded {seq_b.stdout.strip()}")

    # Run them concurrently this time, not back-to-back, to actually
    # exercise the lock under real contention rather than just prove the
    # happy-path math.
    _cleanup(data_file)

    proc_a = subprocess.Popen(
        [sys.executable, "-c", WORKER_SOURCE.format(repo_root=REPO_ROOT, data_file=data_file, n=60, prefix="A")],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    proc_b = subprocess.Popen(
        [sys.executable, "-c", WORKER_SOURCE.format(repo_root=REPO_ROOT, data_file=data_file, n=60, prefix="B")],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    out_a, err_a = proc_a.communicate(timeout=60)
    out_b, err_b = proc_b.communicate(timeout=60)
    assert proc_a.returncode == 0, f"process A crashed:\n{err_a}"
    assert proc_b.returncode == 0, f"process B crashed:\n{err_b}"
    recorded_a = int(out_a.strip())
    recorded_b = int(out_b.strip())
    print(f"  Concurrent run: A recorded {recorded_a}, B recorded {recorded_b}")

    with open(data_file) as f:
        on_disk = json.load(f)  # must parse at all - the pre-fix torn-write failure

    on_disk_agents = on_disk.get("agents", {})
    print(f"  on_disk_agents={len(on_disk_agents)} (expected {recorded_a + recorded_b})")

    assert recorded_a == 60 and recorded_b == 60, "both processes should see every record_task() succeed"
    assert len(on_disk_agents) == 120, "an agent recorded by one process was silently lost to the other's save()"

    _cleanup(data_file)


def test_read_only_reload_false_still_sees_this_process_own_unsaved_entry():
    """Read-only paths (get_system_metrics, get_top_performers,
    get_recommendations, get_department_metrics, generate_report) pass
    reload=False specifically so they never discard data this process holds
    in memory but has not yet (or will never) persist - e.g. a test that
    pokes `analytics.agent_metrics[id] = m` directly without going through
    record_task(), the documented idiom in
    test_training_needed_threshold_disclosure.py. If reload=False ever
    regressed to calling load() unconditionally, this entry would vanish the
    moment any other _locked() call ran."""
    print_section("2. reload=False Read Paths Still See An Unsaved In-Process Entry")

    data_file = "data/test_xproc_readonly_performance_metrics.json"
    _cleanup(data_file)

    pa = PerformanceAnalytics(data_file=data_file)
    pa.record_task("persisted-1", "Persisted One", "engineering",
                    quality=4.0, duration=1.0, cost=5.0, success=True)

    from performance import AgentMetrics
    poked = AgentMetrics(agent_id="unsaved-poke", name="Unsaved Poke", department="engineering")
    poked.success_rate = 0.9
    poked.avg_duration_hours = 1.0
    poked.tasks_completed = 1
    pa.agent_metrics["unsaved-poke"] = poked  # never saved, simulating a direct test poke

    # A read-only call (reload=False) must not discard the unsaved entry.
    top = pa.get_top_performers("quality", limit=10)
    names = {name for name, _ in top}
    print(f"  get_top_performers() names: {names}")
    assert "Unsaved Poke" in names, "reload=False must not drop an unpersisted in-process entry"
    assert "Persisted One" in names

    with open(data_file) as f:
        on_disk = json.load(f)
    assert "unsaved-poke" not in on_disk.get("agents", {}), "this entry was never save()'d - it must not be on disk"

    _cleanup(data_file)


def test_mutator_reload_true_overwrites_already_known_agent_in_place():
    """record_task() (the only mutator) uses reload=True and OVERWRITES an
    already-known agent's AgentMetrics __dict__ from disk in place - unlike
    agent_state.py's merge-only variant, this is safe here because
    record_task() is the sole mutator and always runs fully inside the same
    _locked() critical section its own reload is part of. Pins both halves:
    a sibling process's update to an agent THIS process already knows about
    becomes visible, and the object identity a caller is holding is
    preserved (updated via __dict__.update(), not replaced)."""
    print_section("3. record_task()'s reload=True Overwrites An Already-Known Agent In Place")

    data_file = "data/test_xproc_overwrite_performance_metrics.json"
    _cleanup(data_file)

    pa = PerformanceAnalytics(data_file=data_file)
    pa.record_task("shared-agent", "Shared Agent", "engineering",
                    quality=4.0, duration=1.0, cost=5.0, success=True)
    held_ref = pa.get_agent_metrics("shared-agent")
    assert held_ref.tasks_completed == 1

    # A sibling process records two more tasks for the same agent and saves.
    sibling_src = WORKER_SOURCE_SINGLE_AGENT = """
import sys
sys.path.insert(0, {repo_root!r})
from performance import PerformanceAnalytics

pa = PerformanceAnalytics(data_file={data_file!r})
pa.record_task("shared-agent", "Shared Agent", "engineering",
                quality=5.0, duration=2.0, cost=10.0, success=True)
pa.record_task("shared-agent", "Shared Agent", "engineering",
                quality=5.0, duration=2.0, cost=10.0, success=True)
print("done")
"""
    result = subprocess.run(
        [sys.executable, "-c", sibling_src.format(repo_root=REPO_ROOT, data_file=data_file)],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, f"sibling process crashed:\n{result.stderr}"

    # This process's own next record_task() call (reload=True) must see the
    # sibling's two extra tasks reflected on the SAME held object before
    # adding its own third-from-this-process task on top.
    pa.record_task("shared-agent", "Shared Agent", "engineering",
                    quality=4.0, duration=1.0, cost=5.0, success=True)

    print(f"  held_ref.tasks_completed after sibling's writes + reload: {held_ref.tasks_completed}")
    assert held_ref is pa.get_agent_metrics("shared-agent"), "overwrite-in-place must preserve object identity"
    assert held_ref.tasks_completed == 4, (
        "this process's own 1 + sibling's 2 + this process's own 1 more = 4 - "
        "if this reads 2, reload=True never picked up the sibling's committed writes"
    )

    with open(data_file) as f:
        on_disk = json.load(f)
    assert on_disk["agents"]["shared-agent"]["tasks_completed"] == 4

    _cleanup(data_file)


def main():
    print("\n" + "=" * 60)
    print("  PERFORMANCE ANALYTICS CROSS-PROCESS LOCK REGRESSION TEST")
    print("=" * 60)

    test_two_processes_hammering_record_task_lose_nothing()
    test_read_only_reload_false_still_sees_this_process_own_unsaved_entry()
    test_mutator_reload_true_overwrites_already_known_agent_in_place()

    print("\n" + "=" * 60)
    print("  [OK] All cross-process performance analytics lock tests passed!")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
