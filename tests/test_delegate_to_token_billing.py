#!/usr/bin/env python3
"""
Regression test: a mid-reasoning delegate_to tool call now bills the
delegator's department for the real tokens that reasoning actually spent,
instead of the cost vanishing entirely.

Carried forward across checkpoints 129 and 130's own Next Steps, never
picked up until now: task_executor_v2.py's _run_locked() runs
run_agent_loop() (a real LLM call, real tokens), then - if the model's
last successful tool call was delegate_to - returns a _DelegationRequest
immediately, well before the mock_cost = tokens_used * 0.00001 /
request_expense(category="llm_tokens", ...) charge further down the same
method. Confirmed live before this fix: a provider that spent 4,005
tokens reasoning before calling delegate_to left the delegator's
(support's) expense_breakdown()["llm_tokens"] at 0.0 - only the labor
charge (already correct, already charged before the LLM call ran) showed
up, while the real token spend was computed nowhere this path reached and
discarded. test_token_budget_charge.py already pins the normal
completed/escalated paths' token billing; this file is the delegate_to
path's own regression test, not a duplicate of that one.

Fixed by extracting the shared charge-and-emit logic
(task_executor_v2.py's new DepartmentHeadAgent._charge_token_cost()) and
calling it from the delegate_to early-return branch too, using the same
run.tokens_estimate/run.provider the normal path reads a few lines later -
so the delegator pays for exactly the tokens its own LLM call spent,
whether that call ends in a finished answer, an iteration-exhaustion
escalation, or (this case) a request to hand the task to someone else.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent_state import AgentProfile, AgentRegistry, PerformanceMetrics
from budgets import BudgetManager, CapacityManager
from performance import PerformanceAnalytics
from task_executor_v2 import DepartmentHeadAgent, TaskExecutor


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


class DelegatesOnFirstTurnProvider:
    """Spends a known, fixed token count reasoning, then calls delegate_to.
    If the tool loop keeps running after that (it does - delegate_to is
    executed like any other tool, and the "treat this as a hand-off"
    decision is made only after run_agent_loop returns), the second turn
    answers instead of delegating again, so tokens_estimate is exactly
    `first_turn_tokens + second_turn_tokens` - fully predictable."""

    def __init__(self, department, first_turn_tokens=4000, second_turn_tokens=5,
                reason="not mine"):
        self.department = department
        self.first_turn_tokens = first_turn_tokens
        self.second_turn_tokens = second_turn_tokens
        self.reason = reason
        self.turns = 0

    def supports_tools(self, task_type="general"):
        return True

    def generate_with_tools(self, messages, tool_schemas, task_type="general"):
        self.turns += 1
        if self.turns == 1:
            return {
                "content": "", "tool_calls": [
                    {"id": "c1", "name": "delegate_to",
                     "arguments": {"department": self.department, "reason": self.reason}}],
                "provider": "fake", "model": "FakeModel",
                "tokens_estimate": self.first_turn_tokens,
            }
        return {
            "content": "I did the work myself after all.", "tool_calls": [],
            "provider": "fake", "model": "FakeModel",
            "tokens_estimate": self.second_turn_tokens,
        }


class ScriptedProvider:
    """The delegate's own provider: answers immediately, no tools."""

    def __init__(self, tokens=5):
        self.tokens = tokens

    def supports_tools(self, task_type="general"):
        return True

    def generate_with_tools(self, messages, tool_schemas, task_type="general"):
        return {"content": "Handled.", "tool_calls": [],
                "provider": "fake", "model": "FakeModel", "tokens_estimate": self.tokens}


def _profile(agent_id, department):
    return AgentProfile(
        agent_id=agent_id, name=agent_id.replace("_", " ").title(),
        agent_type="ManagerAgent", department=department,
        expertise_areas=[department], skill_level=4,
        capabilities=["execution"], constraints=[], max_concurrent_tasks=3,
    )


