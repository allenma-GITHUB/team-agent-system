#!/usr/bin/env python3
"""
Checkpoints 117-119 closed this exact disclosure gap for
`get_department_capacity()` (tools.py) and `list_tasks()` (both the
agent-facing tool and main_v2.py's CLI `list --status`): a typo'd or
hallucinated filter value comes back with the identical empty/zero shape
as a real value that simply has nothing to show right now, with no
signal that anything was mistyped at all.

The same gap existed, unfixed, at two more CLI call sites:
`budget_history(department)` and `budget_expenses(department)` in
main_v2.py, both filtering `BudgetManager.rollover_history()`/
`recent_expenses()` by plain string equality against `department` with
no validation against the real department names.

Confirmed live before touching anything, via main_v2.main() run against
a crafted sys.argv inside an isolated temp directory with no rollovers
or expenses recorded for any department:

    budget history engineering     -> "No budget rollovers recorded yet for 'engineering'."  (real, genuinely empty)
    budget history Engineering     -> "No budget rollovers recorded yet for 'Engineering'."   (typo - capital E)
    budget history marketing_ops   -> "No budget rollovers recorded yet for 'marketing_ops'." (hallucinated department)

All three printed byte-for-byte the same line modulo the department name
itself - identical to `budget expenses` with the same three inputs.

Fix: both functions now check `department not in
DepartmentManager.get_departments()` (the same canonical list
`list_departments` already exposes) and print a
"Note: '<department>' is not a recognized department name - expected
one of ..." line before the result whenever the requested department
isn't a real one. A recognized department - including one that simply
has zero rollovers/expenses right now - prints nothing extra, same as
before this fix.

Scoped to the CLI only: there is no agent-facing tool wrapping
rollover_history()/recent_expenses() (tools.py has no such tool), and the
web dashboard's /api/budget-rollovers and /api/budget-expenses routes
return bare JSON arrays with no field to carry a note on an empty list -
changing that response shape is a separate increment, left for a session
of its own (see DAILY_PROGRESS.md).
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import contextlib
import io
import shutil
import tempfile
from datetime import datetime, timedelta

import main_v2
from budgets import budget_manager
from departments import DepartmentManager

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # tests/ -> repo root

REAL_DEPARTMENTS = DepartmentManager.get_departments()


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


class IsolatedCwd:
    def __enter__(self):
        self._original_cwd = os.getcwd()
        self._tmpdir = tempfile.mkdtemp()
        shutil.copy(os.path.join(REPO_ROOT, "config.json"), self._tmpdir)
        os.chdir(self._tmpdir)
        return self._tmpdir

    def __exit__(self, *exc):
        os.chdir(self._original_cwd)
        shutil.rmtree(self._tmpdir, ignore_errors=True)


def _run_cli(argv):
    old_argv = sys.argv
    buf = io.StringIO()
    try:
        sys.argv = ["main_v2.py"] + argv
        with contextlib.redirect_stdout(buf):
            main_v2.main()
        return buf.getvalue(), None
    except Exception as e:  # noqa: BLE001 - deliberately catching everything
        return buf.getvalue(), e
    finally:
        sys.argv = old_argv


def test_typo_and_hallucinated_department_get_the_honest_note():
    print_section("1. A Typo'd Or Hallucinated Department Gets A Disclosure Note")
    with IsolatedCwd():
        for bad in ("Engineering", "enginering", "marketing_ops", "Sales"):
            for args in (["budget", "history", bad], ["budget", "expenses", bad]):
                out, exc = _run_cli(args)
                print(f"  {args!r}: {out!r}")
                assert exc is None, f"crashed: {exc!r}"
                assert "Note:" in out, f"no disclosure for unrecognized department {bad!r}"
                assert bad in out
                for known in REAL_DEPARTMENTS:
                    assert known in out


def test_a_real_department_with_genuinely_zero_matches_gets_no_spurious_note():
    """Regression guard: a real department must never be contaminated
    with a note implying its name was mistyped, whether or not it
    happens to have recorded rollovers/expenses.

    Doesn't assert the result is literally empty: `budget_manager` is
    the real main_v2.py/budgets.py module-level singleton, constructed
    once per test *process* (not per IsolatedCwd()) from whatever
    `data/budgets.json` already sits at the repo root at that moment -
    the same file CLAUDE.md documents the full suite run as dirtying.
    Confirmed live: running this file alone, 'design' is genuinely empty;
    running it as part of the full suite, an earlier test file's own
    fixture had already legitimately spent against 'design' before this
    one's `budget_manager` singleton ever loaded. Either way is a
    correctly-recognized department, so either way 'Note:' must be
    absent - that's the one thing this test actually needs to hold."""
    print_section("2. A Real Department Reads Clean - No Note Either Way")
    with IsolatedCwd():
        out, exc = _run_cli(["budget", "history", "design"])
        print(f"  budget history design: {out!r}")
        assert exc is None, f"crashed: {exc!r}"
        assert "Note:" not in out
        assert "No budget rollovers recorded yet for 'design'.\n" in out or "Budget Rollover History for 'design'\n" in out

        out, exc = _run_cli(["budget", "expenses", "design"])
        print(f"  budget expenses design: {out!r}")
        assert exc is None, f"crashed: {exc!r}"
        assert "Note:" not in out
        assert "No expenses recorded yet for 'design'.\n" in out or "Expense Ledger for 'design'\n" in out


