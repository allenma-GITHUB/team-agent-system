#!/usr/bin/env python3
"""
Checkpoint 131 billed a mid-reasoning delegate_to hand-off's real token
spend correctly but left it with no visible field on the final result
dict: _DelegationRequest never carried the charge forward, and
_dispatch_delegation()'s result-merging only ever folded in the
DELEGATE's own tokens_used/token_cost/etc. - never the DELEGATOR's. The
money was always accounted for (budgets.expense_breakdown() already shows
it - see test_delegate_to_token_billing.py); this file is the visibility
fix's own regression test, not a duplicate of that one.

Confirmed live before this fix: running a single delegate_to hand-off and
inspecting the returned result dict had no key anywhere on it that named
the delegator's own token spend or cost - a caller reading the result
could see the delegate's figures but had to go around to
budgets.expense_breakdown() to learn the delegator spent anything at all.

Fixed by giving _DelegationRequest the same tokens_used/token_cost/
token_cost_charged/token_budget_note/provider_used fields the normal
completed/escalated return dict already has (task_executor_v2.py), populated
only on the mid-reasoning delegate_to path (the should_execute()-driven
delegate path returns before any LLM call runs and has nothing to
report), and having _dispatch_delegation() fold each delegator's own entry
into a new result["delegator_token_costs"] list - a list, not a plain
setdefault key, specifically so a multi-hop chain where more than one
delegator spent real tokens before handing off doesn't silently lose all
but one of them the way delegated_from/delegation_chain's single-value
setdefault deliberately does for identity fields.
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
    """Spends a known, fixed token count reasoning, then calls delegate_to
    targeting `department`. The loop keeps running after a successful tool
    call (delegate_to is executed like any other tool), so a second turn
    always follows and must answer rather than delegate again - otherwise
    tokens_estimate would not be the fully predictable
    first_turn_tokens + second_turn_tokens this test relies on."""

    def __init__(self, department, first_turn_tokens, second_turn_tokens=0,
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
    """Answers immediately, no tools - stands in for whichever department
    actually ends up doing the work."""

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
    # BudgetManager/AgentRegistry/PerformanceAnalytics all reload persisted
    # history on construction - clear this test's own files first so a
    # stale run never leaks into these assertions (same discipline
    # test_delegate_to_token_billing.py already needs for the same reason).
    for name in ("agents", "budgets", "metrics"):
        path = f"data/test_dttcv_{name}_{suffix}.json"
        if os.path.exists(path):
            os.remove(path)

    registry = AgentRegistry(data_file=f"data/test_dttcv_agents_{suffix}.json")
    for department in departments:
        state = registry.register(_profile(f"{department}_head", department))
        state.current_workload = 0
        state.learned_preferences = {}
        state.metrics = PerformanceMetrics()

    budgets = BudgetManager(data_file=f"data/test_dttcv_budgets_{suffix}.json")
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
        analytics=PerformanceAnalytics(data_file=f"data/test_dttcv_metrics_{suffix}.json"),
    )
    return executor, registry, budgets


def test_single_hop_delegation_surfaces_the_delegators_own_spend():
    print_section("1. A Single delegate_to Hand-Off Surfaces The Delegator's Token Spend")

    executor, _, budgets = _executor(
        ["support", "engineering"],
        providers={"support": DelegatesOnFirstTurnProvider("engineering", 4000, 5),
                   "engineering": ScriptedProvider(tokens=7)},
        suffix="a",
    )

    result = executor.get_agent_for_department("support").run(
        "Design a new architecture for the platform", 3.0)

    costs = result.get("delegator_token_costs")
    print(f"  delegator_token_costs: {costs}")
    assert result["status"] == "completed"
    assert result["agent_id"] == "engineering_head"

    assert costs is not None, "the delegator's spend must be visible on the result"
    assert len(costs) == 1
    entry = costs[0]
    assert entry["agent_id"] == "support_head"
    assert entry["tokens_used"] == 4005  # 4000 reasoning + 5 answering after delegate_to
    assert entry["token_cost"] == 4005 * 0.00001
    assert entry["token_cost_charged"] is True
    assert entry["token_budget_note"] is None
    assert entry["provider"] == "fake"

    # The delegate's own top-level figures must stay the delegate's, not
    # get conflated with - or overwritten by - the delegator's entry above.
    assert result["tokens_used"] == 7
    assert result["token_cost"] == 7 * 0.00001

    # The money itself was already correctly charged before this fix
    # (test_delegate_to_token_billing.py pins that); this test is purely
    # about the same number also being visible on the result.
    assert budgets.expense_breakdown(department="support").get("llm_tokens", 0.0) == entry["token_cost"]


def test_multi_hop_chain_keeps_every_delegators_entry_in_chronological_order():
    """sales -> engineering -> design, BOTH hops driven by delegate_to, so
    two different departments each spend real tokens before handing off.
    A plain setdefault (the shape delegated_from/delegation_chain use)
    would let the outer frame's attempt no-op and silently drop one
    delegator's entry - this proves neither is lost, and that the list
    reads in the same outermost-first order delegation_chain already
    does, even though each entry is only known on the way back up the
    call stack (innermost first)."""
    print_section("2. A Two-Hop delegate_to Chain Keeps Both Delegators' Entries")

    executor, _, budgets = _executor(
        ["sales", "engineering", "design"],
        providers={
            "sales": DelegatesOnFirstTurnProvider("engineering", 1000, 10),
            "engineering": DelegatesOnFirstTurnProvider("design", 2000, 20),
            "design": ScriptedProvider(tokens=9),
        },
        suffix="b",
    )

    result = executor.get_agent_for_department("sales").run("Ship a new product surface", 2.0)

    print(f"  status            : {result.get('status')}")
    print(f"  executed by       : {result.get('agent_id')}")
    print(f"  delegation_chain  : {result.get('delegation_chain')}")
    print(f"  delegator_token_costs: {result.get('delegator_token_costs')}")

    assert result["status"] == "completed"
    assert result["agent_id"] == "design_head"
    assert result["delegation_chain"] == ["sales_head", "engineering_head"]

    costs = result["delegator_token_costs"]
    assert len(costs) == 2, "both delegators' real spend must be visible, not just the innermost one"
    assert [entry["agent_id"] for entry in costs] == ["sales_head", "engineering_head"], (
        "outermost-first, matching delegation_chain's own order")

    sales_entry, engineering_entry = costs
    assert sales_entry["tokens_used"] == 1010  # 1000 + 10
    assert engineering_entry["tokens_used"] == 2020  # 2000 + 20

    # Each department's own charged expense matches its own entry - the two
    # delegators' spend never got summed together or cross-attributed.
    assert budgets.expense_breakdown(department="sales").get("llm_tokens", 0.0) == sales_entry["token_cost"]
    assert budgets.expense_breakdown(department="engineering").get("llm_tokens", 0.0) == engineering_entry["token_cost"]


def test_zero_token_hop_leaves_the_key_absent_not_an_empty_entry():
    """Mirrors the normal path's own "skip, don't log a noise zero" rule
    (test_delegate_to_token_billing.py's test 2): a delegate_to hop that
    spent no real tokens must not show up as a $0.00 entry either."""
    print_section("3. A Zero-Token delegate_to Hop Adds No Entry")

    executor, _, _ = _executor(
        ["support", "engineering"],
        providers={"support": DelegatesOnFirstTurnProvider("engineering", 0, 0),
                   "engineering": ScriptedProvider(tokens=0)},
        suffix="c",
    )

    result = executor.get_agent_for_department("support").run("A free task", 1.0)

    print(f"  delegator_token_costs: {result.get('delegator_token_costs')!r}")
    assert result["status"] == "completed"
    assert result.get("delegator_token_costs") is None, (
        "absence means never computed, the same convention every other "
        "optional field in this module follows - not an empty list")


if __name__ == "__main__":
    for _ in range(2):  # run twice back-to-back: state is reset explicitly above
        test_single_hop_delegation_surfaces_the_delegators_own_spend()
        test_multi_hop_chain_keeps_every_delegators_entry_in_chronological_order()
        test_zero_token_hop_leaves_the_key_absent_not_an_empty_entry()

    print("\n✅ All delegate_to token cost visibility tests passed!\n")
