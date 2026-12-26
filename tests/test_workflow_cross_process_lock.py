#!/usr/bin/env python3
"""
Regression test: WorkflowEngine is safe against two separate OS PROCESSES
writing the same data/workflows.json at once, not just two threads sharing
one in-memory manager instance.

test_workflow_concurrent_save_race.py already proved and fixed the
*threading* version of this race (many threads sharing one WorkflowEngine
instance, guarded by threading.RLock). That lock is a Python-object-level
lock: it does nothing at all across two separate `python3` processes, each
with its own WorkflowEngine and its own in-memory copy of the same
instances, loaded once at construction and never refreshed afterward.
README.md's own `serve` row documents the exact production scenario that
needs this: `web_server.py` is meant to run "reading and writing the exact
same data/*.json" a separately invoked `main_v2.py` CLI command does, each
a distinct process - and workflow reservations/approvals are real money,
the same category checkpoint 137 already closed for budgets.py.

Confirmed live before this fix (see DAILY_PROGRESS.md's checkpoint for
it): two real `python3` subprocesses, each with a fresh WorkflowEngine on
one data file, each registering the "bug_fix" template and calling
create_instance() 40 times with no coordination beyond the (process-local)
threading.RLock that already existed - one process's save() tore the
other's mid-write (`json.decoder.JSONDecodeError: Expecting value`), the
identical shape budgets.py had before checkpoint 137.

Fixed with a cross-process fcntl.flock in workflows.py, taken (and, for
the instance-mutating methods, paired with a fresh reload from disk) by
every WorkflowEngine method that can reach save() - see workflows.py's
_locked() docstring for the read/write split and why read-only methods
deliberately do NOT reload (so a test's own unsaved field poke - this
codebase's standard way to simulate an operator/CLI re-arming an instance,
used throughout tests/test_workflow_*.py - still survives a later read in
the same process, same reasoning as budgets.py's own test).
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from workflows import WorkflowEngine, StepStatus

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

WORKER_SOURCE = """
import sys
sys.path.insert(0, {repo_root!r})
from workflows import WorkflowEngine, create_bug_fix_workflow

engine = WorkflowEngine(data_file={data_file!r})
engine.register_template(create_bug_fix_workflow())
created = 0
for i in range({n}):
    inst = engine.create_instance("bug_fix", {{"bug_id": "{prefix}-" + str(i)}})
    if inst:
        created += 1
print(created)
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


def test_two_processes_hammering_create_instance_lose_nothing():
    """Two real subprocesses, no shared Python object between them at
    all, each creating 40 fresh instances of the same "bug_fix" template
    against one shared data/workflows.json, run both sequentially and
    then concurrently. Every instance either process believes it created
    must still be on disk afterward - neither a torn file nor a quietly
    lower on-disk count."""
    print_section("1. Two Real Subprocesses Hammering create_instance() On The Same File")

    data_file = "data/test_xproc_workflows.json"
    _cleanup(data_file)

    seq_a = subprocess.run(
        [sys.executable, "-c", WORKER_SOURCE.format(repo_root=REPO_ROOT, data_file=data_file, n=40, prefix="seqA")],
        capture_output=True, text=True, timeout=60,
    )
    assert seq_a.returncode == 0, f"process A crashed:\n{seq_a.stderr}"
    seq_b = subprocess.run(
        [sys.executable, "-c", WORKER_SOURCE.format(repo_root=REPO_ROOT, data_file=data_file, n=40, prefix="seqB")],
        capture_output=True, text=True, timeout=60,
    )
    assert seq_b.returncode == 0, f"process B crashed:\n{seq_b.stderr}"
    print(f"  Sequential: A created {seq_a.stdout.strip()}, B created {seq_b.stdout.strip()}")

    # Run them concurrently this time, not back-to-back, to actually
    # exercise the lock under real contention rather than just prove the
    # happy-path math.
    _cleanup(data_file)

    proc_a = subprocess.Popen(
        [sys.executable, "-c", WORKER_SOURCE.format(repo_root=REPO_ROOT, data_file=data_file, n=40, prefix="A")],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    proc_b = subprocess.Popen(
        [sys.executable, "-c", WORKER_SOURCE.format(repo_root=REPO_ROOT, data_file=data_file, n=40, prefix="B")],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    out_a, err_a = proc_a.communicate(timeout=60)
    out_b, err_b = proc_b.communicate(timeout=60)
    assert proc_a.returncode == 0, f"process A crashed:\n{err_a}"
    assert proc_b.returncode == 0, f"process B crashed:\n{err_b}"
    created_a = int(out_a.strip())
    created_b = int(out_b.strip())
    print(f"  Concurrent run: A created {created_a}, B created {created_b}")

    with open(data_file) as f:
        on_disk = json.load(f)  # must parse at all - the pre-fix torn-write failure

    print(f"  on_disk_instances={len(on_disk)} (expected {created_a + created_b})")

    assert created_a == 40 and created_b == 40, "both processes should see every create_instance() succeed"
    assert len(on_disk) == 80, "an instance created by one process was silently lost to the other's save()"

    _cleanup(data_file)


def test_read_only_methods_still_see_this_process_own_unsaved_pokes():
    """The other half of the invariant this fix has to preserve:
    get_instance()/list_instances()/get_status() deliberately do NOT
    reload on every call (unlike the instance-mutating methods),
    specifically so this codebase's established "poke a field directly to
    simulate an operator/CLI re-arming an instance, there is no other way
    to drive it" test idiom (used across test_workflow_execution_escalation.py
    and others) keeps working. Confirms a direct, unsaved field edit is
    still visible through a later get_instance() call in the same process -
    if this regresses, those tests break the same way an earlier,
    overly-aggressive draft of budgets.py's own fix did at checkpoint 137."""
    print_section("2. get_instance() Still Sees An Unsaved In-Process Edit")

    data_file = "data/test_xproc_readonly_workflows.json"
    _cleanup(data_file)

    engine = WorkflowEngine(data_file=data_file)
    from workflows import create_bug_fix_workflow
    engine.register_template(create_bug_fix_workflow())
    instance = engine.create_instance("bug_fix", {"bug_id": "readonly-poke"})
    instance.step_status["triage"] = StepStatus.COMPLETED  # never saved on purpose

    reread = engine.get_instance(instance.instance_id)
    print(f"  step_status['triage'] after a direct, unsaved poke + get_instance(): {reread.step_status['triage']}")
    assert reread.step_status["triage"] == StepStatus.COMPLETED
    assert reread is instance  # same object identity, not a reload-replaced copy

    _cleanup(data_file)


def main():
    print("\n" + "=" * 60)
    print("  WORKFLOW ENGINE CROSS-PROCESS LOCK REGRESSION TEST")
    print("=" * 60)

    test_two_processes_hammering_create_instance_lose_nothing()
    test_read_only_methods_still_see_this_process_own_unsaved_pokes()

    print("\n" + "=" * 60)
    print("  [OK] All cross-process workflow lock tests passed!")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