def test_a_real_department_with_real_recorded_data_gets_no_note():
    """Pins that a genuine department with real rollovers/expenses on
    file - not just an empty filter - still prints cleanly with no false
    disclosure."""
    print_section("3. A Real Department With Real Data Reads Clean - No Note")
    with IsolatedCwd():
        out, exc = _run_cli(["submit", "Fix a login bug", "--dept", "engineering", "--hours", "3"])
        assert exc is None, f"crashed: {exc!r}"
        out, exc = _run_cli(["process"])
        assert exc is None, f"crashed: {exc!r}"

        out, exc = _run_cli(["budget", "expenses", "engineering"])
        print(f"  budget expenses engineering (real charges): {out!r}")
        assert exc is None, f"crashed: {exc!r}"
        assert "Expense Ledger" in out
        assert "Note:" not in out

        # Force a real rollover for the same department: backdate
        # period_start well past the monthly period, same technique
        # tests/test_budgets.py uses for test_period_rollover_*.
        budget = budget_manager.get_budget("engineering")
        assert budget is not None, "engineering should already have a budget from the task charge above"
        budget.period_start = (datetime.utcnow() - timedelta(days=40)).isoformat()
        budget_manager.save()

        out, exc = _run_cli(["budget", "history", "engineering"])
        print(f"  budget history engineering (real rollover): {out!r}")
        assert exc is None, f"crashed: {exc!r}"
        assert "Budget Rollover History" in out
        assert "Note:" not in out


def test_unscoped_calls_are_unaffected():
    """No department argument at all must behave exactly as before - this
    fix only ever fires when a department string is actually supplied
    (`if department and department not in ...`), never on the `None` that
    an unscoped call passes. Checked for the invariant itself (no `Note:`
    line, no crash) rather than exact output text, since this runs inside
    the same process as test_a_real_department_with_real_recorded_data_
    gets_no_note() above and - run a second time via the back-to-back
    loop in main() - may see that test's real engineering rollover/expense
    already on the shared BudgetManager singleton by the time it runs."""
    print_section("4. Calling Without A Department Is Unaffected")
    with IsolatedCwd():
        out, exc = _run_cli(["budget", "history"])
        print(f"  budget history (no filter): {out!r}")
        assert exc is None, f"crashed: {exc!r}"
        assert "Note:" not in out
        assert "No budget rollovers recorded yet.\n" in out or "Budget Rollover History\n" in out

        out, exc = _run_cli(["budget", "expenses"])
        print(f"  budget expenses (no filter): {out!r}")
        assert exc is None, f"crashed: {exc!r}"
        assert "Note:" not in out
        assert "No expenses recorded yet.\n" in out or "Expense Ledger\n" in out


def main():
    print("\n" + "=" * 60)
    print("  CLI `budget history`/`budget expenses` UNKNOWN-DEPARTMENT NOTE REGRESSION TEST")
    print("=" * 60)

    for _ in range(2):  # run twice back-to-back: no hidden cross-run state
        test_typo_and_hallucinated_department_get_the_honest_note()
        test_a_real_department_with_genuinely_zero_matches_gets_no_spurious_note()
        test_a_real_department_with_real_recorded_data_gets_no_note()
        test_unscoped_calls_are_unaffected()

    print("\n✅ All CLI budget unknown-department-note tests passed!\n")


if __name__ == "__main__":
    main()