def _executor(departments, providers, suffix):
    # BudgetManager persists its expense_log to disk and reloads the full
    # history on construction - allocate() resets a budget's own `spent`
    # but not that log, so a stale file from an earlier run (this file's
    # own back-to-back loop included) would silently double the exact
    # amounts this test asserts on. Start every call from a clean slate,
    # the same isolation this project's other budget-exercising tests get
    # for free by using a fresh suffix per test; this one reuses suffixes
    # across the back-to-back loop, so it has to clear them itself.
    for name in ("agents", "budgets", "metrics"):
        path = f"data/test_dttb_{name}_{suffix}.json"
        if os.path.exists(path):
            os.remove(path)

    registry = AgentRegistry(data_file=f"data/test_dttb_agents_{suffix}.json")
    for department in departments:
        state = registry.register(_profile(f"{department}_head", department))
        state.current_workload = 0
        state.learned_preferences = {}
        # register() returns an existing state if a prior run left one on
        # disk and metrics accumulate across runs - reset so this test's
        # absolute assertions hold regardless of history.
        state.metrics = PerformanceMetrics()

    budgets = BudgetManager(data_file=f"data/test_dttb_budgets_{suffix}.json")
    for department in departments:
        budgets.allocate(department, 100000)

    class _Provider:
        def supports_tools(self, task_type="general"):
            return providers[task_type].supports_tools(task_type)

        def generate_with_tools(self, messages, tool_schemas, task_type="general"):
            return providers[task_type].generate_with_tools(messages, tool_schemas, task_type)

    executor = TaskExecutor(
        _Provider(), agent_state_registry=registry, budget_manager=budgets,
        capacity_manager=CapacityManager(registry=registry),
        analytics=PerformanceAnalytics(data_file=f"data/test_dttb_metrics_{suffix}.json"),
    )
    return executor, registry, budgets


def test_delegator_is_charged_for_the_tokens_it_actually_spent():
    print_section("1. delegate_to Bills The Delegator For Its Real Token Spend")

    delegator_provider = DelegatesOnFirstTurnProvider(
        "engineering", first_turn_tokens=4000, second_turn_tokens=5)
    executor, registry, budgets = _executor(
        ["support", "engineering"],
        providers={"support": delegator_provider, "engineering": ScriptedProvider(tokens=5)},
        suffix="a",
    )

    result = executor.get_agent_for_department("support").run(
        "Design a new architecture for the platform", 3.0)

    assert result["status"] == "completed"
    assert result["agent_id"] == "engineering_head", "the delegate must be the one that ran"
    assert result["delegated_from"] == "support_head"

    expected_tokens = 4000 + 5  # both turns of support's own LLM call
    expected_token_cost = expected_tokens * 0.00001

    breakdown = budgets.expense_breakdown(department="support")
    print(f"  support expense_breakdown : {breakdown}")
    print(f"  expected llm_tokens charge: {expected_token_cost}")
    assert breakdown.get("llm_tokens", 0.0) == expected_token_cost, (
        "the delegator's department must be charged for the tokens its own "
        "LLM call spent reasoning before it handed the task off - this is "
        "the exact charge that vanished before this fix")

    token_expenses = [e for e in budgets.expense_log
                      if e.department == "support" and e.category == "llm_tokens"]
    print(f"  support llm_tokens entries: {len(token_expenses)}")
    assert len(token_expenses) == 1
    assert token_expenses[0].agent_id == "support_head"

    support_budget = budgets.get_budget("support")
    labor_cost = [e.amount for e in budgets.expense_log
                  if e.department == "support" and e.category == "labor"][0]
    expected_spent = labor_cost + expected_token_cost
    print(f"  support budget.spent      : {support_budget.spent} (expected {expected_spent})")
    assert support_budget.spent == expected_spent

    # The delegate's own, separately-billed spend is untouched by this fix
    # and must not be conflated with the delegator's.
    engineering_tokens = budgets.expense_breakdown(department="engineering").get("llm_tokens", 0.0)
    print(f"  engineering llm_tokens charge: {engineering_tokens} (expected {5 * 0.00001})")
    assert engineering_tokens == 5 * 0.00001


def test_zero_token_delegation_logs_no_noise_expense():
    """A delegate_to call that cost 0 tokens (no real LLM, or a provider
    that reported none) must not log a $0.00 llm_tokens expense - the same
    "skip, don't log a zero" rule the normal path already follows."""
    print_section("2. A Zero-Token delegate_to Call Logs No llm_tokens Expense")

    delegator_provider = DelegatesOnFirstTurnProvider(
        "engineering", first_turn_tokens=0, second_turn_tokens=0)
    executor, registry, budgets = _executor(
        ["support", "engineering"],
        providers={"support": delegator_provider, "engineering": ScriptedProvider(tokens=0)},
        suffix="b",
    )

    result = executor.get_agent_for_department("support").run("A free task", 1.0)

    assert result["status"] == "completed"
    token_expenses = [e for e in budgets.expense_log
                      if e.department == "support" and e.category == "llm_tokens"]
    print(f"  support llm_tokens entries: {len(token_expenses)} (expected 0)")
    assert token_expenses == []


if __name__ == "__main__":
    for _ in range(2):  # run twice back-to-back: state is reset explicitly above
        test_delegator_is_charged_for_the_tokens_it_actually_spent()
        test_zero_token_delegation_logs_no_noise_expense()

    print("\n✅ All delegate_to token billing tests passed!\n")
