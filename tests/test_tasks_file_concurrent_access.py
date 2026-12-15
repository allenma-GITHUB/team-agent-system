#!/usr/bin/env python3
"""
Regression test: main_v2.py's TASKS_FILE (data/tasks.json) no longer races
when submit_task()/process_tasks() are called concurrently.

Named and left unproven in checkpoint 127's Next Steps as "workflows.py's
WorkflowManager.save() race" - re-investigated this session and found
already fixed at checkpoint 114 (WorkflowEngine has held a threading.RLock
since then; there is no class named WorkflowManager anywhere in this repo -
confirmed via `grep -rn WorkflowManager`). That bullet was stale, not a
live gap - noted in DAILY_PROGRESS.md rather than "fixed" a second time.

The real, previously-unexamined gap was adjacent to it: unlike
budgets.py/agent_state.py/performance.py/workflows.py (checkpoints
113/114), which each guard ONE shared in-memory manager instance with a
threading.RLock, main_v2.py's submit_task()/process_tasks() are plain
module functions operating directly on TASKS_FILE with **no
synchronization of any kind** - not even the in-process kind the other
four already have.

Confirmed live before writing a line of fix: 60 threads calling
submit_task() concurrently (same process, no lock) left only 4 of 60
tasks on disk. Most calls raised an uncaught
`json.decoder.JSONDecodeError: Expecting value` reading TASKS_FILE mid-
write by another thread - a torn/empty file, worse than the other four
managers' pre-fix failure shape, because `open(path, "w")` truncates the
file to zero bytes the instant it opens, before json.dump() writes a
single byte back. This is reachable through two real call paths that
share no Python process at all and so could never be protected by a
threading.Lock alone: two separate `main_v2.py submit`/`process`
invocations run from a terminal at once, or one CLI invocation racing
web_server.py's dashboard (which calls these same two functions, but only
ever serializes them against ITSELF via its own in-process `_write_lock` -
see web_server.py's docstring for that lock).

Fixed with two changes, both in main_v2.py:
  - `_tasks_file_lock()`: an `fcntl.flock`-backed lock on a dedicated
    `data/tasks.lock` file, held for the full read-modify-write-then-
    persist duration of submit_task() and process_tasks() - the same
    whole-operation-locked shape checkpoint 113 used, needed here because
    a narrower lock (just the read, then just the write) would still lose
    an update: process_tasks() could read a stale task list, a concurrent
    submit_task() could append and persist a new task in between, and
    process_tasks()'s later write-back would silently clobber it with no
    corruption at all. fcntl is POSIX-only; acceptable since nothing in
    this repo claims Windows support (checked README.md/QUICKSTART.md/
    CLAUDE.md - none mention a platform), and it is standard library, not
    a new dependency.
  - `_write_tasks_atomically()`: writes to a temp file in the same
    directory and `os.replace()`s it into place, so the three read-only
    call sites that deliberately take no lock (list_tasks(), show_task(),
    show_status(), and web_server.py's `_tasks()`) can never observe a
    truncated file - only the complete old content or the complete new
    content.

This test proves two distinct things the fix has to get right:
  1. Many concurrent submit_task() calls must not corrupt the file or
     lose any of them (the direct repro shape above).
  2. A task submitted WHILE process_tasks() is mid-run (after its read,
     before its write-back) must survive process_tasks()'s own write -
     the "no corruption, but still a silent clobber" failure shape a
     lock around the read and a separate lock around the write would not
     catch, but a lock held across the whole operation does.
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
from unittest.mock import patch

import main_v2
from task_executor_v2 import TaskExecutor

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # tests/ -> repo root


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


class IsolatedCwd:
    """Same pattern as tests/test_cli_list_unknown_status_note.py - main_v2's
    DATA_DIR/TASKS_FILE/TASKS_LOCK_FILE are relative Paths resolved against
    the current working directory, so an isolated tempdir + chdir() is what
    keeps this test off the real data/tasks.json."""

    def __enter__(self):
        self._original_cwd = os.getcwd()
        self._tmpdir = tempfile.mkdtemp()
        shutil.copy(os.path.join(REPO_ROOT, "config.json"), self._tmpdir)
        os.chdir(self._tmpdir)
        return self._tmpdir

    def __exit__(self, *exc):
        os.chdir(self._original_cwd)
        shutil.rmtree(self._tmpdir, ignore_errors=True)


def test_concurrent_submit_task_loses_nothing_and_never_corrupts():
    """The direct repro shape: N threads calling submit_task() at once,
    with no other synchronization, must leave exactly N well-formed tasks
    with N unique ids on disk - not a crash, not a lost update."""
    print_section("1. Concurrent submit_task() - no loss, no corruption")

    with IsolatedCwd():
        main_v2.init_system()

        num_threads = 40
        barrier = threading.Barrier(num_threads)
        errors = []

        def submit_one(i):
            barrier.wait()
            try:
                main_v2.submit_task(f"concurrent task {i}", department="engineering",
                                     estimated_hours=1.0)
            except Exception as exc:  # noqa: BLE001 - the pre-fix failure mode
                errors.append(exc)

        threads = [threading.Thread(target=submit_one, args=(i,)) for i in range(num_threads)]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            for t in threads:
                t.start()
            for t in threads:
                t.join()

        assert not errors, f"submit_task() raised under concurrency: {errors!r}"

        raw = main_v2.TASKS_FILE.read_text()
        tasks = json.loads(raw)  # must parse - pre-fix this raised JSONDecodeError
        assert len(tasks) == num_threads, (
            f"expected {num_threads} persisted tasks, found {len(tasks)} "
            f"(pre-fix repro: only 4/60 survived)"
        )
        ids = [t["id"] for t in tasks]
        assert len(set(ids)) == num_threads, f"duplicate task ids: {ids!r}"

        print(f"  {num_threads}/{num_threads} tasks persisted, all ids unique. PASS")


def test_process_tasks_does_not_clobber_a_task_submitted_mid_run():
    """A task submitted via a second, concurrent caller while process_tasks()
    is between its read and its write-back must still be there afterward -
    the silent-clobber shape a lock around just the read, or just the
    write, would not catch."""
    print_section("2. process_tasks() does not clobber a concurrent submit_task()")

    with IsolatedCwd():
        main_v2.init_system()
        # Two pre-existing tasks, not one: process_tasks() only takes the
        # execute_parallel() branch this test patches when len(queued) > 1 -
        # with just one queued task it calls execute() (sequential branch)
        # instead, which this test does not patch.
        for desc in ("pre-existing queued task 1", "pre-existing queued task 2"):
            existing_id = main_v2.submit_task(desc, department="engineering", estimated_hours=1.0)
            assert existing_id is not None

        concurrent_submit_done = threading.Event()

        def fake_execute_parallel(self, tasks):
            # Runs INSIDE process_tasks()'s held _tasks_file_lock(), the
            # same place the real TaskExecutor.execute_parallel() would run.
            # Spawns the "second caller" in a separate thread and waits for
            # it to finish attempting its submit - proving (not assuming)
            # that attempt is blocked by the lock until this function
            # returns and process_tasks() releases it.
            t = threading.Thread(
                target=lambda: (main_v2.submit_task("submitted mid-run", department="design",
                                                      estimated_hours=1.0),
                                 concurrent_submit_done.set())
            )
            t.start()
            t.join(timeout=2.0)
            assert not concurrent_submit_done.is_set(), (
                "the concurrent submit_task() completed WHILE process_tasks() still "
                "held the lock - the lock is not actually serializing them"
            )
            return [{"status": "completed", "summary": "faked for this test",
                      "analysis": "", "quality_score": 4.0, "tokens_used": 10,
                      "token_cost": 0.0} for _ in tasks]

        buf = io.StringIO()
        with patch.object(TaskExecutor, "execute_parallel", fake_execute_parallel):
            with contextlib.redirect_stdout(buf):
                main_v2.process_tasks(parallel=True)

        # The background thread may still be finishing its own print/return
        # after process_tasks() released the lock and returned - give it a
        # moment, the same way a real caller would before reading the file.
        concurrent_submit_done.wait(timeout=2.0)
        assert concurrent_submit_done.is_set(), "concurrent submit_task() never completed at all"

        tasks = json.loads(main_v2.TASKS_FILE.read_text())
        descriptions = {t["description"] for t in tasks}
        assert "pre-existing queued task 1" in descriptions
        assert "pre-existing queued task 2" in descriptions
        assert "submitted mid-run" in descriptions, (
            "the task submitted mid-run was clobbered by process_tasks()'s "
            "stale write-back - the lock did not cover the whole operation"
        )
        assert len(tasks) == 3, f"expected exactly 3 tasks, found {len(tasks)}: {descriptions!r}"

        print("  Both the pre-existing and the mid-run-submitted task survived. PASS")


if __name__ == "__main__":
    test_concurrent_submit_task_loses_nothing_and_never_corrupts()
    test_process_tasks_does_not_clobber_a_task_submitted_mid_run()
    print("\n✅ All tests passed!")
