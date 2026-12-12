#!/usr/bin/env python3
"""
Checkpoints 117-121 closed this project's "fabricated-confidence"
disclosure gap - a typo'd or hallucinated filter value coming back with
the identical shape as a real value that simply has nothing to show -
for five *read* call sites: `get_department_capacity()` (tools.py),
`list_tasks()` (agent tool + CLI `list --status`, both layers), and
`budget_history()`/`budget_expenses()` (CLI + the web API one layer
further out).

The same gap existed, unfixed, at the one call site that isn't a read at
all: `main_v2.submit_task()`'s `department` parameter (wired to the CLI's
`--dept` flag and the web API's POST /api/submit `department` field)
goes straight into a new task record with no validation against
`DepartmentManager.get_departments()` - unlike the `department=None`
default path, which always routes through `route_task()` and therefore
only ever produces a real name.

Confirmed live before touching anything, in an isolated temp directory:

    submit_task("Fix the thing", department="mktng_ops", estimated_hours=2.0)
    -> "✓ Task 0001 submitted to MKTNG_OPS (est. 2.0h)"  (nothing else printed)

    DepartmentManager.get_staff_count("mktng_ops")   -> 5      (flat fallback)
    DepartmentManager.get_monthly_budget("mktng_ops") -> 10000  (flat fallback)

A hallucinated department name is silently accepted, confidently echoed
back in upper case, and - once the task is processed -
`ensure_allocated(department, get_monthly_budget(department))` commits a
real $10,000/month budget record to data/budgets.json for a department
that was never configured, with nothing anywhere in the chain to say so.
This is the write-side instance of the same bug family: worse than a
read-only report being ambiguous, since it manufactures persisted
financial/staffing state out of a typo.

Fix: `submit_task()` now checks `department not in
DepartmentManager.get_departments()` - the exact same canonical list
every prior fix in this family already uses - whenever a department was
explicitly supplied (never on the `department=None` auto-routed path,
which cannot produce an unrecognized name), and prints a
"Note: '<department>' is not a recognized department name - ..." line
before the submission confirmation. The task is still accepted - this
project has `create_department()` for legitimately adding new ones, so
rejecting outright would break that path - but the fallback numbers are
no longer silent. Both the CLI (direct stdout) and the web API (which
captures and returns that same stdout as `log`, per
`_run_capturing_stdout()`) get the fix from this one call site, mirroring
how `submit_task()` already fixes both surfaces for other behavior.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import contextlib
import io
import json
import shutil
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import main_v2
import web_server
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

    def post(self, path: str, body: dict):
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data,
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())


def test_cli_typo_and_hallucinated_department_get_the_honest_note():
    print_section("1. CLI `submit --dept <bad>` Gets A Disclosure Note")
    with IsolatedCwd():
        for bad in ("Engineering", "enginering", "mktng_ops", "Sales"):
            out, exc = _run_cli(["submit", "Fix the thing", "--dept", bad, "--hours", "2"])
            print(f"  --dept {bad!r}: {out!r}")
            assert exc is None, f"crashed: {exc!r}"
            assert "Note:" in out, f"no disclosure for unrecognized department {bad!r}"
            assert bad in out
            for known in REAL_DEPARTMENTS:
                assert known in out
            # Still accepted, not rejected - create_department() means an
            # unrecognized name can be legitimate.
            assert "submitted to" in out


def test_cli_real_department_gets_no_spurious_note():
    print_section("2. CLI `submit --dept <real>` Reads Clean - No Note")
    with IsolatedCwd():
        for good in REAL_DEPARTMENTS:
            out, exc = _run_cli(["submit", "Fix the thing", "--dept", good, "--hours", "2"])
            print(f"  --dept {good!r}: {out!r}")
            assert exc is None, f"crashed: {exc!r}"
            assert "Note:" not in out
            assert "submitted to" in out


def test_cli_auto_routed_department_is_unaffected():
    """No --dept at all must behave exactly as before - route_task() only
    ever returns a real department, so this fix (gated on `if department`)
    must never fire on the auto-routed path."""
    print_section("3. CLI `submit` With No --dept Is Unaffected")
    with IsolatedCwd():
        out, exc = _run_cli(["submit", "Fix the login bug in the backend", "--hours", "2"])
        print(f"  no --dept: {out!r}")
        assert exc is None, f"crashed: {exc!r}"
        assert "Note:" not in out
        assert "submitted to" in out


def test_direct_call_fallback_numbers_still_fabricated_but_now_disclosed():
    """Pins the actual mechanism the bug report above measured: the
    fallback numbers (get_staff_count/get_monthly_budget) are themselves
    unchanged (this fix doesn't touch departments.py) - only the
    disclosure at the point they get attached to a new task is new."""
    print_section("4. Fallback Numbers Are Unchanged; Only The Disclosure Is New")
    with IsolatedCwd():
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            task_id = main_v2.submit_task("Fix the thing", department="mktng_ops", estimated_hours=2.0)
        out = buf.getvalue()
        print(f"  direct call: {out!r}")
        assert task_id is not None
        assert "Note: 'mktng_ops'" in out
        assert DepartmentManager.get_staff_count("mktng_ops") == 5
        assert DepartmentManager.get_monthly_budget("mktng_ops") == 10000


def test_web_submit_unknown_department_note_reaches_the_api_response():
    """The web API never special-cased department validation itself -
    it calls straight into submit_task() and returns whatever it printed
    as the `log` field (_run_capturing_stdout(), web_server.py), so this
    fix's one call site covers both surfaces. Confirms that wiring holds,
    the same way test_web_budget_unknown_department_note.py confirmed it
    for the read-side fix."""
    print_section("5. Web API POST /api/submit Surfaces The Same Note")
    with RunningServer() as server:
        status, body = server.post("/api/submit", {"description": "Fix the thing",
                                                     "department": "mktng_ops",
                                                     "estimated_hours": 2.0})
        print(f"  POST /api/submit department=mktng_ops: {body}")
        assert status == 201, f"expected success (task still accepted), got {status}: {body}"
        assert "Note: 'mktng_ops'" in body["log"]
        assert body["task"]["department"] == "mktng_ops"

        status, body = server.post("/api/submit", {"description": "Fix the thing",
                                                     "department": "engineering",
                                                     "estimated_hours": 2.0})
        print(f"  POST /api/submit department=engineering: {body}")
        assert status == 201
        assert "Note:" not in body["log"]


def main():
    print("\n" + "=" * 60)
    print("  `submit_task()` UNKNOWN-DEPARTMENT DISCLOSURE TEST")
    print("=" * 60)

    for _ in range(2):  # run twice back-to-back: no hidden cross-run state
        test_cli_typo_and_hallucinated_department_get_the_honest_note()
        test_cli_real_department_gets_no_spurious_note()
        test_cli_auto_routed_department_is_unaffected()
        test_direct_call_fallback_numbers_still_fabricated_but_now_disclosed()
        test_web_submit_unknown_department_note_reaches_the_api_response()

    print("\n✅ All submit() unknown-department-note tests passed!\n")


if __name__ == "__main__":
    main()
