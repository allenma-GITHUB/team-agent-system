#!/usr/bin/env python3
"""
Regression test: WorkflowTemplate.create_instance() generates a unique
instance_id on every call, even in a tight loop with zero concurrency.

Checkpoint 114 found this while validating an unrelated save()-race fix and
deliberately left it unfixed for its own session (see DAILY_PROGRESS.md).
The old scheme, `f"{workflow_id}_{int(time.time())}_{id(input_data) %
10000}"`, collided constantly: `int(time.time())` barely advances across a
tight loop, and CPython's allocator reliably reuses the same address for
same-sized, short-lived dict objects, so `id(input_data) % 10000` repeats
too. Proven live, no threads involved: 2,000 consecutive single-threaded
create_instance({"n": i}) calls on one template produced 1,932 colliding
ids out of 2,000 (96.6%). A colliding id means
WorkflowEngine.instances[instance.instance_id] = instance silently
overwrote a different, unrelated WorkflowInstance - real data loss with no
error anywhere.

Fixed by generating instance_id from uuid.uuid4() instead of
timestamp+id(). This test pins the fix: it would fail against the old
scheme (verified by temporarily reverting it before writing this test) and
passes against the new one.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from workflows import WorkflowEngine, WorkflowStep, WorkflowTemplate


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def make_template(workflow_id: str = "wf_id_uniq_test") -> WorkflowTemplate:
    return WorkflowTemplate(
        workflow_id=workflow_id,
        name="ID Uniqueness Test Workflow",
        description="",
        steps=[WorkflowStep(step_id="only", name="Only Step", owner_department="qa_id")],
    )


def test_tight_loop_produces_no_colliding_ids():
    """The exact shape that proved the bug live: one template, one thread,
    a tight loop with no sleep - the id() reuse and coarse timestamp that
    broke the old scheme are both at their worst here, not at their best."""
    print_section("WorkflowTemplate.create_instance() ID Uniqueness - Tight Loop")

    template = make_template()
    n = 2000
    ids = set()
    collisions = 0

    for i in range(n):
        instance = template.create_instance({"n": i})
        if instance.instance_id in ids:
            collisions += 1
        ids.add(instance.instance_id)

    print(f"  calls={n} unique_ids={len(ids)} collisions={collisions}")
    assert collisions == 0, f"{collisions}/{n} calls produced a colliding instance_id"
    assert len(ids) == n


def test_engine_create_instance_never_overwrites_a_prior_instance():
    """The actual failure mode a collision causes: WorkflowEngine.
    create_instance() stores by instance_id, so a repeated id silently
    replaces a different instance in self.instances. Creating N instances
    back-to-back through the real engine path must leave all N retrievable
    with their own distinct input_data intact."""
    print_section("WorkflowEngine.create_instance() Does Not Lose Instances")

    path = "data/test_wfiu_workflows.json"
    if os.path.exists(path):
        os.remove(path)

    engine = WorkflowEngine(data_file=path)
    template = make_template("wf_id_uniq_engine")
    engine.register_template(template)

    n = 500
    created = []
    for i in range(n):
        instance = engine.create_instance("wf_id_uniq_engine", {"n": i})
        assert instance is not None
        created.append(instance)

    print(f"  created={n} engine.instances={len(engine.instances)}")
    assert len(engine.instances) == n, (
        f"expected {n} distinct instances, got {len(engine.instances)} - "
        "a colliding instance_id overwrote a prior instance"
    )

    seen_n_values = {engine.instances[inst.instance_id].input_data["n"] for inst in created}
    assert seen_n_values == set(range(n)), "some instance's input_data was overwritten by a collision"

    os.remove(path)


def main():
    print("\n" + "=" * 60)
    print("  WORKFLOW INSTANCE ID UNIQUENESS REGRESSION TEST")
    print("=" * 60)

    test_tight_loop_produces_no_colliding_ids()
    test_engine_create_instance_never_overwrites_a_prior_instance()

    print("\n" + "=" * 60)
    print("  [OK] All workflow instance_id uniqueness tests passed!")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
