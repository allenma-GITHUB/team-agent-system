#!/usr/bin/env python3
"""
Regression test: StrategicPlanner.apply_reallocations() is safe against a
second, separate OS PROCESS committing real expenses to the same
data/budgets.json while this method runs - not just safe against a second
thread sharing this process's BudgetManager.

Checkpoints 137-140 added a cross-process fcntl lock
(BudgetManager/WorkflowEngine/AgentRegistry/PerformanceAnalytics `_locked()`)
so no two processes' save() calls can tear or overwrite each other -
test_budget_cross_process_lock.py proves it for request_expense() vs.
request_expense(). apply_reallocations() reaches into that same
BudgetManager (mutates DepartmentBudget.allocated, calls self.budgets.save()
directly) but never went through that lock itself.

Checkpoints 135-142 repeatedly flagged this exact gap and deferred it as
"not independently demonstrable", reasoning that apply_reallocations()'s
only production caller is a single-threaded CLI command with no concurrent
caller in the SAME process. That reasoning answers the wrong question: the
gap checkpoints 137-140 fixed is cross-PROCESS, not cross-thread, and
reaching it needs no concurrent caller in the same process at all - only a
second, independent process, exactly like README.md's own documented
`serve` (web_server.py, one long-lived process) running alongside a
separate `main_v2.py` CLI invocation.

Confirmed live before this fix (see DAILY_PROGRESS.md's checkpoint for it):
one process held a `DepartmentBudget` it had cached via an earlier
get_budget() call while a second, independent process committed 20 real
$10 expenses ($200 total) to the same department through request_expense()
(itself correctly `_locked()`) and exited cleanly. The first process's own
apply_reallocations() then ran its unguarded save() last and silently
discarded all 20 of the second process's committed expenses - no crash, no
error, the exact "clean run, quietly wrong total on disk" shape checkpoint
137 first proved for request_expense() vs. request_expense().

Fixed by wrapping apply_reallocations()'s whole read-modify-write in
self.budgets._locked() (reload=True) - see strategy.py's docstring there
for the full writeup.
"""
import os
import sys
import time
import subprocess

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from budgets import BudgetManager

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

REALLOC_SOURCE = """
import sys, time
sys.path.insert(0, {repo_root!r})
from budgets import BudgetManager
from strategy import StrategicPlanner, ReallocationProposal

bm = BudgetManager(data_file={data_file!r})
planner = StrategicPlanner(budgets=bm)
# Cache both DepartmentBudget references well before applying - the same
# gap in time a human reviewing propose_reallocations()'s output before
# approving it, or a periodic rebalance() job, would have in production.
planner.budgets.get_budget({donor!r})
planner.budgets.get_budget({recipient!r})
time.sleep({sleep})
planner.apply_reallocations([
    ReallocationProposal(from_department={donor!r}, to_department={recipient!r},
                          amount={amount}, reason="test")
])
print("applied")
"""

