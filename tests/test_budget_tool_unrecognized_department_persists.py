#!/usr/bin/env python3
"""
get_department_budget()'s existing "note" field only disclosed the case
where budgets.get_budget() returns None - a department that has NEVER had
a task run against it. It said nothing about a department that HAS: once a
single task runs with an explicit --dept/API department main_v2.submit_task()
doesn't recognize (accepted on purpose - create_department() means an
unrecognized name can be legitimate, and checkpoint 125 already discloses
this once, at submission time, via a print statement), task_executor_v2.py's
DepartmentHeadAgent.__init__() calls budget_manager.ensure_allocated() for
that exact string, persisting a real, fully-populated DepartmentBudget with
DepartmentManager.get_monthly_budget()'s flat $10,000/mo fallback.

Confirmed live before this fix, direct ToolRegistry.execute() call against a
BudgetManager that already had a $10,000 budget seeded for "mktng_ops" the
same way ensure_allocated() seeds one for any new department:

    registry.execute("get_department_budget", {"department": "mktng_ops"})
    -> ok=True {"department": "mktng_ops", "allocated": 10000, "spent": 0.0,
                "reserved": 0, "available": 10000.0, "utilization_pct": 0.0}

No "note" at all - indistinguishable from a real department's reading, even
though "mktng_ops" is not in DepartmentManager.get_departments(). The
existing get_department_budget()/"allocated is None" check cannot catch
this: by the time a model calls the tool, a budget object genuinely exists.
And the numbers can't be used to detect it either - a real department can
legitimately also be allocated exactly $10,000 (see
tests/test_tools.py's own "qa_tools_eng" fixture).

Fix: DepartmentBudget gained a `unrecognized_department` field, set once, at
creation, by allocate()/ensure_allocated() - never by the numbers, never by
re-deriving it from DepartmentManager.get_departments() at read time (which
would also flag every test's own synthetic department namespace, breaking
tests/test_capacity_tool_unknown_department_note.py's own
test_budget_tool_unaffected_by_this_change, which pins that a department
allocated directly via allocate() - "qa_tools_eng" - gets no note). The two
real call sites that create a budget for a name they didn't choose
(task_executor_v2.py's DepartmentHeadAgent.__init__, workflows.py's
get_next_step()) now pass unrecognized_department=(department not in
DepartmentManager.get_departments()) at the one moment they already know
the answer. tools.py's get_department_budget() reads that field back.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json

from agent_state import AgentProfile, AgentRegistry, PerformanceMetrics
from budgets import BudgetManager, CapacityManager
from departments import DepartmentManager
from performance import PerformanceAnalytics
from task_executor_v2 import DepartmentHeadAgent
from tools import build_readonly_registry


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


class OneShotNoToolProvider:
    """Never asks for a tool - just enough to let DepartmentHeadAgent.run()
    reach its budget charge, which is what actually calls ensure_allocated()
    via __init__ before run() is even invoked."""

    def supports_tools(self, task_type="general"):
        return False

    def generate(self, prompt, task_type="general"):
        return {"content": "done", "provider": "mock", "model": "MockLLM", "tokens_estimate": 5}


def _agent(department, suffix):
    registry = AgentRegistry(data_file=f"data/test_butp_agents_{suffix}.json")
    state = registry.register(AgentProfile(
        agent_id=f"{department}_head", name=f"{department.title()} Head",
        agent_type="ManagerAgent", department=department,
        expertise_areas=[department], skill_level=4,
        capabilities=["execution"], constraints=[], max_concurrent_tasks=3,
    ))
    state.current_workload = 0
    state.metrics = PerformanceMetrics()

    budgets = BudgetManager(data_file=f"data/test_butp_budgets_{suffix}.json")
    # Deliberately NOT pre-allocated - DepartmentHeadAgent.__init__'s own
    # ensure_allocated() call must be the one that creates it, same as the
    # real submit/process pipeline.
    agent = DepartmentHeadAgent(
        department, llm_provider=OneShotNoToolProvider(),
        agent_state_registry=registry, budget_manager=budgets,
        capacity_manager=CapacityManager(registry=registry),
        analytics=PerformanceAnalytics(data_file=f"data/test_butp_metrics_{suffix}.json"),
    )
    return agent, budgets


def test_unrecognized_department_budget_gets_the_note_after_a_real_run():
    """The actual production path: a DepartmentHeadAgent is constructed for
    a department name DepartmentManager doesn't recognize (exactly what
    task_executor_v2.py does for an explicit --dept/API department
    main_v2.submit_task() accepted), and get_department_budget() is called
    afterward - by a *different* registry/agent, the same way a later task's
    agent would look it up mid-reasoning."""
    print_section("1. A Department ensure_allocated() Had To Fabricate Gets The Note")

    department = "mktng_ops"
    assert department not in DepartmentManager.get_departments(), \
        "fixture assumption: this name must not be a real department"

    agent, budgets = _agent(department, "a")
    result = agent.run("Fix a thing", 1.0)
    print(f"  task status: {result['status']}")
    assert result["status"] == "completed"

    budget = budgets.get_budget(department)
    print(f"  unrecognized_department flag: {budget.unrecognized_department}")
    assert budget.unrecognized_department is True

    registry = build_readonly_registry(budgets=budgets, capacity=CapacityManager())
    payload = json.loads(registry.execute(
        "get_department_budget", {"department": department}).content)
    print(f"  get_department_budget({department!r}): {payload}")

    assert payload["allocated"] == 10000
    assert "note" in payload
    assert "not recognized" in payload["note"] or "wasn't recognized" in payload["note"]


def test_real_department_budget_gets_no_spurious_note_after_a_real_run():
    """Regression guard: the exact same real-pipeline construction, for a
    real department, must read exactly as clean as it always did."""
    print_section("2. A Real Department's Budget Is Unaffected")

    department = "engineering"
    assert department in DepartmentManager.get_departments()

    agent, budgets = _agent(department, "b")
    result = agent.run("Fix a real thing", 1.0)
    assert result["status"] == "completed"

    budget = budgets.get_budget(department)
    print(f"  unrecognized_department flag: {budget.unrecognized_department}")
    assert budget.unrecognized_department is False

    registry = build_readonly_registry(budgets=budgets, capacity=CapacityManager())
    payload = json.loads(registry.execute(
        "get_department_budget", {"department": department}).content)
    print(f"  get_department_budget({department!r}): {payload}")

    assert "note" not in payload
    assert payload["allocated"] == DepartmentManager.get_monthly_budget(department)


def test_synthetic_test_namespace_allocated_directly_still_gets_no_note():
    """Pins the exact design constraint that ruled out validating
    get_department_budget() against DepartmentManager.get_departments() at
    read time (see tests/test_capacity_tool_unknown_department_note.py's
    own equivalent pin): a department allocated directly via allocate(),
    the pattern every isolated test fixture in this suite uses
    ("qa_tools_eng" and friends), must never pick up this note just because
    its name happens not to be a real config.json department - the flag
    defaults to False and is only ever set True by the two call sites that
    explicitly pass it."""
    print_section("3. A Directly-Allocated Synthetic Department Is Unaffected")

    budgets = BudgetManager(data_file="data/test_butp_budgets_c.json")
    budgets.allocate("qa_tools_eng", 10000)

    registry = build_readonly_registry(budgets=budgets, capacity=CapacityManager())
    payload = json.loads(registry.execute(
        "get_department_budget", {"department": "qa_tools_eng"}).content)
    print(f"  get_department_budget('qa_tools_eng'): {payload}")

    assert payload["allocated"] == 10000
    assert "note" not in payload


def test_ensure_allocated_flag_is_sticky_from_first_creation():
    """ensure_allocated() only ever creates a budget once; a later call for
    the same department - whatever unrecognized_department it's given - must
    not retroactively flip the flag, since the whole point is "what did we
    know the moment this budget was actually created"."""
    print_section("4. The Flag Is Set Once, At Creation, Not Re-Derived Later")

    budgets = BudgetManager(data_file="data/test_butp_budgets_d.json")
    budgets.ensure_allocated("mystery_dept", 10000, unrecognized_department=True)
    assert budgets.get_budget("mystery_dept").unrecognized_department is True

    # A second ensure_allocated() call (e.g. a second task reaching the same
    # DepartmentHeadAgent constructor) passing False must NOT clear it - the
    # budget already exists, so this call is a no-op read.
    budgets.ensure_allocated("mystery_dept", 10000, unrecognized_department=False)
    assert budgets.get_budget("mystery_dept").unrecognized_department is True, \
        "an existing budget's flag must not be reset by a later ensure_allocated() call"


if __name__ == "__main__":
    for _ in range(2):  # run twice back-to-back: no hidden cross-run state
        test_unrecognized_department_budget_gets_the_note_after_a_real_run()
        test_real_department_budget_gets_no_spurious_note_after_a_real_run()
        test_synthetic_test_namespace_allocated_directly_still_gets_no_note()
        test_ensure_allocated_flag_is_sticky_from_first_creation()

    print("\n✅ All unrecognized-department budget-persistence tests passed!\n")
