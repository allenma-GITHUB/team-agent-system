#!/usr/bin/env python3
"""
get_department_capacity() had no way to tell a model "this department
doesn't exist" from "this department exists and is simply unstaffed".

CapacityManager.snapshot() sums over whatever agents happen to carry a
given string in profile.department - it has no concept of a department
registry, so a typo'd or fully hallucinated name ("Engineering" instead
of "engineering", or a name that was never real at all) comes back with
the exact same all-zero shape (agent_count=0, total_capacity=0,
current_workload=0, slack=0, utilization_pct=0.0) as a real department
that is legitimately idle.

get_department_budget already discloses the analogous situation via a
"note" field ("No budget has been allocated for this department yet").
get_department_capacity had no equivalent signal at all - confirmed live
before touching anything: a hallucinated department name produced a
confident-looking, fully-populated JSON payload a model has no reason to
distrust.

Fix: tools.py's get_department_capacity now adds a "note" whenever
agent_count is 0, same honest-disclosure style as the budget tool and
list_tasks's truncation/absent-file notes elsewhere in this same file.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json

from agent_state import AgentProfile, AgentRegistry
from budgets import BudgetManager, CapacityManager
from tools import build_readonly_registry


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def _isolated_registry():
    """One real, staffed department ("qa_tools_eng") plus the untouched
    production tool wiring - mirrors test_tools.py's own isolation
    pattern so this file never touches data/*.json."""
    budgets = BudgetManager(data_file="data/test_capnote_budgets.json")
    budgets.allocate("qa_tools_eng", 10000)

    agents = AgentRegistry(data_file="data/test_capnote_agents.json")
    agents.register(AgentProfile(
        agent_id="qa_tools_agent", name="QA Tools Agent", agent_type="ManagerAgent",
        department="qa_tools_eng", expertise_areas=["ops"], skill_level=3,
        capabilities=[], constraints=[], max_concurrent_tasks=4,
    ))
    agents.get("qa_tools_agent").current_workload = 1

    return build_readonly_registry(
        budgets=budgets, capacity=CapacityManager(registry=agents),
        tasks_file="data/test_capnote_tasks.json",
    )


def test_hallucinated_department_gets_the_honest_note():
    print_section("1. A Hallucinated Department Name Gets A Disclosure Note")

    registry = _isolated_registry()

    for bad in ("Qa_Tools_Eng", "qa_tools_enginnering", "totally_made_up_dept"):
        payload = json.loads(registry.execute(
            "get_department_capacity", {"department": bad}).content)
        print(f"  {bad!r}: agent_count={payload['agent_count']} note={'note' in payload}")

        assert payload["agent_count"] == 0
        assert payload["utilization_pct"] == 0.0
        assert "note" in payload, f"no disclosure for hallucinated department {bad!r}"
        assert "misspelled" in payload["note"] or "doesn't exist" in payload["note"]


def test_a_real_staffed_department_gets_no_spurious_note():
    """Regression guard: the fix must not contaminate a real, non-empty
    reading with a note that would make a model needlessly distrust it."""
    print_section("2. A Real, Staffed Department Reads Clean - No Note")

    registry = _isolated_registry()
    payload = json.loads(registry.execute(
        "get_department_capacity", {"department": "qa_tools_eng"}).content)
    print(f"  qa_tools_eng: {payload}")

    assert payload["agent_count"] == 1
    assert payload["total_capacity"] == 4
    assert payload["current_workload"] == 1
    assert payload["utilization_pct"] == 25.0
    assert "note" not in payload


def test_a_real_but_genuinely_unstaffed_department_still_gets_the_note():
    """The note is honest, not an error: a real department with zero
    agents registered looks identical to a typo at the capacity-manager
    level, and the tool cannot and should not pretend otherwise."""
    print_section("3. A Real But Unstaffed Department Also Gets The Note")

    registry = _isolated_registry()
    payload = json.loads(registry.execute(
        "get_department_capacity", {"department": "finance"}).content)
    print(f"  finance (0 agents registered in this isolated registry): {payload}")

    assert payload["agent_count"] == 0
    assert "note" in payload


def test_budget_tool_unaffected_by_this_change():
    """get_department_budget already had its own honest-disclosure note
    before this fix; confirm it is untouched."""
    print_section("4. get_department_budget Behavior Is Unchanged")

    registry = _isolated_registry()

    known = json.loads(registry.execute(
        "get_department_budget", {"department": "qa_tools_eng"}).content)
    print(f"  qa_tools_eng: {known}")
    assert known["allocated"] == 10000
    assert "note" not in known

    unknown = json.loads(registry.execute(
        "get_department_budget", {"department": "totally_made_up_dept"}).content)
    print(f"  totally_made_up_dept: {unknown}")
    assert unknown["allocated"] is None
    assert "note" in unknown


if __name__ == "__main__":
    for _ in range(2):  # run twice back-to-back: no hidden cross-run state
        test_hallucinated_department_gets_the_honest_note()
        test_a_real_staffed_department_gets_no_spurious_note()
        test_a_real_but_genuinely_unstaffed_department_still_gets_the_note()
        test_budget_tool_unaffected_by_this_change()

    print("\n✅ All capacity-tool unknown-department-note tests passed!\n")
