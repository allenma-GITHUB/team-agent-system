#!/usr/bin/env python3
"""
Regression test: BudgetManager is safe against two separate OS PROCESSES
writing the same data/budgets.json at once, not just two threads sharing
one in-memory manager instance.

Checkpoints 100-113/128 already proved and fixed the *threading* version
of this race (many threads sharing one BudgetManager instance, guarded by
threading.RLock - see test_concurrent_save_file_race.py). That lock is a
Python-object-level lock: it does nothing at all across two separate
`python3` processes, each with its own BudgetManager and its own
in-memory copy of the same departments, loaded once at construction and
never refreshed afterward. README.md's own `serve` row documents the
exact production scenario that needs this: `web_server.py` is meant to
run "reading and writing the exact same data/*.json" a separately
invoked `main_v2.py` CLI command does, each a distinct process.

Confirmed live before this fix (see DAILY_PROGRESS.md's checkpoint for
it): two real `python3` subprocesses, each with a fresh BudgetManager on
one $10,000 allocation, each calling request_expense() 50 times with no
coordination beyond the (process-local) threading.RLock that already
existed - one process's save() tore the other's mid-write
(`json.decoder.JSONDecodeError: Expecting value`), and the two
processes' independently-stale `can_afford()` checks together accepted
$10,000 total spend but the file that survived on disk landed at $5,000
spent / 50 expense records: each process's save() unconditionally
overwrote the whole file with its own stale snapshot, silently discarding
the sibling's committed half outright.

Fixed with a cross-process fcntl.flock in budgets.py, taken (and, for the
six money-mutating methods, paired with a fresh reload from disk) by
every BudgetManager method that can reach save() - see budgets.py's
_locked() docstring for the read/write split and why read-only methods
deliberately do NOT reload (so a test's own unsaved field poke, the
standard way this codebase simulates elapsed time, still survives a
later read in the same process).
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from budgets import BudgetManager

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

WORKER_SOURCE = """
import sys
sys.path.insert(0, {repo_root!r})
from budgets import BudgetManager

bm = BudgetManager(data_file={data_file!r})
ok = 0
for i in range({n}):
    approved, _ = bm.request_expense("engineering", 100.0, "labor",
                                      description=f"worker {{i}}")
    if approved:
        ok += 1
print(ok)
"""


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def _run_worker(data_file: str, n: int) -> int:
    """Spawns one real, separate python3 process - not a thread - that
    constructs its own BudgetManager on data_file and commits n expenses.
    Returns how many it saw accepted. Raises if the subprocess crashed
    (e.g. a torn-file JSONDecodeError, the pre-fix failure mode)."""
    proc = subprocess.run(
        [sys.executable, "-c", WORKER_SOURCE.format(repo_root=REPO_ROOT, data_file=data_file, n=n)],
        capture_output=True, text=True, timeout=60,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"worker subprocess crashed (returncode={proc.returncode}):\n{proc.stderr}"
        )
    return int(proc.stdout.strip())


def test_two_processes_hammering_one_department_lose_nothing():
    """Two real subprocesses, no shared Python object between them at
    all, each committing 50 x $100 expenses against a single $10,000
    'engineering' allocation (exactly enough for all 100 to be genuinely
    affordable). Every accepted expense must still be on disk afterward -
    neither a torn file nor a quietly-clobbered lower total."""
    print_section("1. Two Real Subprocesses Hammering request_expense() On The Same File")

    data_file = "data/test_xproc_budgets.json"
    for suffix in ("", ".lock"):
        try:
            os.remove(data_file + suffix)
        except FileNotFoundError:
            pass

    seed = BudgetManager(data_file=data_file)
    seed.allocate("engineering", 10_000.0)

    accepted_a = _run_worker(data_file, 50)
    accepted_b = _run_worker(data_file, 50)
    print(f"  Process A accepted: {accepted_a}/50, Process B accepted: {accepted_b}/50")

    # Run them concurrently this time, not back-to-back, to actually
    # exercise the lock under real contention rather than just prove the
    # happy-path math.
    for suffix in ("", ".lock"):
        try:
            os.remove(data_file + suffix)
        except FileNotFoundError:
            pass
    seed = BudgetManager(data_file=data_file)
    seed.allocate("engineering", 10_000.0)

    proc_a = subprocess.Popen(
        [sys.executable, "-c", WORKER_SOURCE.format(repo_root=REPO_ROOT, data_file=data_file, n=50)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    proc_b = subprocess.Popen(
        [sys.executable, "-c", WORKER_SOURCE.format(repo_root=REPO_ROOT, data_file=data_file, n=50)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    out_a, err_a = proc_a.communicate(timeout=60)
    out_b, err_b = proc_b.communicate(timeout=60)
    assert proc_a.returncode == 0, f"process A crashed:\n{err_a}"
    assert proc_b.returncode == 0, f"process B crashed:\n{err_b}"
    concurrent_accepted = int(out_a.strip()) + int(out_b.strip())
    print(f"  Concurrent run: {concurrent_accepted}/100 accepted across both processes")

    with open(data_file) as f:
        on_disk = json.load(f)  # must parse at all - the pre-fix torn-write failure

    final = BudgetManager(data_file=data_file)
    budget = final.get_budget("engineering")
    print(f"  On disk: spent=${budget.spent:,.2f}, expense_log entries={len(final.expense_log)}")

    assert concurrent_accepted == 100, "both processes together should find the full $10,000 affordable"
    assert budget.spent == 10_000.0, "a concurrent process's committed spend was silently lost"
    assert len(final.expense_log) == 100, "an expense record was dropped by an overwriting save()"
    assert len(on_disk["expenses"]) == 100

    for suffix in ("", ".lock"):
        try:
            os.remove(data_file + suffix)
        except FileNotFoundError:
            pass


def test_read_only_methods_still_see_this_process_own_unsaved_pokes():
    """The other half of the invariant this fix has to preserve: get_budget()
    and friends deliberately do NOT reload on every call (unlike the six
    money-mutating methods), specifically so this codebase's established
    "there is no clock to fast-forward, so poke period_start directly"
    test idiom (used across test_budgets.py, test_rollover_recommendation.py,
    and others) keeps working. Confirms a direct, unsaved field edit is
    still visible through a later get_budget() call in the same process -
    if this regresses, every one of those tests breaks the same way a
    first, overly-aggressive version of this fix did."""
    print_section("2. get_budget() Still Sees An Unsaved In-Process Edit")

    data_file = "data/test_xproc_readonly_budgets.json"
    for suffix in ("", ".lock"):
        try:
            os.remove(data_file + suffix)
        except FileNotFoundError:
            pass

    bm = BudgetManager(data_file=data_file)
    budget = bm.allocate("qa_xproc_readonly", 5000)
    budget.spent = 1234.0  # never saved on purpose

    reread = bm.get_budget("qa_xproc_readonly")
    print(f"  spent after a direct, unsaved poke + get_budget(): ${reread.spent:,.2f}")
    assert reread.spent == 1234.0
    assert reread is budget  # same object identity, not a reload-replaced copy

    for suffix in ("", ".lock"):
        try:
            os.remove(data_file + suffix)
        except FileNotFoundError:
            pass


def main():
    print("\n" + "=" * 60)
    print("  BUDGET MANAGER CROSS-PROCESS LOCK REGRESSION TEST")
    print("=" * 60)

    test_two_processes_hammering_one_department_lose_nothing()
    test_read_only_methods_still_see_this_process_own_unsaved_pokes()

    print("\n" + "=" * 60)
    print("  [OK] All cross-process budget lock tests passed!")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
