"""
Tools - what an agent can actually DO, as opposed to describe.

Every agent in this system has been a single stateless completion: one
prompt in, one block of prose out, nothing in the world touched. This is
the read-only half of giving agents hands - tools an agent can call
mid-reasoning to look up real system state ("what is this department's
budget?", "what's already queued?") instead of inventing an answer and
being scored 4.0 for it either way.

READ-ONLY IS ENFORCED HERE, NOT LEFT TO CONVENTION. ToolRegistry refuses
to register anything declaring mutates=True unless explicitly constructed
with allow_mutating=True. The blast radius of a bug in the loop driving
these tools is therefore exactly zero: an agent can be wrong, but it
cannot be destructive. Write tools arrive only once they route through
the approval/escalation machinery that already exists in
agent_decisions.py and budgets.py - that machinery currently gates
imaginary spend, and side effects are the hazard it should have been
gating all along.

DELIBERATELY ABSENT: a generic read_file tool. "Read-only" is not the
same as "safe" - an agent that can read any path can read .env, and the
contents would land in an LLM prompt and then be persisted verbatim into
tasks.json. These tools read this system's own business state and
nothing else.
"""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from budgets import budget_manager as _default_budget_manager, capacity_manager as _default_capacity_manager
from departments import DepartmentManager

# An agent asking for "every task ever" would blow out the prompt (and the
# bill) on a system that has been running a while. Tools that list things
# cap what they return and say so in the payload, rather than silently
# truncating and letting the model reason over a partial list it thinks is
# complete.
MAX_LISTED_TASKS = 25

# The real status values main_v2.py's _task_status_for_result() and
# submit_task() ever write into tasks.json. list_tasks()'s own tool
# description used to name only three of these four ("queued",
# "completed", "escalated") - "failed" worked as a filter but a model
# reading the description would never know to ask for it. Defined once
# here so the description and the unrecognized-status disclosure below
# can't drift apart from each other again.
KNOWN_TASK_STATUSES = ("queued", "completed", "escalated", "failed")


@dataclass
class Tool:
    """One callable capability offered to an agent.

    `parameters` is a JSON Schema object, the format every provider's
    tool API is a thin re-skin of - llm_provider translates it per
    provider rather than each tool knowing about any of them.
    """
    name: str
    description: str
    parameters: Dict[str, Any]
    handler: Callable[..., Any]
    mutates: bool = False


@dataclass
class ToolResult:
    """Outcome of one tool invocation.

    Never raises out of execute(): a model WILL hallucinate tool names and
    malformed arguments, so those are ordinary control flow, not
    exceptions. The loop feeds `content` back to the model either way -
    an error the model can read and correct is worth far more than a
    traceback that kills the run.
    """
    ok: bool
    content: str
    error: Optional[str] = None


