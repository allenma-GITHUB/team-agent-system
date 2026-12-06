#!/usr/bin/env python3
"""
Checkpoint 118 fixed this exact disclosure gap for the agent-facing
`list_tasks` tool in tools.py and named its own Next Steps the fact that
main_v2.py's CLI-level `list_tasks(status=None)` (the `list --status`
command) has the identical unvalidated `t["status"] == status` filter
with no disclosure at all.

Confirmed live before touching anything, via main_v2.main() run against
a crafted sys.argv inside an isolated temp directory with one real
"queued" task and nothing escalated:

    list --status escalated  -> "No tasks found."   (real status, genuinely empty)
    list --status Queued     -> "No tasks found."   (typo - capital Q)
    list --status archived   -> "No tasks found."   (hallucinated status)

All three printed byte-for-byte the same line. Unlike the tool-facing
version, a human mistyping a flag at a terminal can in principle re-read
their own command - but "No tasks found." gives no hint that anything
was mistyped at all, so the gap is the same shape, just a worse-off
reader (a model reasoning over a JSON payload has more context to work
with than a one-line CLI message does).

Fix: main_v2.py now imports tools.py's KNOWN_TASK_STATUSES (the same
constant checkpoint 118 introduced, not a second redefinition) and
prints a "Note: '<status>' is not a recognized task status - expected
one of ..." line before "No tasks found." whenever the requested status
isn't one of the four real values. A recognized status - including one
that simply has zero matches right now - prints nothing extra, same as
before this fix.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import contextlib
import io
import shutil
import tempfile

import main_v2
from tools import KNOWN_TASK_STATUSES

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # tests/ -> repo root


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


def test_typo_and_hallucinated_status_get_the_honest_note():
    print_section("1. A Typo'd Or Hallucinated Status Gets A Disclosure Note")
    with IsolatedCwd():
        out, exc = _run_cli(["submit", "a task", "--dept", "engineering", "--hours", "3"])
        assert exc is None, f"crashed: {exc!r}"

        for bad in ("Queued", "qeued", "archived", "In_Progress"):
            out, exc = _run_cli(["list", "--status", bad])
            print(f"  {bad!r}: {out!r}")
            assert exc is None, f"crashed: {exc!r}"
            assert "No tasks found." in out
            assert "Note:" in out, f"no disclosure for unrecognized status {bad!r}"
            assert bad in out
            for known in KNOWN_TASK_STATUSES:
                assert known in out


def test_a_real_status_with_genuinely_zero_matches_gets_no_spurious_note():
    """Regression guard: a real status that simply has no matching tasks
    right now must not be contaminated with a note implying it was
    mistyped."""
    print_section("2. A Real Status With Zero Matches Reads Clean - No Note")
    with IsolatedCwd():
        out, exc = _run_cli(["submit", "a task", "--dept", "engineering", "--hours", "3"])
        assert exc is None, f"crashed: {exc!r}"

        out, exc = _run_cli(["list", "--status", "escalated"])
        print(f"  escalated (none in this fixture): {out!r}")
        assert exc is None, f"crashed: {exc!r}"
        assert out == "No tasks found.\n"
        assert "Note:" not in out


def test_a_real_status_with_a_match_gets_no_note():
    """Pins that a genuine, matching status - including 'failed', the
    one main_v2.py's own tool description used to omit before checkpoint
    118 - still lists cleanly with no false disclosure."""
    print_section("3. A Real Status With A Real Match Reads Clean - No Note")
    with IsolatedCwd():
        out, exc = _run_cli(["submit", "a task", "--dept", "engineering", "--hours", "3"])
        assert exc is None, f"crashed: {exc!r}"

        out, exc = _run_cli(["list", "--status", "queued"])
        print(f"  queued: {out!r}")
        assert exc is None, f"crashed: {exc!r}"
        assert "a task" in out
        assert "Note:" not in out


def test_unfiltered_list_is_unaffected():
    """No --status flag at all must behave exactly as before - this fix
    only ever fires when a status string is actually supplied."""
    print_section("4. Calling Without --status Is Unaffected")
    with IsolatedCwd():
        out, exc = _run_cli(["submit", "a task", "--dept", "engineering", "--hours", "3"])
        assert exc is None, f"crashed: {exc!r}"

        out, exc = _run_cli(["list"])
        print(f"  no filter: {out!r}")
        assert exc is None, f"crashed: {exc!r}"
        assert "a task" in out
        assert "Note:" not in out


def main():
    print("\n" + "=" * 60)
    print("  CLI `list --status` UNKNOWN-STATUS NOTE REGRESSION TEST")
    print("=" * 60)

    for _ in range(2):  # run twice back-to-back: no hidden cross-run state
        test_typo_and_hallucinated_status_get_the_honest_note()
        test_a_real_status_with_genuinely_zero_matches_gets_no_spurious_note()
        test_a_real_status_with_a_match_gets_no_note()
        test_unfiltered_list_is_unaffected()

    print("\n✅ All CLI list --status unknown-status-note tests passed!\n")


if __name__ == "__main__":
    main()
