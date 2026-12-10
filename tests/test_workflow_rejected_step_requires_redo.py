#!/usr/bin/env python3
"""
Test that approve_step() cannot record a decision on a step unless that
step is genuinely AWAITING_APPROVAL - i.e. its work was (re)done since the
last decision, not reused from before a rejection.

Proven live before this fix: reject a step (REJECTED, its budget hold
released back to the department), then call approve_step() a second time
with approved=True and no rework in between - it flipped straight to
APPROVED, reusing the exact same step_results dict the rejection applied to,
and confirmed $0 of the step's estimated_cost (confirm_reservation() on a
reference cancel_reservation() had already popped is a silent no-op). The
response read "Step verify approved by tech_lead" - a clean success - for
a step whose real output was never redone and whose budget was never
actually recharged. This is this project's own named signature bug (work
recorded as done when it wasn't) via a third entry point: approve_step()
itself, rather than complete_step()/execute_step() (checkpoints 27/28) or a
request-field type-trust gap (checkpoint 122).

A second, closely related gap sat right behind it: once a step WAS
legitimately redone after rejection and re-approved, the workflow instance
itself still reported status "paused" forever - including once every
remaining step genuinely completed - because nothing ever reset
instance.status back to IN_PROGRESS on the rejection/PAUSED path, the same
way complete_step() already did for the ESCALATED path. Both fixes landed
together since the second only matters once the first is closed (the
illegitimate shortcut this file's headline test blocks never hit the
PAUSED-stuck path at all, since approve_step() now refuses it outright).
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from workflows import WorkflowEngine, create_bug_fix_workflow, WorkflowStatus, StepStatus
from budgets import BudgetManager
from agent_state import AgentRegistry, AgentProfile

# Isolated instead of the shared global managers, per project convention.
budget_manager = BudgetManager(data_file="data/test_wrr_budgets.json")
agent_registry = AgentRegistry(data_file="data/test_wrr_agents.json")


class FakeExecutor:
    def execute(self, department, description, task_id=None):
        return {"status": "completed", "summary": f"did {description}"}


def _register_tech_lead():
    state = agent_registry.get("tech_lead")
    if state is None:
        agent_registry.register(AgentProfile(
            agent_id="tech_lead", name="tech_lead", agent_type="TechLeadAgent",
            department="engineering", expertise_areas=[], skill_level=4,
            capabilities=[], constraints=[]
        ))


def _engine() -> WorkflowEngine:
    engine = WorkflowEngine(
        data_file="data/test_wrr_engine.json",
        budget_manager=budget_manager,
        agent_state_registry=agent_registry
    )
    engine.register_template(create_bug_fix_workflow())
    # allocate(), not ensure_allocated(): a prior run's spent/reserved on
    # this department name would otherwise survive into this run (per
    # project convention - BudgetManager persists to disk).
    budget_manager.allocate("engineering", 10000)
    return engine


def _drive_to_rejected_verify(engine: WorkflowEngine, exe: FakeExecutor):
    """Fresh bug_fix instance, driven through triage/fix/verify and
    rejected at verify (approval_role=tech_lead, $500 estimated_cost)."""
    instance = engine.create_instance("bug_fix", {"title": "Crash on save"})
    engine.start_instance(instance.instance_id)
    for _ in range(3):  # triage, fix, verify
        step = engine.get_next_step(instance.instance_id)
        assert step is not None
        engine.execute_step(instance.instance_id, step.step_id, exe)
    ok, reason = engine.approve_step(instance.instance_id, "verify", approved=False, approver_id="tech_lead")
    assert ok, reason
    return instance


def print_section(title: str):
    print(f"\n{'='*60}\n  {title}\n{'='*60}\n")


def test_reapproving_a_rejected_step_without_redo_is_refused():
    print_section("1. A rejected step cannot be approved without being redone first")
    engine = _engine()
    exe = FakeExecutor()
    _register_tech_lead()
    instance = _drive_to_rejected_verify(engine, exe)

    assert instance.step_status["verify"] == StepStatus.REJECTED
    assert instance.status == WorkflowStatus.PAUSED
    rejected_result = dict(instance.step_results["verify"])
    budget = budget_manager.get_budget("engineering")
    reserved_after_rejection = budget.reserved_total()
    spent_after_rejection = budget.spent

    ok, reason = engine.approve_step(instance.instance_id, "verify", approved=True, approver_id="tech_lead")
    print(f"  re-approve without redo -> ok={ok}, reason={reason!r}")
    assert ok is False
    assert "not awaiting approval" in reason

    print(f"  verify status unchanged: {instance.step_status['verify'].value}")
    assert instance.step_status["verify"] == StepStatus.REJECTED
    assert instance.step_results["verify"] == rejected_result
    assert budget.reserved_total() == reserved_after_rejection
    assert budget.spent == spent_after_rejection
    print("  budget untouched: no $500 was ever confirmed for work that was never redone")


def test_rejecting_an_already_decided_step_without_redo_is_also_refused():
    print_section("2. The same guard blocks a second REJECT, not just a second approve")
    engine = _engine()
    exe = FakeExecutor()
    _register_tech_lead()
    instance = _drive_to_rejected_verify(engine, exe)

    ok, reason = engine.approve_step(instance.instance_id, "verify", approved=False, approver_id="tech_lead")
    print(f"  reject an already-rejected step -> ok={ok}, reason={reason!r}")
    assert ok is False
    assert "not awaiting approval" in reason


def test_approving_an_already_approved_step_again_is_refused():
    print_section("3. An already-APPROVED step can't be re-decided either, without new work")
    engine = _engine()
    exe = FakeExecutor()
    _register_tech_lead()
    instance = _drive_to_rejected_verify(engine, exe)

    # Legitimate redo, then a real approval.
    engine.execute_step(instance.instance_id, "verify", exe)
    ok, reason = engine.approve_step(instance.instance_id, "verify", approved=True, approver_id="tech_lead")
    assert ok, reason
    assert instance.step_status["verify"] == StepStatus.APPROVED

    # Calling it again, with no further rework, must not succeed a second time.
    ok, reason = engine.approve_step(instance.instance_id, "verify", approved=True, approver_id="tech_lead")
    print(f"  re-approve an already-approved step -> ok={ok}, reason={reason!r}")
    assert ok is False
    assert "not awaiting approval" in reason


def test_legitimate_redo_then_reapproval_reaches_completed_via_the_normal_path():
    print_section("4. Reject -> redo -> re-approve -> the workflow actually finishes (not stuck 'paused')")
    engine = _engine()
    exe = FakeExecutor()
    _register_tech_lead()
    instance = _drive_to_rejected_verify(engine, exe)
    iid = instance.instance_id

    # Redo the rejected work for real.
    ok = engine.execute_step(iid, "verify", exe)
    assert ok
    print(f"  after redo: verify={instance.step_status['verify'].value}, instance={instance.status.value}")
    assert instance.step_status["verify"] == StepStatus.AWAITING_APPROVAL
    # The PAUSED-stuck gap: complete_step() resetting ESCALATED but not
    # PAUSED back to IN_PROGRESS used to leave this at 'paused' forever,
    # even once every step eventually finished.
    assert instance.status == WorkflowStatus.IN_PROGRESS

    ok, reason = engine.approve_step(iid, "verify", approved=True, approver_id="tech_lead")
    assert ok, reason

    # Reach 'deploy' through the normal CLI/dashboard path - get_next_step() -
    # not by naming it directly, proving the instance is truly unstuck.
    next_step = engine.get_next_step(iid)
    print(f"  get_next_step() after re-approval -> {next_step.step_id if next_step else None}")
    assert next_step is not None and next_step.step_id == "deploy"

    engine.execute_step(iid, "deploy", exe)
    status = engine.get_status(iid)
    print(f"  final status: {status['status']}")
    assert status["status"] == "completed"


def test_first_time_approval_is_unaffected():
    print_section("5. Sanity: the ordinary first-time approval flow still works")
    engine = _engine()
    exe = FakeExecutor()
    _register_tech_lead()
    instance = engine.create_instance("bug_fix", {"title": "ordinary"})
    engine.start_instance(instance.instance_id)
    for _ in range(3):
        step = engine.get_next_step(instance.instance_id)
        engine.execute_step(instance.instance_id, step.step_id, exe)

    assert instance.step_status["verify"] == StepStatus.AWAITING_APPROVAL
    ok, reason = engine.approve_step(instance.instance_id, "verify", approved=True, approver_id="tech_lead")
    print(f"  ok={ok}, reason={reason!r}")
    assert ok is True
    assert instance.step_status["verify"] == StepStatus.APPROVED


def main():
    print("\n" + "=" * 60)
    print("  REJECTED-STEP RE-APPROVAL / PAUSED-STUCK-INSTANCE REGRESSION TEST")
    print("=" * 60)

    test_reapproving_a_rejected_step_without_redo_is_refused()
    test_rejecting_an_already_decided_step_without_redo_is_also_refused()
    test_approving_an_already_approved_step_again_is_refused()
    test_legitimate_redo_then_reapproval_reaches_completed_via_the_normal_path()
    test_first_time_approval_is_unaffected()

    print("\n" + "=" * 60)
    print("  [OK] All rejected-step redo/re-approval tests passed!")
    print("=" * 60 + "\n")

    import pathlib
    for f in ["data/test_wrr_budgets.json", "data/test_wrr_agents.json", "data/test_wrr_engine.json"]:
        pathlib.Path(f).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
