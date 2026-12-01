#!/usr/bin/env python3
"""
Regression test: WorkflowEngine.save() no longer races when its mutating
methods (create_instance/complete_step/approve_step/start_instance/
check_complete) are called concurrently - the same unsynchronized "mutate
shared dict -> open(path, 'w') -> json.dump()" shape checkpoint 113 found
and fixed in BudgetManager/AgentRegistry/PerformanceAnalytics, flagged
there as an unproven "likely sibling" in WorkflowEngine because workflow
execution isn't driven by TaskExecutor.execute_parallel()'s department-
thread pool the way those three are.

Proven live this session with a *direct* concurrent caller - many threads
calling create_instance() against one WorkflowEngine, padded with enough
pre-existing instances to slow each save()'s json.dump() enough to widen
the interleaving window (same trick test_concurrent_save_file_race.py uses
for the other three managers). This is deliberately NOT routed through
web_server.py's `_write_lock`: that lock only serializes the mutating HTTP
routes against each other - it does nothing for WorkflowEngine itself, and
nothing for the unlocked read-only routes (`/api/workflows`, and the
per-instance status fetched right after every workflow mutation) that read
`self.instances` directly. A class with no lock of its own is only as safe
as "every caller happens to serialize itself," which was already false for
the read paths and would become false for any future caller (a second web
layer, a background worker, direct script use) that doesn't replicate
web_server.py's incidental locking.

Confirmed live, pre-fix (250 threads calling create_instance() against an
engine pre-loaded with 50 padded instances, run 5 times): two separate real
failure shapes, matching checkpoint 113's two shapes exactly:
  - `RuntimeError: dictionary changed size during iteration` - save()'s
    `for instance_id, instance in self.instances.items()` crashing because
    another thread's create_instance() inserted into the same dict
    mid-iteration.
  - `json.decoder.JSONDecodeError: Extra data` - two threads' `open(path,
    'w')`/`json.dump()` calls interleaved their writes into one corrupt
    file.

Fixed the same way as the other three: an RLock (reentrant, because
complete_step()/approve_step() call self.check_complete() - itself
locked - while still holding the lock) now guards every method that
mutates self.instances/self.templates and/or calls save(), plus the
read-only aggregate methods (get_instance/list_instances/get_status) that
would otherwise iterate or index into self.instances while a concurrent
writer mutates it.

NOTE on test design: WorkflowTemplate.create_instance()'s own instance_id
scheme (`f"{workflow_id}_{int(time.time())}_{id(input_data) % 10000}"`) was
found, while building this test, to collide constantly in a tight loop -
even single-threaded (2000 calls in a row: 1932 collisions; see
DAILY_PROGRESS.md). That is a separate, pre-existing correctness bug (two
unrelated instances silently overwriting each other in self.instances,
losing data with no save()-race involved at all) and is deliberately NOT
exercised or fixed here - these tests assign every instance a manually
unique instance_id up front (the same explicit-key pattern
test_concurrent_save_file_race.py uses for department/agent ids) so a
failure here can only mean the save()-race fix regressed, not that the
unrelated ID-collision bug fired.
"""

import json
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from workflows import WorkflowEngine, WorkflowStep, WorkflowTemplate, WorkflowStatus


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def make_template() -> WorkflowTemplate:
    return WorkflowTemplate(
        workflow_id="wf_race_test",
        name="Race Test Workflow",
        description="",
        steps=[WorkflowStep(step_id="only", name="Only Step", owner_department="qa_race")],
    )


def _new_instance(template: WorkflowTemplate, unique_id: str, input_data=None):
    """Build a WorkflowInstance through the real create_instance() path,
    then overwrite its auto-generated instance_id with a manually unique
    one - sidesteps that generator's own collision bug (see module
    docstring) so these tests isolate the save()-race fix specifically."""
    instance = template.create_instance(input_data or {})
    instance.instance_id = unique_id
    return instance