EXPENSE_SOURCE = """
import sys
sys.path.insert(0, {repo_root!r})
from budgets import BudgetManager

bm = BudgetManager(data_file={data_file!r})
ok = 0
for i in range({n}):
    approved, _ = bm.request_expense({department!r}, {per_expense}, "labor",
                                      description=f"concurrent expense {{i}}")
    if approved:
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
            os.remove(os.path.join(REPO_ROOT, data_file + suffix))
        except FileNotFoundError:
            pass


def test_concurrent_expense_process_survives_apply_reallocations():
    """The exact live repro above, as an assertion: a concurrent process's
    20 x $10 expenses must all still be on disk after apply_reallocations()
    runs in a separate process against a stale in-memory snapshot."""
    print_section("1. apply_reallocations() vs. a Concurrent request_expense() Process")

    data_file = "data/test_xproc_strategy_budgets.json"
    _cleanup(data_file)

    seed = BudgetManager(data_file=data_file)
    seed.allocate("qa_xproc_donor", 10_000.0)
    seed.allocate("qa_xproc_recipient", 1_000.0)

    proc_realloc = subprocess.Popen(
        [sys.executable, "-c", REALLOC_SOURCE.format(
            repo_root=REPO_ROOT, data_file=data_file,
            donor="qa_xproc_donor", recipient="qa_xproc_recipient",
            sleep=1.5, amount=500.0,
        )],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    # Let the reallocator warm its cache before the expense process starts
    # committing, so its save() lands last - the ordering that actually
    # loses data.
    time.sleep(0.3)
    proc_expense = subprocess.Popen(
        [sys.executable, "-c", EXPENSE_SOURCE.format(
            repo_root=REPO_ROOT, data_file=data_file,
            department="qa_xproc_recipient", n=20, per_expense=10.0,
        )],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )

    out_realloc, err_realloc = proc_realloc.communicate(timeout=30)
    out_expense, err_expense = proc_expense.communicate(timeout=30)

    assert proc_realloc.returncode == 0, f"reallocator subprocess crashed:\n{err_realloc}"
    assert proc_expense.returncode == 0, f"expense subprocess crashed:\n{err_expense}"
    accepted = int(out_expense.strip())
    print(f"  Reallocator: {out_realloc.strip()!r}, expense process accepted {accepted}/20")

    final = BudgetManager(data_file=data_file)
    recipient = final.get_budget("qa_xproc_recipient")
    print(f"  On disk: recipient.allocated=${recipient.allocated:,.2f} "
          f"recipient.spent=${recipient.spent:,.2f} expense_log={len(final.expense_log)}")

    assert accepted == 20, "all 20 expenses should have been affordable"
    assert recipient.allocated == 1_500.0, "the reallocation itself must still land (+$500)"
    assert recipient.spent == 200.0, \
        "a concurrent process's committed spend was silently discarded by apply_reallocations()'s save()"
    assert len(final.expense_log) == 20, \
        "a concurrent process's expense records were dropped by an overwriting save()"

    _cleanup(data_file)


def test_apply_reallocations_still_works_with_no_concurrent_writer():
    """Regression guard: the lock must not change apply_reallocations()'s
    ordinary, uncontended behavior - the transfer still lands exactly as
    before this fix."""
    print_section("2. apply_reallocations() Still Works With No Concurrent Writer")

    data_file = "data/test_xproc_strategy_solo.json"
    _cleanup(data_file)

    from strategy import StrategicPlanner, ReallocationProposal

    bm = BudgetManager(data_file=data_file)
    bm.allocate("qa_solo_donor", 10_000.0)
    bm.allocate("qa_solo_recipient", 1_000.0)

    planner = StrategicPlanner(budgets=bm)
    planner.apply_reallocations([
        ReallocationProposal(from_department="qa_solo_donor", to_department="qa_solo_recipient",
                              amount=250.0, reason="test"),
    ])

    assert bm.get_budget("qa_solo_donor").allocated == 9_750.0
    assert bm.get_budget("qa_solo_recipient").allocated == 1_250.0

    reloaded = BudgetManager(data_file=data_file)
    assert reloaded.get_budget("qa_solo_donor").allocated == 9_750.0
    assert reloaded.get_budget("qa_solo_recipient").allocated == 1_250.0

    _cleanup(data_file)


def main():
    print("\n" + "=" * 60)
    print("  STRATEGY (apply_reallocations) CROSS-PROCESS LOCK REGRESSION TEST")
    print("=" * 60)

    test_concurrent_expense_process_survives_apply_reallocations()
    print("[OK] concurrent expense process survives apply_reallocations()")
    test_apply_reallocations_still_works_with_no_concurrent_writer()
    print("[OK] apply_reallocations() still works with no concurrent writer")

    print("\n" + "=" * 60)
    print("  [OK] All strategy cross-process lock tests passed!")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
