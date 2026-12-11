#!/usr/bin/env python3
"""
Checkpoint 124. OrganizationDecisionMaker.approve_decision()
(agent_decisions.py) computed the labor charge for an approval-required
decision as `decision.recommended_deadline * 100 if
decision.recommended_deadline else 500` - the exact truthy-zero bug
checkpoint 100 already fixed in its sibling bridge,
BudgetManager.approve_decision() (budgets.py), for the same
DecisionResult.recommended_deadline field, just never closed here.

recommended_deadline is set verbatim from the real estimated_hours a task
was given (agent_decisions.AgentDecisionEngine.decide()'s "execute"
returns) - 0.0 is a genuine, legitimate value for a task declared to need
no time, not a placeholder for "unknown." But `if
decision.recommended_deadline` treats 0.0 as falsy, so a 0-hour decision
that still requires approval (e.g. gated by required_approval_level
alone, not by size or complexity) is billed the hardcoded $500 mock cost
instead of the real $0.

Confirmed live before the fix: a 0.0-hour, approval-required decision
checked against a $10 budget_available - nowhere near enough for the
fabricated $500, but far more than the real $0 cost - was rejected.

Fixed the same way checkpoint 100 fixed its sibling: `decision.
recommended_deadline is not None` replaces the truthy check, so only a
genuinely-absent estimate (None - every delegate/escalate DecisionResult
leaves it at its dataclass default) falls back to the $500 mock cost.

This class has no caller in production code today (task_executor_v2.py's
budget check goes through budgets.BudgetManager.approve_decision(), not
this one) - see DAILY_PROGRESS.md's standing "OrganizationDecisionMaker"
Next Steps item for that still-open policy question. The bug fixed here
is independent of that: whenever this bridge does get wired up (or is
exercised directly, as this test and tests/test_agent_decisions.py's demo
already do), it must not misprice the one case its own sibling was
already fixed to get right.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent_state import AgentProfile, AgentRegistry
from agent_decisions import DecisionResult, OrganizationDecisionMaker


TEST_AGENTS_FILE = "data/test_org_decision_zero_hour_approval.json"


def _fresh_maker() -> OrganizationDecisionMaker:
    if os.path.exists(TEST_AGENTS_FILE):
        os.remove(TEST_AGENTS_FILE)
    registry = AgentRegistry(data_file=TEST_AGENTS_FILE)
    registry.register(AgentProfile(
        agent_id="test_ceo",
        name="Test CEO",
        agent_type="LeaderAgent",
        department="leadership",
        expertise_areas=["strategy"],
        skill_level=5,
        capabilities=["approve_decisions"],
        constraints=[],
    ))
    return OrganizationDecisionMaker("test_ceo", registry=registry)


def _decision(recommended_deadline):
    return DecisionResult(
        decision="execute",
        assigned_agent_id="eng_lead",
        reasoning="test decision",
        confidence=0.9,
        approval_required=True,
        recommended_deadline=recommended_deadline,
    )


def test_zero_hour_decision_approved_against_tiny_budget():
    """The exact live false negative: a 0.0h decision must cost $0, not
    the $500 mock fallback, so it clears even a $10 budget_available."""
    maker = _fresh_maker()
    assert maker.approve_decision(_decision(0.0), budget_available=10.0)


def test_missing_estimate_still_uses_mock_fallback():
    """A genuinely-unset estimate (None) must still fall back to the $500
    mock cost - this fix narrows the falsy check, it doesn't remove the
    fallback. $10 is nowhere near enough for it, so it must be refused."""
    maker = _fresh_maker()
    assert not maker.approve_decision(_decision(None), budget_available=10.0)
    assert maker.approve_decision(_decision(None), budget_available=500.0)


def test_normal_nonzero_estimate_unaffected():
    """A real, truthy hour estimate must price through exactly as before:
    2.0h * $100/h = $200, refused under $200, approved at or above it."""
    maker = _fresh_maker()
    assert not maker.approve_decision(_decision(2.0), budget_available=199.0)
    assert maker.approve_decision(_decision(2.0), budget_available=200.0)


if __name__ == "__main__":
    test_zero_hour_decision_approved_against_tiny_budget()
    print("PASS: a 0-hour approval-required decision is priced at $0, not the $500 mock fallback")
    test_missing_estimate_still_uses_mock_fallback()
    print("PASS: a genuinely-unset estimate (None) still falls back to the $500 mock cost")
    test_normal_nonzero_estimate_unaffected()
    print("PASS: a normal nonzero hour estimate prices and gates exactly as before")

    if os.path.exists(TEST_AGENTS_FILE):
        os.remove(TEST_AGENTS_FILE)
    print("\nAll tests passed.")
