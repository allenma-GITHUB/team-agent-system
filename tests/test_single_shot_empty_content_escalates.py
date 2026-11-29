#!/usr/bin/env python3
"""
A non-tool-capable provider (gemini/groq/nvidia, via task_executor_v2's
single-shot branch) that returns SUCCESSFULLY - no exception - but with
genuinely empty content (safety filtering, an empty completion body) must
never be reported as a completed, approved task with the best possible
quality score.

Pre-fix, `analysis = result.get("content", analysis)` looked like it fell
back to the mock placeholder analysis when content was missing, but every
real generate() return (mock included) always carries a "content" key, so
that fallback never actually fired. A genuinely empty string silently became
`analysis` verbatim, and `quality_score = 4.0` was then hardcoded two lines
below regardless of whether any real content existed. Confirmed live before
this fix: DepartmentHeadAgent.run() against a stand-in provider returning
{"content": "", ...} (no exception) returned status="completed",
approved=True, quality_score=4.0, analysis="" - a blank, unreviewable answer
scored as the agent's best output. This is the exact sibling of the
run.final_content bug the tool-calling branch a few lines above it in
_run_locked() was already fixed for (see the comment there), just left open
on the non-tool-calling branch - and, before this file, untested.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent_state import AgentProfile, AgentRegistry, PerformanceMetrics
from budgets import BudgetManager, CapacityManager
from performance import PerformanceAnalytics
from task_executor_v2 import DepartmentHeadAgent


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


class SingleShotProvider:
    """Stands in for gemini/groq/nvidia's non-tool-calling generate() path -
    returns normally (no exception), the way a provider that technically
    succeeded but produced no usable completion would."""

    def __init__(self, content):
        self.content = content
        self.calls = 0

    def supports_tools(self, task_type="general"):
        return False

    def generate(self, prompt, task_type="general"):
        self.calls += 1
        return {
            "content": self.content,
            "provider": "gemini",
            "model": "Gemini 2.0 Flash",
            "tokens_estimate": 42,
        }


def _agent(provider, suffix, department="engineering"):
    registry = AgentRegistry(data_file=f"data/test_ssec_agents_{suffix}.json")
    state = registry.register(AgentProfile(
        agent_id=f"{department}_head", name=f"{department.title()} Head",
        agent_type="ManagerAgent", department=department,
        expertise_areas=[department], skill_level=4,
        capabilities=["execution"], constraints=[], max_concurrent_tasks=3,
    ))
    state.current_workload = 0
    state.learned_preferences = {}
    # register() returns an existing state if a prior run left one on disk;
    # metrics accumulate, so reset them to keep absolute assertions stable.
    state.metrics = PerformanceMetrics()

    budgets = BudgetManager(data_file=f"data/test_ssec_budgets_{suffix}.json")
    budgets.allocate(department, 100000)

    agent = DepartmentHeadAgent(
        department, llm_provider=provider,
        agent_state_registry=registry, budget_manager=budgets,
        capacity_manager=CapacityManager(registry=registry),
        analytics=PerformanceAnalytics(data_file=f"data/test_ssec_metrics_{suffix}.json"),
    )
    return agent, registry, budgets


def test_empty_string_content_is_escalated_not_completed():
    print_section("1. Empty-String Content Escalates, Never 'Completed'")

    provider = SingleShotProvider("")
    agent, registry, budgets = _agent(provider, "empty")

    result = agent.run("Plan something", 1.0)

    print(f"  status        : {result['status']}")
    print(f"  approved       : {result['approved']}")
    print(f"  quality_score  : {result['quality_score']}")
    print(f"  analysis       : {result['analysis']!r}")

    assert result["status"] == "escalated", "empty provider content is not a completed task"
    assert result["approved"] is False
    assert result["quality_score"] < 3.0, "a blank answer must not score as the agent's best output"
    # The generic mock placeholder must never stand in for real output that
    # was never produced - this is exactly what made the pre-fix behavior
    # misleading.
    assert "analyzed the task and produced a plan" not in result["analysis"]
    assert provider.calls == 1

    metrics = registry.get("engineering_head").metrics
    assert metrics.error_rate == 1.0, "must count against the agent, not inflate success"
    assert registry.get("engineering_head").current_workload == 0, "workload must still be released"

    spent = budgets.get_budget("engineering").spent
    print(f"  labor budget still charged: ${spent:,.2f}")
    assert spent > 0, "the attempt really consumed staff time and must not be refunded"


def test_none_content_is_escalated_not_completed():
    print_section("2. A Provider Returning No Content Key At All Also Escalates")

    # result.get("content") is None both when the key is missing and when
    # it is explicitly None - either way there is no real completion to show.
    provider = SingleShotProvider(None)
    agent, registry, _ = _agent(provider, "none")

    result = agent.run("Plan something", 1.0)

    print(f"  status   : {result['status']}")
    print(f"  analysis : {result['analysis']!r}")

    assert result["status"] == "escalated"
    assert result["approved"] is False
    assert provider.calls == 1
    assert registry.get("engineering_head").metrics.error_rate == 1.0


def test_real_content_still_completes_normally():
    print_section("3. Regression Guard: Real Content Still Completes")

    provider = SingleShotProvider("Real plan: ship the fix.")
    agent, registry, _ = _agent(provider, "real")

    result = agent.run("Plan something", 1.0)

    print(f"  status        : {result['status']}")
    print(f"  quality_score  : {result['quality_score']}")
    print(f"  analysis       : {result['analysis']!r}")

    assert result["status"] == "completed"
    assert result["approved"] is True
    assert result["quality_score"] == 4.0
    assert result["analysis"] == "Real plan: ship the fix."
    assert registry.get("engineering_head").metrics.error_rate == 0.0


if __name__ == "__main__":
    for _ in range(2):  # idempotent: state is reset explicitly in _agent()
        test_empty_string_content_is_escalated_not_completed()
        test_none_content_is_escalated_not_completed()
        test_real_content_still_completes_normally()

    print("\n✅ All single-shot empty-content escalation tests passed!\n")