def test_concurrent_start_instance_does_not_corrupt_or_lose_state():
    """Many threads each advancing a distinct, uniquely-keyed, already-
    created instance through the real start_instance() call (template
    lookup -> mutate -> self.save(), the same shape create_instance() and
    every other mutator share) at once, against an engine padded with
    enough instances to make each save() slow - the resulting file must
    parse and show every instance as actually started, not merely
    "didn't crash."."""
    print_section("WorkflowEngine.save() Under Concurrent start_instance()")

    path = "data/test_wcsr_workflows.json"
    if os.path.exists(path):
        os.remove(path)

    engine = WorkflowEngine(data_file=path)
    template = make_template()
    engine.register_template(template)

    n_threads = 400
    instance_ids = []

    # Pad each instance with a big step_results blob so each save()'s
    # json.dump() has real work to do - widens the window a pre-fix
    # save() would race in.
    for i in range(n_threads):
        inst = _new_instance(template, f"start_race_{i}", {"pad": "x" * 6000, "i": i})
        engine.instances[inst.instance_id] = inst
        instance_ids.append(inst.instance_id)

    def worker(instance_id):
        engine.start_instance(instance_id)

    threads = [threading.Thread(target=worker, args=(iid,)) for iid in instance_ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    with open(path) as f:
        raw = f.read()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise AssertionError(f"data/workflows.json was corrupted by concurrent save() calls: {e}")

    mem_started = sum(1 for i in engine.instances.values() if i.status == WorkflowStatus.IN_PROGRESS)
    disk_started = sum(1 for v in data.values() if v["status"] == "in_progress")
    print(f"  mem_started={mem_started} disk_started={disk_started} (expected {n_threads})")

    assert len(data) == n_threads, "on-disk instance count doesn't match - a save() landed out of order or crashed mid-write"
    assert mem_started == n_threads, "an in-progress start_instance() call was lost in memory"
    assert disk_started == mem_started, "on-disk started count lagged real in-memory count - a save() landed out of order"

    os.remove(path)


def test_concurrent_mutation_and_read_does_not_crash_or_corrupt():
    """The shape the unlocked read-only routes actually hit in production:
    one thread repeatedly calling list_instances()/get_status() while other
    threads concurrently complete_step() on distinct instances. Before the
    fix, list_instances()'s `sorted(self.instances.values(), ...)` iterating
    while another thread mutates the same dict is exactly the "dictionary
    changed size during iteration"-shaped crash this checkpoint proved live
    (there, via concurrent inserts; here, via concurrent in-place mutation
    of dict values while iterating .values())."""
    print_section("Concurrent Reads vs. Concurrent Writes")

    path = "data/test_wcsr_workflows_rw.json"
    if os.path.exists(path):
        os.remove(path)

    engine = WorkflowEngine(data_file=path)
    template = make_template()
    engine.register_template(template)

    n_instances = 150
    instance_ids = []
    for i in range(n_instances):
        inst = _new_instance(template, f"rw_{i}", {"n": i})
        engine.instances[inst.instance_id] = inst
        engine.start_instance(inst.instance_id)
        instance_ids.append(inst.instance_id)
    engine.save()

    errors = []

    def writer(instance_id):
        try:
            engine.complete_step(instance_id, "only", {"ok": True})
        except Exception as e:  # noqa: BLE001 - capturing for the assertion below
            errors.append(e)

    def reader():
        for _ in range(200):
            try:
                engine.list_instances()
                for iid in instance_ids[:20]:
                    engine.get_status(iid)
            except Exception as e:  # noqa: BLE001
                errors.append(e)

    threads = [threading.Thread(target=writer, args=(iid,)) for iid in instance_ids]
    threads += [threading.Thread(target=reader) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"concurrent read/write raised: {errors[:3]}"

    with open(path) as f:
        raw = f.read()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise AssertionError(f"data/workflows.json was corrupted by concurrent save() calls: {e}")

    completed = sum(1 for v in data.values() if v["status"] == "completed")
    print(f"  completed_on_disk={completed} (expected {n_instances})")
    assert completed == n_instances, "a complete_step() result was lost to a save() race"

    os.remove(path)


def main():
    print("\n" + "=" * 60)
    print("  WORKFLOW ENGINE CONCURRENT SAVE() RACE REGRESSION TEST")
    print("=" * 60)

    test_concurrent_start_instance_does_not_corrupt_or_lose_state()
    test_concurrent_mutation_and_read_does_not_crash_or_corrupt()

    print("\n" + "=" * 60)
    print("  [OK] All workflow concurrent save() race tests passed!")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
