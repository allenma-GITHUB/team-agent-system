#!/usr/bin/env python3
"""
Regression test: AgentRegistry is safe against two separate OS PROCESSES
writing the same data/agent_states.json at once, not just two threads
sharing one in-memory registry instance.

test_concurrent_save_file_race.py already proved and fixed the *threading*
version of this race (many threads sharing one AgentRegistry instance,
guarded by threading.RLock). That lock is a Python-object-level lock: it
does nothing at all across two separate `python3` processes, each with its
own AgentRegistry and its own in-memory copy of the same agents, loaded
once at construction and never refreshed afterward. README.md's own `serve`
row documents the exact production scenario that needs this: `web_server.py`
is meant to run "reading and writing the exact same data/*.json" a
separately invoked `main_v2.py` CLI command does, each a distinct process -
the identical shape checkpoints 137/138 already closed for
budgets.py/workflows.py.

Confirmed live before this fix (see DAILY_PROGRESS.md's checkpoint for it):
two real `python3` subprocesses, each a fresh AgentRegistry, each calling
register() 40 times for distinct new agent_ids against one shared data
file with no coordination beyond the (process-local) threading.RLock that
already existed - one process's save() tore the other's mid-write
(`json.decoder.JSONDecodeError: Expecting value`), and even on runs that
didn't crash, whichever process's save() landed last silently overwrote
the file with only its own 40 agents, dropping the sibling's 40 outright
(40 on disk, not the real 80).

Fixed with a cross-process fcntl.flock in agent_state.py, taken by every
AgentRegistry method that can reach save() (register(), save() itself, the
constructor's initial load) - but with a MERGE-ONLY reload, not an
overwrite like budgets.py's/workflows.py's: AgentState fields are mutated
directly by task_executor_v2.py (add_task()/remove_task()/
record_performance()) outside of any registry-held lock, so overwriting an
already-known agent's in-memory object from disk on every reload would
silently discard that in-flight mutation. See agent_state.py's
`AgentRegistry._locked()`/`load()` docstrings for the full reasoning and
the real, remaining, documented limit this does NOT close (two processes
mutating the SAME agent_id's fields before either saves - as opposed to
each registering distinct new agent_ids - still has whichever saves last
win outright for that one record).
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent_state import AgentRegistry, AgentProfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

WORKER_SOURCE = """
import sys
sys.path.insert(0, {repo_root!r})
from agent_state import AgentRegistry, AgentProfile

reg = AgentRegistry(data_file={data_file!r})
ok = 0
for i in range({n}):
    profile = AgentProfile(
        agent_id="{prefix}-" + str(i),
        name="Worker " + str(i),
        agent_type="SpecialistAgent",
        department="engineering",
        expertise_areas=["backend"],
        skill_level=3,
        capabilities=[],
        constraints=[],
    )
    reg.register(profile)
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


def test_two_processes_hammering_register_lose_nothing():
    """Two real subprocesses, no shared Python object between them at all,
    each register()-ing 40 distinct new agent_ids against one shared
    data/agent_states.json, run both sequentially and then concurrently.
    Every agent either process created must still be on disk afterward -
    neither a torn file nor a quietly lower on-disk count."""
    print_section("1. Two Real Subprocesses Hammering register() On The Same File")

    data_file = "data/test_xproc_agent_states.json"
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
    print(f"  Sequential: A registered {seq_a.stdout.strip()}, B registered {seq_b.stdout.strip()}")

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
    registered_a = int(out_a.strip())
    registered_b = int(out_b.strip())
    print(f"  Concurrent run: A registered {registered_a}, B registered {registered_b}")

    with open(data_file) as f:
        on_disk = json.load(f)  # must parse at all - the pre-fix torn-write failure

    print(f"  on_disk_agents={len(on_disk)} (expected {registered_a + registered_b})")

    assert registered_a == 40 and registered_b == 40, "both processes should see every register() succeed"
    assert len(on_disk) == 80, "an agent registered by one process was silently lost to the other's save()"

    _cleanup(data_file)


def test_read_only_methods_still_see_this_process_own_unsaved_pokes():
    """The other half of the invariant this fix has to preserve: get()
    deliberately never reloads from disk at all, and save()'s merge-only
    reload (unlike budgets.py's/workflows.py's overwrite-on-reload)
    deliberately leaves an already-known agent's in-memory object
    untouched - specifically so a direct field mutation on an AgentState
    already held by a caller (task_executor_v2.py's add_task()/
    record_performance() pattern, and this codebase's test idiom of poking
    a field directly - used across test_agent_decisions.py and others)
    survives a later get()/save() call in the same process. If this
    regresses to budgets.py's/workflows.py's overwrite-on-reload shape,
    this is exactly the failure a first draft of this fix produced."""
    print_section("2. save()'s Merge-Only Reload Still Sees An Unsaved In-Process Edit")

    data_file = "data/test_xproc_readonly_agent_states.json"
    _cleanup(data_file)

    reg = AgentRegistry(data_file=data_file)
    state = reg.register(AgentProfile(
        agent_id="readonly-poke", name="Poke Agent", agent_type="SpecialistAgent",
        department="engineering", expertise_areas=[], skill_level=3,
        capabilities=[], constraints=[],
    ))
    state.current_workload = 99  # never explicitly re-registered, simulating
                                  # task_executor_v2.py's direct field mutation
                                  # between a get()/register() and a later save()

    reg.save()  # must NOT reload-and-clobber the poke before persisting it
    reread = reg.get("readonly-poke")
    print(f"  current_workload after a direct poke + save(): {reread.current_workload}")
    assert reread.current_workload == 99
    assert reread is state  # same object identity, not a reload-replaced copy

    with open(data_file) as f:
        on_disk = json.load(f)
    assert on_disk["readonly-poke"]["current_workload"] == 99, "merge-only reload clobbered an unsaved in-process mutation before it was written"

    _cleanup(data_file)


def main():
    print("\n" + "=" * 60)
    print("  AGENT REGISTRY CROSS-PROCESS LOCK REGRESSION TEST")
    print("=" * 60)

    test_two_processes_hammering_register_lose_nothing()
    test_read_only_methods_still_see_this_process_own_unsaved_pokes()

    print("\n" + "=" * 60)
    print("  [OK] All cross-process agent registry lock tests passed!")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
