#!/usr/bin/env python3
"""
Checkpoint 120 closed the `budget_history()`/`budget_expenses()`
disclosure gap for the CLI, and its own Next Steps named the one call
site deliberately left open: `web_server.py`'s `/api/budget-rollovers`
and `/api/budget-expenses` routes had the identical gap one layer
further out - `build_budget_rollovers_payload()`/
`build_budget_expenses_payload()` call straight into the same
`rollover_history()`/`recent_expenses()` methods, which filter
`department` by plain string equality with no validation against the
real department names.

Confirmed live before touching anything, via the real
`DashboardRequestHandler` running on an ephemeral port inside an
isolated temp directory, with nothing recorded for any department:

    GET /api/budget-rollovers?department=engineering    -> {"rollovers": []}
    GET /api/budget-rollovers?department=Engineering     -> {"rollovers": []}  (typo)
    GET /api/budget-rollovers?department=marketing_ops   -> {"rollovers": []}  (hallucinated)

All three came back byte-for-byte the same shape, with no field at all
to say whether the empty list meant "real department, nothing spent
yet" or "this department name doesn't exist" - identical to
`/api/budget-expenses` with the same three inputs. Unlike every prior
fix in this family, the response used to be a bare JSON array, which
has nowhere to carry a note at all, so this closes the gap by changing
the shape to an object (`{"rollovers": [...], "note": ...}` /
`{"expenses": [...], "note": ...}`) - the one-line addition the CLI fix
used would not have fit.

Fix: both payload builders now check `department not in
DepartmentManager.get_departments()` and add a `"note"` key (same
message text the CLI prints, minus the leading "Note: " - the CLI's
version is formatted for a terminal, this one for a JSON consumer)
whenever a department was supplied and isn't real. The list itself is
unaffected either way - still filters to zero matches, never falls back
to showing everything. `static/dashboard.html`'s `loadBudgetRollovers()`/
`loadBudgetExpenses()` were updated to unwrap the new shape and surface
the note; those assertions live in `test_web_server.py` (tests 19/20
and 35/36), which this file doesn't duplicate.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import shutil
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import web_server
from budgets import budget_manager
from departments import DepartmentManager

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # tests/ -> repo root

REAL_DEPARTMENTS = DepartmentManager.get_departments()


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


class RunningServer:
    """Same isolation pattern as test_web_server.py's own RunningServer -
    a real HTTP server on an ephemeral port, inside a fresh temp cwd, so
    this never touches the repo's data/ files."""

    def __enter__(self):
        self._original_cwd = os.getcwd()
        self._tmpdir = tempfile.mkdtemp()
        shutil.copy(os.path.join(REPO_ROOT, "config.json"), self._tmpdir)
        os.chdir(self._tmpdir)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web_server.DashboardRequestHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=10)
        os.chdir(self._original_cwd)
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def get(self, path: str):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())


def test_typo_and_hallucinated_department_get_the_honest_note():
    print_section("1. A Typo'd Or Hallucinated Department Gets A Disclosure Note")
    with RunningServer() as server:
        for bad in ("Engineering", "enginering", "marketing_ops", "Sales"):
            for path in (f"/api/budget-rollovers?department={bad}",
                         f"/api/budget-expenses?department={bad}"):
                status, body = server.get(path)
                print(f"  {path}: {body}")
                assert status == 200
                assert "note" in body, f"no disclosure for unrecognized department {bad!r}"
                assert bad in body["note"]
                for known in REAL_DEPARTMENTS:
                    assert known in body["note"]
                key = "rollovers" if "rollovers" in path else "expenses"
                assert body[key] == []  # filter behavior itself is unchanged


def test_a_real_department_with_genuinely_zero_matches_gets_no_spurious_note():
    """Regression guard: a real department must never be contaminated with
    a note implying its name was mistyped, whether or not it happens to
    have recorded rollovers/expenses. Uses a fresh server/process per
    RunningServer, so `department_manager`'s budget_manager singleton
    (constructed once per test *process*, not per RunningServer - same
    caveat test_cli_budget_unknown_department_note.py documents for the
    CLI) may or may not already carry data for "design" depending on
    what else in the shared double-run loop below has touched it by
    this point. Either way is a correctly-recognized department, so
    either way 'note' must be absent - that's the one thing this test
    actually needs."""
    print_section("2. A Real Department Reads Clean - No Note Either Way")
    with RunningServer() as server:
        for path in ("/api/budget-rollovers?department=design",
                     "/api/budget-expenses?department=design"):
            status, body = server.get(path)
            print(f"  {path}: {body}")
            assert status == 200
            assert "note" not in body


def test_a_real_department_with_real_recorded_data_gets_no_note():
    """Pins that a genuine department with real rollovers/expenses on
    file - not just an empty filter - still reads cleanly with no false
    disclosure. Uses "engineering", a real DepartmentManager department
    (unlike test_web_server.py's own budget endpoint tests, which
    deliberately use made-up names like "legal"/"legal_ledger" to isolate
    their fixtures - and therefore, since checkpoint 121, also get a
    note; see the updates to tests 19/35 there). A real department name
    is required here specifically to prove the *absence* of a note, so
    engineering's budget_manager state may already carry whatever this
    file's own double-run loop below has put on it by the second pass -
    additive allocate()/request_expense() calls tolerate that fine."""
    print_section("3. A Real Department With Real Data Reads Clean - No Note")
    with RunningServer() as server:
        from datetime import datetime, timedelta

        budget_manager.allocate("engineering", 4000, period="daily")
        budget_manager.request_expense("engineering", 1000, "labor")

        status, body = server.get("/api/budget-expenses?department=engineering")
        print(f"  /api/budget-expenses?department=engineering: {body}")
        assert status == 200
        assert "note" not in body
        assert len(body["expenses"]) >= 1

        budget = budget_manager.get_budget("engineering")
        budget.period_start = (datetime.utcnow() - timedelta(days=2)).isoformat()
        budget_manager.get_budget("engineering")  # drives the overdue rollover

        status, body = server.get("/api/budget-rollovers?department=engineering")
        print(f"  /api/budget-rollovers?department=engineering: {body}")
        assert status == 200
        assert "note" not in body
        assert len(body["rollovers"]) >= 1


def test_unscoped_calls_are_unaffected():
    """No `?department=` query param at all must behave exactly as
    before this fix - it only ever fires when a department string was
    actually supplied, never on the `None` an unscoped call passes."""
    print_section("4. Calling Without A Department Is Unaffected")
    with RunningServer() as server:
        status, body = server.get("/api/budget-rollovers")
        print(f"  /api/budget-rollovers (no filter): {body}")
        assert status == 200
        assert "note" not in body
        assert isinstance(body["rollovers"], list)

        status, body = server.get("/api/budget-expenses")
        print(f"  /api/budget-expenses (no filter): {body}")
        assert status == 200
        assert "note" not in body
        assert isinstance(body["expenses"], list)


def main():
    print("\n" + "=" * 60)
    print("  WEB API `/api/budget-rollovers`/`/api/budget-expenses` UNKNOWN-DEPARTMENT NOTE REGRESSION TEST")
    print("=" * 60)

    for _ in range(2):  # run twice back-to-back: no hidden cross-run state
        test_typo_and_hallucinated_department_get_the_honest_note()
        test_a_real_department_with_genuinely_zero_matches_gets_no_spurious_note()
        test_a_real_department_with_real_recorded_data_gets_no_note()
        test_unscoped_calls_are_unaffected()

    print("\n✅ All web API budget unknown-department-note tests passed!\n")


if __name__ == "__main__":
    main()