class ToolRegistry:
    """Holds the tools an agent may call, and dispatches calls to them."""

    def __init__(self, allow_mutating: bool = False):
        self._tools: Dict[str, Tool] = {}
        self.allow_mutating = allow_mutating

    def register(self, tool: Tool) -> None:
        if tool.mutates and not self.allow_mutating:
            raise ValueError(
                f"Tool '{tool.name}' declares mutates=True but this registry is "
                f"read-only. Side-effecting tools must route through the approval "
                f"machinery before being registered."
            )
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def names(self) -> List[str]:
        return sorted(self._tools)

    def schemas(self) -> List[Dict[str, Any]]:
        """Provider-neutral tool declarations, sorted for stable prompts.

        Stable ordering matters beyond tidiness: it keeps the prompt
        prefix identical between calls, which is what makes provider-side
        prompt caching actually hit.
        """
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.parameters,
            }
            for tool in (self._tools[n] for n in self.names())
        ]

    def execute(self, name: str, arguments: Dict[str, Any]) -> ToolResult:
        """Run one tool call. Returns a ToolResult for every outcome,
        including unknown tools and bad arguments - see ToolResult."""
        tool = self._tools.get(name)
        if not tool:
            return ToolResult(
                ok=False,
                content=f"No such tool: '{name}'. Available tools: {', '.join(self.names())}",
                error="unknown_tool",
            )

        if tool.mutates and not self.allow_mutating:
            # Belt and braces: register() already refuses these, but a tool
            # mutated after registration must not slip through silently.
            return ToolResult(
                ok=False,
                content=f"Tool '{name}' is not permitted: this registry is read-only.",
                error="mutating_tool_blocked",
            )

        if not isinstance(arguments, dict):
            return ToolResult(
                ok=False,
                content=f"Arguments for '{name}' must be an object, got {type(arguments).__name__}.",
                error="bad_arguments",
            )

        missing = [key for key in tool.parameters.get("required", []) if key not in arguments]
        if missing:
            return ToolResult(
                ok=False,
                content=f"Missing required argument(s) for '{name}': {', '.join(missing)}.",
                error="missing_arguments",
            )

        unexpected = [key for key in arguments if key not in tool.parameters.get("properties", {})]
        if unexpected:
            return ToolResult(
                ok=False,
                content=(f"Unexpected argument(s) for '{name}': {', '.join(unexpected)}. "
                         f"Accepted: {', '.join(tool.parameters.get('properties', {})) or 'none'}."),
                error="unexpected_arguments",
            )

        try:
            result = tool.handler(**arguments)
        except Exception as exc:  # noqa: BLE001 - a tool failing is data for the model, not a crash
            return ToolResult(
                ok=False,
                content=f"Tool '{name}' failed: {type(exc).__name__}: {exc}",
                error="handler_error",
            )

        if not isinstance(result, str):
            result = json.dumps(result, indent=2, default=str)
        return ToolResult(ok=True, content=result)


def build_delegation_tool(own_department: str) -> Tool:
    """A tool letting an agent hand its current task to another department's
    head, as an explicit mid-reasoning decision rather than one only ever
    inferred upstream by the decision engine's can_execute()/should_execute()
    checks (agent_decisions.py) before any tool loop even starts.

    This tool cannot itself move a task anywhere - it has no reference to
    the delegation machinery in task_executor_v2.py at all. Calling it only
    returns a confirmation payload; DepartmentHeadAgent._run_locked() is
    what notices a successful call afterward and converts it into the same
    _DelegationRequest the decision engine already produces, which then
    runs through the SAME cycle/depth/self-delegation guards
    (task_executor_v2._dispatch_delegation) as every other delegation. That
    split is deliberate: a tool running inside the agent loop executes
    while this department head's own lock is held (see DepartmentHeadAgent's
    docstring on why delegation dispatch happens only after the lock is
    released), so a handler that called another agent directly here would
    reintroduce the exact lock-ordering deadlock checkpoint 35 fixed for
    the decision engine's path.

    Two guards are enforced right here anyway, before the request ever
    reaches _dispatch_delegation, so a model gets an immediately correctable
    error rather than a silent "declined, executed here instead" much later:
    an unknown department name, and delegating to your own department.
    """
    valid_departments = set(DepartmentManager.get_departments())

    def delegate_to(department: str, reason: str) -> Dict[str, Any]:
        if department not in valid_departments:
            raise ValueError(
                f"Unknown department '{department}'. Valid departments: "
                f"{', '.join(sorted(valid_departments))}."
            )
        if department == own_department:
            raise ValueError(
                f"Cannot delegate to your own department ('{own_department}') - "
                "just do the work yourself."
            )
        return {
            "requested_delegate_department": department,
            "reason": reason,
            "note": ("Delegation requested, not guaranteed: the hand-off can "
                     "still be declined if it would form a delegation cycle, "
                     "exceed the delegation depth limit, or fail to resolve to "
                     "a runnable agent - in which case this department executes "
                     "the task itself instead, and the result will say so."),
        }

    return Tool(
        name="delegate_to",
        description=(
            "Hand this task to another department's head instead of doing it "
            "yourself. Use this only when another department is the right "
            "OWNER of the work - not merely less busy or more convenient. "
            "Calling this ends your work on this task: any analysis you give "
            "afterward is discarded in favor of the hand-off."
        ),
        parameters={
            "type": "object",
            "properties": {
                "department": {
                    "type": "string",
                    "description": "Department to delegate to, e.g. 'engineering' or 'design'.",
                },
                "reason": {
                    "type": "string",
                    "description": "Why that department, not you, should own this work.",
                },
            },
            "required": ["department", "reason"],
        },
        handler=delegate_to,
    )


