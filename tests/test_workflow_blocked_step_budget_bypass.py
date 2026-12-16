#!/usr/bin/env python3
"""
A step blocked by get_next_step()'s own budget-reservation gate could have
its gate skipped entirely by calling execute_step()/approve_step() directly
on its step_id - the two things `main_v2.py`'s `workflow complete <id>
<step>` and the dashboard's "Complete Step" button (confirmed at
static/dashboard.html:757-758) actually do, since neither ever requires a
prior `workflow next` call.

Proven live before this fix: drain a department below a gated step's
estimated_cost - get_next_step() correctly BLOCKs the step and ESCALATEs
the instance, with no reservation made (reserve_funds() failed, so nothing
was ever added to budget.reserved). Calling execute_step() directly on that
same step_id anyway ran the executor and moved the step straight to
AWAITING_APPROVAL, un-escalating the instance back to IN_PROGRESS; a
subsequent approve_step() call then moved it to APPROVED and called
confirm_reservation() on a reference that had never been reserved -
commit_reservation() pops that reference's 0.0 default and returns it, so
nothing errors and nothing logs, but nothing was ever charged either. The
feature_request template's "budget_approval" step ($15,000, gated behind
approval_role="ceo" against engineering's budget, confirmed at
workflows.py's create_feature_request_workflow()) reached APPROVED with
engineering's budget never touched at all - this project's own named
signature bug (work/approval recorded as done when the thing it protects
never happened), applied to the one gate `requires_approval`+
`estimated_cost` exists to enforce.

The fix pulls get_next_step()'s reservation logic into
_ensure_budget_reserved() and calls it from execute_step() too, before the
executor ever runs - mirroring the depends_on/output_schema checks
complete_step() and execute_step() already apply themselves rather than
trusting a caller went through get_next_step() first.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from workflows import WorkflowEngine, create_feature_request_workflow, StepStatus, WorkflowStatus
from budgets import BudgetManager
from agent_state import AgentRegistry, AgentProfile

# Isolated instead of the shared global managers, per project convention.
budget_manager = BudgetManager(data_file="data/test_wbb_budgets.json")
agent_registry = AgentRegistry(data_file="data/test_wbb_agents.json")


class FakeExecutor:
    """Always "succeeds" - the point here is the budget gate, not department
    routing/decision-engine behavior, which other tests already cover."""
    def execute(self, department, description, task_id=None):
        return {"status": "completed", "summary": f"did {description}"}


def _register(agent_id: str, agent_type: str):
    if agent_registry.get(agent_id) is None:
        agent_registry.register(AgentProfile(
            agent_id=agent_id, name=agent_id, agent_type=agent_type,
            department="engineering", expertise_areas=[], skill_level=4,
            capabilities=[], constraints=[]
        ))


def _engine(engineering_budget: float) -> WorkflowEngine:
    engine = WorkflowEngine(
        data_file="data/test_wbb_engine.json",
        budget_manager=budget_manager,
        agent_state_registry=agent_registry
    )
    engine.register_template(create_feature_request_workflow())
    # allocate(), not ensure_allocated(): a prior run's `spent`/`reserved` on
    # this same department name would otherwise survive into this run (per
    # project convention - BudgetManager persists to disk) and mask exactly
    # the regression this file exists to catch.
    budget_manager.allocate("engineering", engineering_budget)
    budget_manager.allocate("design", 10000)
    _register("design_lead", "DesignLeadAgent")
    _register("ceo", "CEOAgent")
    _register("tech_lead", "TechLeadAgent")
    return engine


def _drive_to_blocked_budget_approval(engine: WorkflowEngine, exe: FakeExecutor):
    """Create a fresh feature_request instance and run it normally (through
    get_next_step()) up to - and including - the point where
    'budget_approval' gets correctly BLOCKed by an underfunded department."""
    instance = engine.create_instance("feature_request", {"title": "Add dark mode"})
    engine.start_instance(instance.instance_id)

    step = engine.get_next_step(instance.instance_id)
    assert step.step_id == "intake"
    assert engine.execute_step(instance.instance_id, "intake", exe)

    step = engine.get_next_step(instance.instance_id)
    assert step.step_id == "design"
    assert engine.execute_step(instance.instance_id, "design", exe)
    ok, reason = engine.approve_step(instance.instance_id, "design", True, approver_id="design_lead")
    assert ok, reason

    step = engine.get_next_step(instance.instance_id)
    assert step.step_id == "estimation"
    assert engine.execute_step(instance.instance_id, "estimation", exe)

    # budget_approval needs $15,000 from engineering - get_next_step() must
    # refuse to hand it out and BLOCK the step instead.
    step = engine.get_next_step(instance.instance_id)
    assert step is None
    assert instance.step_status["budget_approval"] == StepStatus.BLOCKED
    assert instance.status == WorkflowStatus.ESCALATED
    return instance


def print_section(title: str):
    print(f"\n{'='*60}\n  {title}\n{'='*60}\n")


def test_get_next_step_blocks_an_unaffordable_gated_step_with_no_reservation():
    print_section("1. Sanity: get_next_step() blocks it and reserves nothing")
    engine = _engine(engineering_budget=1000)
    exe = FakeExecutor()
    instance = _drive_to_blocked_budget_approval(engine, exe)

    budget = budget_manager.get_budget("engineering")
    reference = engine._budget_reference(instance.instance_id, "budget_approval")
    print(f"  engineering: spent={budget.spent}, reserved={budget.reserved}")
    assert budget.spent == 0.0
    assert reference not in budget.reserved


def test_execute_step_on_a_blocked_step_does_not_run_the_work_or_bypass_the_gate():
    print_section("2. execute_step() on the BLOCKED step_id directly - must refuse, not bypass")
    engine = _engine(engineering_budget=1000)
    exe = FakeExecutor()
    instance = _drive_to_blocked_budget_approval(engine, exe)

    ok = engine.execute_step(instance.instance_id, "budget_approval", exe)
    print(f"  execute_step('budget_approval') = {ok}")
    print(f"  budget_approval status = {instance.step_status['budget_approval']}")
    print(f"  instance.status = {instance.status}")
    assert ok is False
    assert instance.step_status["budget_approval"] == StepStatus.BLOCKED
    assert instance.status == WorkflowStatus.ESCALATED

    budget = budget_manager.get_budget("engineering")
    reference = engine._budget_reference(instance.instance_id, "budget_approval")
    assert budget.spent == 0.0
    assert reference not in budget.reserved


def test_approve_step_cannot_be_reached_after_the_bypassed_execute_attempt():
    print_section("3. approve_step() on the same step_id - still refuses, step never left BLOCKED")
    engine = _engine(engineering_budget=1000)
    exe = FakeExecutor()
    instance = _drive_to_blocked_budget_approval(engine, exe)

    engine.execute_step(instance.instance_id, "budget_approval", exe)
    ok, reason = engine.approve_step(instance.instance_id, "budget_approval", True, approver_id="ceo")
    print(f"  approve_step('budget_approval') = ok={ok}, reason={reason!r}")
    assert ok is False
    assert instance.step_status["budget_approval"] == StepStatus.BLOCKED

    budget = budget_manager.get_budget("engineering")
    reference = engine._budget_reference(instance.instance_id, "budget_approval")
    assert budget.spent == 0.0
    assert reference not in budget.reserved


def test_a_step_never_routed_through_get_next_step_at_all_is_still_gated():
    print_section("4. Skipping get_next_step() entirely - execute_step() cold on a PENDING step")
    engine = _engine(engineering_budget=1000)
    exe = FakeExecutor()

    instance = engine.create_instance("feature_request", {"title": "Add dark mode"})
    engine.start_instance(instance.instance_id)
    # Drive the three steps budget_approval depends on, but never once call
    # get_next_step() for budget_approval itself - call execute_step() on it
    # cold, exactly as `workflow complete <id> budget_approval` would from a
    # terminal that never ran `workflow next` up to this point.
    engine.execute_step(instance.instance_id, "intake", exe)
    engine.execute_step(instance.instance_id, "design", exe)
    engine.approve_step(instance.instance_id, "design", True, approver_id="design_lead")
    engine.execute_step(instance.instance_id, "estimation", exe)
    assert instance.step_status["budget_approval"] == StepStatus.PENDING

    ok = engine.execute_step(instance.instance_id, "budget_approval", exe)
    print(f"  execute_step('budget_approval') cold = {ok}")
    print(f"  budget_approval status = {instance.step_status['budget_approval']}")
    assert ok is False
    assert instance.step_status["budget_approval"] == StepStatus.BLOCKED
    assert instance.status == WorkflowStatus.ESCALATED

    budget = budget_manager.get_budget("engineering")
    assert budget.spent == 0.0
    assert not budget.reserved


def test_topping_up_the_budget_then_calling_execute_step_directly_now_succeeds_for_real():
    print_section("5. Once affordable, the SAME direct call now reserves and completes for real")
    engine = _engine(engineering_budget=1000)
    exe = FakeExecutor()
    instance = _drive_to_blocked_budget_approval(engine, exe)

    # Top up, same as an operator funding the department for a new period.
    budget_manager.allocate("engineering", 50000)

    ok = engine.execute_step(instance.instance_id, "budget_approval", exe)
    print(f"  execute_step('budget_approval') after top-up = {ok}")
    assert ok is True
    assert instance.step_status["budget_approval"] == StepStatus.AWAITING_APPROVAL
    assert instance.status == WorkflowStatus.IN_PROGRESS

    budget = budget_manager.get_budget("engineering")
    reference = engine._budget_reference(instance.instance_id, "budget_approval")
    print(f"  engineering: spent={budget.spent}, reserved={budget.reserved}")
    assert budget.spent == 0.0  # held, not yet committed
    assert budget.reserved.get(reference) == 15000

    ok, reason = engine.approve_step(instance.instance_id, "budget_approval", True, approver_id="ceo")
    print(f"  approve_step('budget_approval') = ok={ok}, reason={reason!r}")
    assert ok is True
    budget = budget_manager.get_budget("engineering")
    print(f"  engineering after approval: spent={budget.spent}, reserved={budget.reserved}")
    assert budget.spent == 15000.0
    assert reference not in budget.reserved


def test_normal_path_through_get_next_step_is_unaffected_end_to_end():
    print_section("6. Regression: a fully-affordable instance still completes normally")
    engine = _engine(engineering_budget=50000)
    exe = FakeExecutor()

    instance = engine.create_instance("feature_request", {"title": "Add dark mode"})
    engine.start_instance(instance.instance_id)

    plan = [
        ("intake", None), ("design", "design_lead"), ("estimation", None),
        ("budget_approval", "ceo"), ("development", None), ("qa", "tech_lead"), ("launch", None),
    ]
    for step_id, approver in plan:
        step = engine.get_next_step(instance.instance_id)
        assert step is not None and step.step_id == step_id, (
            f"expected '{step_id}', got {step.step_id if step else None}"
        )
        assert engine.execute_step(instance.instance_id, step_id, exe)
        if approver:
            ok, reason = engine.approve_step(instance.instance_id, step_id, True, approver_id=approver)
            assert ok, reason

    print(f"  status = {instance.status}")
    assert engine.check_complete(instance.instance_id) is True
    assert instance.status == WorkflowStatus.COMPLETED

    eng = budget_manager.get_budget("engineering")
    design = budget_manager.get_budget("design")
    print(f"  engineering spent={eng.spent}, design spent={design.spent}")
    assert eng.spent == 15000.0  # budget_approval's estimated_cost, budget_department=engineering
    assert design.spent == 3000.0  # design's own estimated_cost


def main():
    test_get_next_step_blocks_an_unaffordable_gated_step_with_no_reservation()
    test_execute_step_on_a_blocked_step_does_not_run_the_work_or_bypass_the_gate()
    test_approve_step_cannot_be_reached_after_the_bypassed_execute_attempt()
    test_a_step_never_routed_through_get_next_step_at_all_is_still_gated()
    test_topping_up_the_budget_then_calling_execute_step_directly_now_succeeds_for_real()
    test_normal_path_through_get_next_step_is_unaffected_end_to_end()
    print("\nAll blocked-step budget-bypass tests passed.\n")


if __name__ == "__main__":
    main()