def build_readonly_registry(budgets=None, capacity=None,
                             tasks_file: str = "data/tasks.json") -> ToolRegistry:
    """The default read-only toolset: this system's own business state.

    Dependencies are injectable for the same reason everything else in
    this codebase is - so a test can hand in isolated managers instead of
    touching the shared data/ files.
    """
    budgets = budgets or _default_budget_manager
    capacity = capacity or _default_capacity_manager
    tasks_path = Path(tasks_file)

    def get_department_budget(department: str) -> Dict[str, Any]:
        budget = budgets.get_budget(department)
        if not budget:
            return {"department": department, "allocated": None,
                    "note": "No budget has been allocated for this department yet."}
        payload = {
            "department": department,
            "allocated": budget.allocated,
            "spent": budget.spent,
            "reserved": budget.reserved_total(),
            "available": budget.available(),
            "utilization_pct": round(budget.utilization_pct() * 100, 1),
        }
        if budget.unrecognized_department:
            # The `budget is None` branch above only catches a department
            # that has NEVER had a task run against it. Once one has -
            # main_v2.submit_task() accepts an unrecognized --dept/API
            # department on purpose (create_department() means an
            # unrecognized name can be legitimate) - task_executor_v2.py's
            # ensure_allocated() call persists a real-looking $10,000/mo
            # DepartmentBudget for that exact string, and every reading
            # after that first task looked identical to a real department's:
            # confirmed live, `get_department_budget("mktng_ops")` returned
            # `ok=True` with a fully-populated, confident payload and no
            # note at all. DepartmentBudget.unrecognized_department (set
            # once, at that first ensure_allocated() call - see its own
            # field comment) is the one signal that survives into this read,
            # since the numbers themselves can't: a real department can
            # legitimately also be allocated exactly $10,000.
            payload["note"] = (
                "This budget was auto-created with a flat $10,000/mo fallback "
                "allocation because the department name wasn't recognized at "
                "the time a task first ran against it - it may be a typo or a "
                "hallucinated name rather than real configuration, unless it "
                "was deliberately added with create_department(). Use "
                "list_departments to see the real department names before "
                "treating these numbers as real configured budget."
            )
        return payload

    def get_department_capacity(department: str) -> Dict[str, Any]:
        snapshot = capacity.snapshot(department)
        payload = {
            "department": department,
            "agent_count": snapshot.agent_count,
            "total_capacity": snapshot.total_capacity,
            "current_workload": snapshot.current_workload,
            "slack": snapshot.slack(),
            "utilization_pct": round(snapshot.utilization_pct() * 100, 1),
        }
        if snapshot.agent_count == 0:
            # CapacityManager.snapshot() has no concept of "unknown department" -
            # it just sums over whatever agents happen to have this string in
            # their profile.department, so a typo'd or hallucinated name comes
            # back with the exact same all-zero shape as a real, legitimately
            # unstaffed department: 0 capacity, 0 workload, slack 0, 0.0%
            # utilization. get_department_budget already discloses this same
            # situation via its "note" field (see below); this tool had no
            # equivalent signal at all, so a model reading a confident-looking
            # zero snapshot had no way to tell "this department doesn't exist"
            # from "this department exists and is simply idle" - the same
            # fabricated-confidence shape this project's agent-facing tools
            # exist to avoid (see module docstring).
            payload["note"] = (
                "No agents are registered under this department name. This may "
                "mean the name is misspelled or doesn't exist, or that a real "
                "department simply has no staff yet - use list_departments to "
                "see the real department names before treating this as 'zero "
                "capacity used'."
            )
        return payload

    def list_departments() -> Dict[str, Any]:
        return {"departments": DepartmentManager.get_departments()}

    def list_tasks(status: Optional[str] = None) -> Dict[str, Any]:
        if not tasks_path.exists():
            return {"tasks": [], "note": "No tasks have been submitted yet."}
        try:
            all_tasks = json.loads(tasks_path.read_text())
        except (json.JSONDecodeError, OSError) as exc:
            return {"tasks": [], "error": f"Could not read task history: {exc}"}

        notes = []
        if status:
            all_tasks = [t for t in all_tasks if t.get("status") == status]
            if status not in KNOWN_TASK_STATUSES:
                # A typo'd or hallucinated status (e.g. "Queued", "archived")
                # filters to the exact same zero-matches shape as a real
                # status that simply has no tasks right now - the same
                # fabricated-confidence gap checkpoint 117 closed one
                # function over in get_department_capacity(). Disclose it
                # rather than let a model read "0 results" as "there is
                # nothing in this state" when it may just be the filter
                # that's wrong.
                notes.append(
                    f"'{status}' is not a recognized task status - expected one "
                    f"of {', '.join(KNOWN_TASK_STATUSES)}. The 0 results below "
                    "may just mean the filter doesn't match anything real."
                )

        shown = all_tasks[-MAX_LISTED_TASKS:]
        payload = {
            "total_matching": len(all_tasks),
            "showing": len(shown),
            "tasks": [
                {
                    "id": t.get("id"),
                    "description": t.get("description"),
                    "department": t.get("department"),
                    "status": t.get("status"),
                    "estimated_hours": t.get("estimated_hours"),
                }
                for t in shown
            ],
        }
        if len(all_tasks) > len(shown):
            notes.append(f"Showing only the {len(shown)} most recent of "
                         f"{len(all_tasks)} matching tasks.")
        if notes:
            payload["note"] = " ".join(notes)
        return payload

    registry = ToolRegistry(allow_mutating=False)

    registry.register(Tool(
        name="get_department_budget",
        description=("Look up a department's real budget: allocated, spent, reserved, "
                     "available, and utilization percentage. Use this before committing "
                     "to work rather than assuming what a department can afford."),
        parameters={
            "type": "object",
            "properties": {
                "department": {
                    "type": "string",
                    "description": "Department name, e.g. 'engineering' or 'design'.",
                },
            },
            "required": ["department"],
        },
        handler=get_department_budget,
    ))

    registry.register(Tool(
        name="get_department_capacity",
        description=("Look up a department's real staffing capacity: how many agents it "
                     "has, how many concurrent task slots exist, how many are in use, and "
                     "how much slack remains."),
        parameters={
            "type": "object",
            "properties": {
                "department": {
                    "type": "string",
                    "description": "Department name, e.g. 'engineering' or 'design'.",
                },
            },
            "required": ["department"],
        },
        handler=get_department_capacity,
    ))

    registry.register(Tool(
        name="list_departments",
        description="List every department this organization currently has.",
        parameters={"type": "object", "properties": {}},
        handler=list_departments,
    ))

    registry.register(Tool(
        name="list_tasks",
        description=(f"List submitted tasks, most recent {MAX_LISTED_TASKS} shown, "
                     f"optionally filtered by status ({', '.join(KNOWN_TASK_STATUSES)})."),
        parameters={
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "description": f"Optional status filter: one of {', '.join(KNOWN_TASK_STATUSES)}.",
                },
            },
        },
        handler=list_tasks,
    ))

    return registry
