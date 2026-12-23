#!/usr/bin/env python3
"""
Team Agent System v2 - Main CLI with Event Bus & Parallel Execution
"""
import sys
import os
import json
import time
import fcntl
import tempfile
import contextlib
from pathlib import Path
from datetime import datetime
from llm_provider import LLMProvider
from task_executor_v2 import TaskExecutor
from departments import DepartmentManager
from core import EventBus
from budgets import budget_manager, capacity_manager
from performance import analytics, _format_amount
from workflows import workflow_engine, create_feature_request_workflow, create_bug_fix_workflow
from strategy import strategic_planner
from visualization import render_bar
from tools import build_readonly_registry, KNOWN_TASK_STATUSES
from agent_loop import run_agent_loop, RESULT_PREVIEW_CHARS
from llm_provider import ToolsUnsupportedError, ToolCallFailedError

WORKFLOW_TEMPLATES = {
    "feature_request": create_feature_request_workflow,
    "bug_fix": create_bug_fix_workflow,
}

DATA_DIR = Path("data")
TASKS_FILE = DATA_DIR / "tasks.json"
TASKS_LOCK_FILE = DATA_DIR / "tasks.lock"
RESULTS_DIR = DATA_DIR / "results"


@contextlib.contextmanager
def _tasks_file_lock():
    """Serializes every read-modify-write-then-persist sequence against
    TASKS_FILE - across threads AND across separate OS processes.

    Unlike budgets.py/agent_state.py/performance.py/workflows.py (checkpoints
    113/114), which guard one shared in-memory manager instance with a
    threading.RLock, TASKS_FILE has no such owner: submit_task()/
    process_tasks() are plain module functions that any number of
    independent `main_v2.py` invocations - two CLI commands run at once, or
    a CLI command racing web_server.py's dashboard, which calls these same
    functions under its own in-process-only `_write_lock` - can call with no
    shared Python process, so a threading lock alone cannot close the gap
    between them. Confirmed live before this fix: 60 threads calling
    submit_task() concurrently with zero synchronization left only 4/60
    tasks on disk - most calls raised an uncaught
    `json.JSONDecodeError: Expecting value` reading TASKS_FILE mid-write by
    another thread (a torn/empty file, not a stale one), and the rest
    silently overwrote each other's work.

    fcntl.flock is POSIX-only. Acceptable here, unlike the stdlib-only rule
    being read as "must run on Windows": nothing in this repo (README,
    QUICKSTART, CLAUDE.md) claims Windows support, and this is standard
    library, not a third-party dependency - but it's a real, narrower
    platform assumption than the threading.RLock fixes above needed, so it's
    named here rather than left implicit.
    """
    DATA_DIR.mkdir(exist_ok=True)
    with open(TASKS_LOCK_FILE, "a+") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def _write_tasks_atomically(tasks: list):
    """Persists TASKS_FILE via write-to-temp-then-os.replace(), so a reader
    that takes no lock at all (list_tasks()/show_task()/show_status()/
    web_server.py's _tasks() - deliberately unlocked, see _tasks_file_lock()'s
    docstring for why that's safe only once writes are atomic) can never
    observe a truncated file mid-write, only the complete old content or the
    complete new content. os.replace() is an atomic rename on POSIX and on
    Windows alike. Without this, the direct `open(path, "w")` this project
    used before truncates the file the instant it opens, before json.dump()
    has written a single byte - exactly the window the live repro above hit.
    """
    fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".tasks.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(tasks, f, indent=2)
        os.replace(tmp_path, TASKS_FILE)
    except BaseException:
        os.unlink(tmp_path)
        raise


def _flag_value(flag: str):
    """sys.argv[index+1] for a CLI flag, bounds- and shape-checked - a
    trailing flag with no value, or one immediately followed by another
    flag, used to raise an uncaught IndexError and crash with a raw
    traceback instead of a clean usage message. Returns (value, ok)."""
    i = sys.argv.index(flag)
    if i + 1 >= len(sys.argv) or sys.argv[i + 1].startswith("--"):
        print(f"✗ {flag} requires a value")
        return None, False
    return sys.argv[i + 1], True


def init_system():
    """Initialize directories and files.

    Not wrapped in _tasks_file_lock(): two processes racing this
    check-then-create would at worst both write the identical literal "[]"
    - unlike submit_task()/process_tasks() below, there's no distinct
    "modify" step for a second writer to clobber, so this one is left
    unlocked deliberately, not by oversight.
    """
    DATA_DIR.mkdir(exist_ok=True)
    RESULTS_DIR.mkdir(exist_ok=True)

    if not TASKS_FILE.exists():
        TASKS_FILE.write_text(json.dumps([], indent=2))


def submit_task(description: str, department=None, estimated_hours: float = None):
    """Submit a new task."""
    if estimated_hours is not None and estimated_hours < 0:
        # A negative estimate would flow into cost = estimated_hours * rate
        # downstream (task_executor_v2.py), and a negative "expense" reduces
        # a department's recorded spend instead of increasing it - silently
        # manufacturing budget out of thin air rather than raising an error.
        print(f"✗ estimated_hours must be >= 0, got {estimated_hours}")
        return None

    init_system()

    if department:
        # An explicit --dept/API department bypasses route_task() (which
        # only ever returns a name out of DepartmentManager.get_departments())
        # and goes straight into the task record unchecked. Confirmed live:
        # submit_task(description, department="mktng_ops") printed "✓ Task
        # 0001 submitted to MKTNG_OPS" with no hint anything was wrong, and
        # every downstream consumer of that string - ensure_allocated()'s
        # get_monthly_budget() (real budget state, not a read-only report)
        # and get_staff_count() - has its own typo'd-vs-real fallback shape
        # (checkpoint 117's "fabricated-confidence" family) with nothing to
        # disclose it against, so a mistyped name silently gets a real
        # $10,000/month budget and a 5-head staff count fabricated for a
        # department that does not exist, rather than an error or a note.
        # Still accepted - create_department() means an unrecognized name
        # can be legitimate - but no longer silent about it.
        if department not in DepartmentManager.get_departments():
            print(
                f"Note: '{department}' is not a recognized department name - "
                f"expected one of {', '.join(DepartmentManager.get_departments())}. "
                "If this isn't a new department created with create_department(), "
                "it will still be accepted, but its budget and staff numbers "
                "will be fallback defaults ($10,000/mo, 5 staff), not real "
                "configuration."
            )
    else:
        department = DepartmentManager.route_task(description)
    if estimated_hours is None:
        estimated_hours = DepartmentManager.estimate_hours(description)

    # Reading the current task list, minting this task's id from its length,
    # and persisting the appended list back all have to happen as one
    # atomic unit against every other submit_task()/process_tasks() call -
    # see _tasks_file_lock()'s docstring for the live repro this closes.
    with _tasks_file_lock():
        tasks = json.loads(TASKS_FILE.read_text())
        task_id = str(len(tasks) + 1).zfill(4)

        task = {
            "id": task_id,
            "description": description,
            "department": department,
            "estimated_hours": estimated_hours,
            "status": "queued",
            "created_at": datetime.now().isoformat(),
            "result": None
        }

        tasks.append(task)
        _write_tasks_atomically(tasks)

    print(f"✓ Task {task_id} submitted to {department.upper()} (est. {estimated_hours}h)")
    return task_id


def _task_status_for_result(result: dict) -> str:
    """Map an executor result to a task status. `"error"` (a crashed
    thread - see TaskExecutor.execute_parallel()) is a real failure;
    `status == "escalated"` (budget/capacity/decision-engine declined the
    work, from DepartmentHeadAgent.run()) is neither a crash nor a real
    completion - it must not be reported as "completed", or the budget
    and capacity gates added earlier become invisible to the task queue
    the CLI actually shows users."""
    if "error" in result:
        return "failed"
    if result.get("status") == "escalated":
        return "escalated"
    return "completed"


def _print_task_result(task: dict, result: dict):
    dept = task["department"].upper()
    if task["status"] == "completed":
        print(f"✓ Task {task['id']:<4} [{dept:<12}] completed")
    elif task["status"] == "escalated":
        print(f"⚠ Task {task['id']:<4} [{dept:<12}] escalated: {result.get('analysis', '')}")
    else:
        print(f"✗ Task {task['id']:<4} [{dept:<12}] failed: {result.get('error', 'unknown error')}")


def process_tasks(parallel=True):
    """Process queued tasks with optional parallel execution."""
    init_system()

    llm = LLMProvider()
    bus = EventBus()
    executor = TaskExecutor(llm, bus=bus, max_workers=4)

    # Held for this whole function, not just the read and the final write -
    # see _tasks_file_lock()'s docstring. A narrower lock (just around the
    # read, then again just around the write) would still lose a task:
    # read tasks at T1, a concurrent submit_task() appends a new one to disk
    # at T2, this function's in-memory `tasks` (still the stale T1 snapshot)
    # overwrites the file at T3 - no interleaved writes, no corruption, just
    # a silent clobber. Same whole-operation-locked shape checkpoint 113
    # used for budgets.py/agent_state.py/performance.py's own read-modify-
    # write-then-persist sequences, for the identical reason. Cost, named
    # per CLAUDE.md: a submit_task() from another process now blocks for
    # this entire run (which can include real LLM calls), not just a quick
    # file write - acceptable at this project's real scale, and strictly
    # safer than the silent data loss it replaces.
    with _tasks_file_lock():
        tasks = json.loads(TASKS_FILE.read_text())
        queued = [t for t in tasks if t["status"] == "queued"]

        if not queued:
            print("No queued tasks.")
            return

        print(f"\n🚀 Processing {len(queued)} task(s)...")
        if parallel and len(queued) > 1:
            print(f"   Mode: PARALLEL ({min(4, len(queued))} workers)")
        else:
            print(f"   Mode: SEQUENTIAL")

        print("-" * 80)

        start_time = time.time()

        if parallel and len(queued) > 1:
            # Parallel execution
            # task["id"] (the zero-padded "0001" shown by `show`/`list` and
            # the dashboard) is passed through as each tuple's 4th element
            # so the budget expenses this execution produces carry it too -
            # see task_executor_v2.decide_on_task()'s comment for the gap
            # this closes: every ExpenseRecord.task_id used to be a
            # synthetic timestamp id disconnected from the real task a
            # human could look up.
            task_list = [(t["department"], t["description"], t.get("estimated_hours", 1.0), t["id"])
                         for t in queued]
            results = executor.execute_parallel(task_list)

            for i, (task, result) in enumerate(zip(queued, results)):
                task["completed_at"] = datetime.now().isoformat()
                task["status"] = _task_status_for_result(result)
                task["result"] = result
                _print_task_result(task, result)
        else:
            # Sequential execution
            for task in queued:
                result = executor.execute(
                    task["department"], task["description"], task.get("estimated_hours", 1.0),
                    task_id=task["id"]
                )
                task["status"] = _task_status_for_result(result)
                task["result"] = result
                task["completed_at"] = datetime.now().isoformat()
                _print_task_result(task, result)

        total_duration = time.time() - start_time
        _write_tasks_atomically(tasks)

    print("-" * 80)
    print(f"✓ All tasks completed in {total_duration:.2f}s")

    # Show trace summary
    bus.print_trace()


def list_tasks(status=None):
    """List tasks."""
    init_system()

    tasks = json.loads(TASKS_FILE.read_text())

    if status:
        tasks = [t for t in tasks if t["status"] == status]
        if status not in KNOWN_TASK_STATUSES:
            # Same fabricated-confidence gap checkpoint 118 closed for the
            # agent-facing list_tasks tool: a typo'd or hallucinated status
            # filters to the identical zero-match "No tasks found." as a
            # real status with genuinely nothing in it. A human at a
            # terminal can misread that as "nothing is escalated" when
            # they actually mistyped the flag, so name the mismatch
            # instead of staying silent about it.
            print(
                f"Note: '{status}' is not a recognized task status - expected "
                f"one of {', '.join(KNOWN_TASK_STATUSES)}. The result below may "
                "just mean the filter doesn't match anything real."
            )

    if not tasks:
        print("No tasks found.")
        return

    print(f"\n{'ID':<6} {'STATUS':<12} {'DEPARTMENT':<12} {'DESCRIPTION':<50}")
    print("-" * 85)

    for task in tasks:
        desc = task["description"][:47] + "..." if len(task["description"]) > 50 else task["description"]
        print(f"{task['id']:<6} {task['status']:<12} {task['department']:<12} {desc:<50}")


def show_task(task_id: str):
    """Show task details."""
    init_system()

    tasks = json.loads(TASKS_FILE.read_text())
    task = next((t for t in tasks if t["id"] == task_id), None)

    if not task:
        print(f"Task {task_id} not found.")
        return

    print(f"\nTask: {task['id']}")
    print(f"Status: {task['status']}")
    print(f"Department: {task['department']}")
    print(f"Description: {task['description']}")
    print(f"Created: {task['created_at']}")

    if task["result"]:
        result = task["result"]
        print(f"\nResult:")
        print(f"  Summary: {result.get('summary', 'N/A')}")
        print(f"  Analysis: {result.get('analysis', 'N/A')[:100]}...")
        # Decision confidence is computed by every decision the engine makes
        # (execute, delegate, or escalate), not just completed ones, so it's
        # checked with its own `is not None` rather than folded into the
        # execution-only block below - an escalated or budget-denied task
        # has this but none of the fields that follow.
        if result.get('confidence') is not None:
            print(f"  Decision Confidence: {result['confidence']:.0%}")
        # These fields (tokens_used, token_cost, quality_score, used_tools,
        # delegation_chain, ...) come straight from DepartmentHeadAgent.run() -
        # TaskExecutor.execute() used to discard all of them before reaching
        # this dict, so a task's real cost/handling was invisible outside the
        # budget manager's own expense log. Guarded on KEY PRESENCE, not
        # truthiness: an escalated-before-execution result (decision engine
        # or budget denial) never had these fields to begin with, only a
        # completed or iteration-exhausted run does - but an attempted-then-
        # escalated run (DepartmentHeadAgent._run_locked()'s own `except
        # Exception` branch) genuinely computes tokens_used=0/token_cost=0.0
        # before failing. `if result.get('tokens_used'):` treated that real,
        # present 0 exactly like a missing key, hiding it - the same
        # truthy-vs-presence bug checkpoint 104 fixed at web_server.py's
        # _task_summary(), left unswept at this sibling CLI site. Confirmed
        # live: an exploding provider's result has tokens_used=0,
        # quality_score=2.0, both present - pre-fix, `show <task_id>` printed
        # "Quality Score: 2.0" with no "Tokens Used:" line at all.
        if result.get('llm_provider'):
            print(f"  LLM Provider: {result['llm_provider']}")
        if 'tokens_used' in result:
            charge_note = ("" if result.get('token_cost_charged', True)
                           else f" [NOT CHARGED: {result.get('token_budget_note')}]")
            print(f"  Tokens Used: {result['tokens_used']} "
                  f"(${result.get('token_cost', 0):.5f}){charge_note}")
        if 'quality_score' in result:
            print(f"  Quality Score: {result['quality_score']}")
        if result.get('metrics'):
            m = result['metrics']
            print(f"  Agent Metrics: avg_quality={m.get('avg_quality', 0):.2f}, "
                  f"tasks_completed={m.get('tasks_completed', 0)}, "
                  f"error_rate={m.get('error_rate', 0):.1%}, "
                  f"avg_cost_per_task=${m.get('avg_cost_per_task', 0):.5f}, "
                  f"avg_completion_time_hours={m.get('avg_completion_time_hours', 0):.2f}")
        if result.get('used_tools'):
            print(f"  Tool Calls: {result.get('tool_calls', 0)} "
                  f"({result.get('tool_calls_failed', 0)} failed)")
            for err in result.get('tool_call_errors', []):
                print(f"    ✗ {err['tool']}: {err['error']}")
        if result.get('delegation_chain'):
            print(f"  Delegation Chain: {' -> '.join(result['delegation_chain'])}")
        if result.get('delegated_from'):
            print(f"  Delegated From: {result['delegated_from']}")
        if result.get('delegation_reasoning'):
            print(f"  Delegation Reasoning: {result['delegation_reasoning']}")
        if result.get('delegation_confidence') is not None:
            print(f"  Delegation Confidence: {result['delegation_confidence']:.0%}")
        # Each delegator's OWN token spend before it handed the task off -
        # a mid-reasoning delegate_to call, unlike the should_execute()-driven
        # delegate path, really does spend tokens first (see
        # task_executor_v2.py's _DelegationRequest). Already correctly
        # charged either way (budget_manager.expense_breakdown() never
        # missed it); only this CLI view and the result dict itself had no
        # way to show it, same gap checkpoint 131 closed on the billing
        # side and left open here. Listed outermost-first, same order as
        # Delegation Chain above - a chain with more than one delegate_to
        # hop gets one line per delegator, not just the last one.
        for entry in result.get('delegator_token_costs', []):
            note = ("" if entry.get('token_cost_charged', True)
                    else f" [NOT CHARGED: {entry.get('token_budget_note')}]")
            print(f"  Delegator Token Spend ({entry['agent_id']}): "
                  f"{entry['tokens_used']} (${entry.get('token_cost', 0):.5f}){note}")
        if result.get('delegation_declined'):
            print(f"  Delegation Declined: {result['delegation_declined']} "
                  f"(intended: {result.get('intended_delegate', 'unknown')})")
        if result.get('staffing_capacity'):
            sc = result['staffing_capacity']
            flag = " [OVER CAPACITY]" if sc.get('over_capacity') else ""
            print(f"  Staffing Capacity: {sc.get('utilization_pct', 0):.0%} utilized, "
                  f"{sc.get('agent_count', 0)} agent(s), {sc.get('slack', 0)} slack{flag} "
                  f"(as of {sc.get('as_of', 'unknown')})")
        if result.get('execution_steps'):
            print(f"  Staff Contributions:")
            for step in result.get('execution_steps', []):
                print(f"    - {step.get('role', 'Unknown')}: {step.get('contribution', '')}")


def show_status():
    """Show system status."""
    init_system()

    tasks = json.loads(TASKS_FILE.read_text())

    # A task's status is one of four values (see _task_status_for_result()):
    # "queued", "completed", "escalated", "failed". This used to count only
    # the first two, so an escalated or failed task vanished from the total -
    # web_server.py's build_status_payload() ("Mirrors main_v2.show_status()")
    # already counted all four; this mirrors it back.
    stats = {
        "total": len(tasks),
        "queued": len([t for t in tasks if t["status"] == "queued"]),
        "completed": len([t for t in tasks if t["status"] == "completed"]),
        "escalated": len([t for t in tasks if t["status"] == "escalated"]),
        "failed": len([t for t in tasks if t["status"] == "failed"]),
    }

    print(f"\n📊 System Status")
    print(f"{'Total Tasks':<20} {stats['total']}")
    print(f"{'Queued':<20} {stats['queued']}")
    print(f"{'Completed':<20} {stats['completed']}")
    print(f"{'Escalated':<20} {stats['escalated']}")
    print(f"{'Failed':<20} {stats['failed']}")

    llm = LLMProvider()
    print(f"\n🧠 LLM Provider: {llm.get_status()}")

    print(f"\n🏢 Departments:")
    for dept in DepartmentManager.get_departments():
        dept_tasks = [t for t in tasks if t["department"] == dept]
        print(f"  {dept.title():<15} {len(dept_tasks):>2} tasks")

    print(f"\n💰 Budget & Capacity:")
    for dept in DepartmentManager.get_departments():
        budget = budget_manager.get_budget(dept)
        snapshot = capacity_manager.snapshot(dept)
        if budget:
            budget_display = f"${budget.spent:,.0f}/${budget.allocated:,.0f}"
            print(render_bar(dept.title(), budget.utilization_pct(), budget_display, label_width=15))
            days_left = budget.days_until_rollover()
            if days_left is not None:
                print(f"  {'':<15} {budget.period} period resets in {days_left:.1f}d")
        else:
            print(f"  {dept.title():<15} budget: not yet allocated")
        if snapshot.total_capacity > 0:
            capacity_display = f"{snapshot.current_workload}/{snapshot.total_capacity} tasks"
            print(render_bar("", snapshot.utilization_pct(), capacity_display, label_width=15))

    over_budget = budget_manager.over_budget_departments()
    if over_budget:
        print(f"\n  [!] Over-budget: {', '.join(over_budget)}")


def show_report():
    """Show the full performance report: quality, cost, budget, and capacity together."""
    print(analytics.generate_report())


def budget_history(department=None):
    """Show recorded budget period rollovers - when a department's spend
    last reset, what it spent in the period that just ended, and what
    unused allocation was forfeited. BudgetManager.rollover_history() has
    had real data since the rollover fix shipped but no CLI/web surface of
    its own until now."""
    rollovers = budget_manager.rollover_history(department)
    scope = f" for '{department}'" if department else ""
    if department and department not in DepartmentManager.get_departments():
        # Same fabricated-confidence gap checkpoints 118/119 closed for
        # `--status`: rollover_history() filters department by plain string
        # equality, so a typo'd or hallucinated department name ("Engineering",
        # "marketing_ops") comes back with the exact same empty result as a
        # real department that simply hasn't rolled over yet - confirmed live,
        # byte-for-byte identical "No budget rollovers recorded yet for '<x>'."
        # either way. Name the mismatch instead of staying silent about it.
        print(
            f"\nNote: '{department}' is not a recognized department name - "
            f"expected one of {', '.join(DepartmentManager.get_departments())}. "
            "The result below may just mean the filter doesn't match anything real."
        )
    if not rollovers:
        print(f"\nNo budget rollovers recorded yet{scope}.")
        return
    print(f"\n🔁 Budget Rollover History{scope}")
    for r in rollovers:
        print(f"  {r.rolled_at}  {r.department:<12} {r.period:<9} "
              f"spent ${r.spent_in_period:,.2f}, forfeited ${r.unused_forfeited:,.2f} "
              f"(period started {r.period_start})")


def budget_expenses(department=None):
    """Show the individual expense ledger - which task/agent incurred
    each committed spend and why, not just the per-category totals
    `report` already shows. BudgetManager.recent_expenses() has had real
    data (task_id, agent_id, description) since the budget system existed
    but no CLI/web surface of its own until now, the same gap shape
    `budget history` closed for rollover_log."""
    expenses = budget_manager.recent_expenses(department)
    scope = f" for '{department}'" if department else ""
    if department and department not in DepartmentManager.get_departments():
        # Same gap as budget_history() above, one function over -
        # recent_expenses() filters department by plain string equality too,
        # so a typo'd or hallucinated department name gets the identical
        # empty "No expenses recorded yet for '<x>'." a real, genuinely
        # unspent department would show.
        print(
            f"\nNote: '{department}' is not a recognized department name - "
            f"expected one of {', '.join(DepartmentManager.get_departments())}. "
            "The result below may just mean the filter doesn't match anything real."
        )
    if not expenses:
        print(f"\nNo expenses recorded yet{scope}.")
        return
    print(f"\n💳 Expense Ledger{scope}")
    for e in expenses:
        who = e.agent_id or "-"
        task = e.task_id or "-"
        desc = f" - {e.description}" if e.description else ""
        # _format_amount(), not a bare f"${e.amount:,.2f}" - an individual
        # llm_tokens ExpenseRecord is routinely sub-$1 at this system's
        # placeholder $0.00001/token rate (see _charge_token_cost()), and
        # this ledger mixes those with much larger labor/workflow_step
        # entries in the same list. 2-decimal formatting rounds a real,
        # genuinely-charged $0.0001 down to "$0.00" - indistinguishable from
        # no charge at all, the same "convenient fiction" checkpoint 68
        # already fixed for the Spend By Category rollup this ledger sits
        # alongside, just never swept to this sibling view when it shipped.
        print(f"  {e.timestamp}  {e.department:<12} {e.category:<14} "
              f"{_format_amount(e.amount)}  agent={who} task={task}{desc}")


def init_workflows():
    """Re-register known workflow templates. They're never persisted (see
    workflows.py) - only instances are - so this must run before any
    workflow command that reads or advances an instance."""
    for factory in WORKFLOW_TEMPLATES.values():
        workflow_engine.register_template(factory())


def workflow_list():
    """List available workflow templates."""
    init_workflows()
    print("\n📋 Available Workflow Templates:")
    for template_id, factory in WORKFLOW_TEMPLATES.items():
        template = factory()
        print(f"  {template_id:<18} {template.name} ({len(template.steps)} steps, v{template.version})")


def workflow_instances():
    """List every running/completed workflow instance - the gap checkpoint
    53 named: `workflow status <id>` requires already knowing an instance_id,
    which is printed exactly once, at `workflow start` time, and nowhere
    else. Same data and ordering as the dashboard's /api/workflows
    (WorkflowEngine.list_instances(), newest first)."""
    init_workflows()
    instances = workflow_engine.list_instances()
    if not instances:
        print("No workflow instances. Start one with: python main_v2.py workflow start <template_id>")
        return

    print(f"\n📂 Workflow Instances ({len(instances)}):")
    for instance in instances:
        status = workflow_engine.get_status(instance.instance_id)
        step = status["current_step"] or "-"
        print(f"  {status['instance_id']:<32} {status['workflow_name']:<28} "
              f"{status['status']:<12} {status['progress']:>4.0%}  step: {step}")


def workflow_start(template_id: str, input_pairs: list):
    """Create and start a new workflow instance from a template. Returns the
    new instance_id (None on an unknown template) - the CLI call site
    discards it, but the web layer needs it to report back which instance
    it just created without re-deriving it from print() output."""
    init_workflows()
    if template_id not in WORKFLOW_TEMPLATES:
        print(f"Unknown workflow template: {template_id}")
        print(f"Available: {', '.join(WORKFLOW_TEMPLATES.keys())}")
        return None

    input_data = {}
    for pair in input_pairs:
        if "=" in pair:
            key, value = pair.split("=", 1)
            input_data[key] = value

    instance = workflow_engine.create_instance(template_id, input_data)
    workflow_engine.start_instance(instance.instance_id)
    print(f"✓ Started '{instance.workflow_name}' -> instance {instance.instance_id}")
    return instance.instance_id


def workflow_next(instance_id: str):
    """Advance to (and show) the next step of a workflow instance."""
    init_workflows()
    instance = workflow_engine.get_instance(instance_id)
    if not instance:
        print(f"No such workflow instance: {instance_id}")
        return

    step = workflow_engine.get_next_step(instance_id)
    if step:
        approval = f" [needs approval: {step.approval_role}]" if step.requires_approval else ""
        cost = f" [${step.estimated_cost:,.0f} from {step.budget_dept()}]" if step.estimated_cost > 0 else ""
        print(f"→ Next step: {step.name} ({step.owner_department}){approval}{cost}")
        print(f"  step_id: {step.step_id}")
    elif instance.status.value == "escalated":
        print(f"⚠ Blocked: {instance.error}")
        print(f"  Try: python main_v2.py workflow retry {instance_id}")
    elif instance.is_complete():
        print(f"✓ Workflow already complete (status: {instance.status.value})")
    else:
        print(f"No next step available (status: {instance.status.value})")


def workflow_complete(instance_id: str, step_id: str):
    """Execute a step through the responsible department (real budget,
    capacity, and decision-engine checks apply) and mark it complete with
    the real result, instead of a hand-typed placeholder."""
    init_workflows()
    executor = TaskExecutor(LLMProvider())
    ok = workflow_engine.execute_step(instance_id, step_id, executor)
    instance = workflow_engine.get_instance(instance_id)
    if ok:
        result = instance.step_results.get(step_id, {})
        status = instance.step_status.get(step_id)
        if status is not None and status.value == "awaiting_approval":
            # The work happened, but this step requires_approval - it is
            # NOT done yet. Saying "marked complete" here would be exactly
            # this project's signature bug: reporting unfinished work (an
            # approval gate nobody has cleared) as finished.
            print(f"✓ Step '{step_id}' executed - awaiting approval, not yet complete")
        else:
            print(f"✓ Step '{step_id}' executed and marked complete")
        if result.get("summary"):
            print(f"  {result['summary']}")
    elif instance and instance.error:
        # Covers both a real escalation (budget/capacity/decision-engine
        # declined the work) and a step named ahead of its own depends_on
        # (nothing declined it - it just isn't reachable yet) - either way
        # instance.error already says which, so show it instead of the
        # generic fallback below, which would wrongly suggest a bad id.
        label = "escalated" if instance.status.value == "escalated" else "blocked"
        print(f"⚠ Step '{step_id}' {label}, not completed: {instance.error}")
    else:
        print(f"Could not complete step '{step_id}' (check the instance/step id)")


def workflow_approve(instance_id: str, step_id: str, approver_id: str, approved: bool):
    """Approve or reject a step requiring approval, as a named approver.
    The engine checks approver_id against the step's approval_role - see
    WorkflowEngine.approve_step()."""
    init_workflows()
    ok, reason = workflow_engine.approve_step(instance_id, step_id, approved, approver_id=approver_id)
    print(f"✓ {reason}" if ok else f"✗ {reason}")


def workflow_retry(instance_id: str):
    """Retry a step that's BLOCKED on insufficient budget."""
    init_workflows()
    resumed, reason = workflow_engine.retry_blocked_step(instance_id)
    print(f"✓ Resumed: {reason}" if resumed else f"✗ Still blocked: {reason}")


def workflow_status(instance_id: str):
    """Show full status of a workflow instance."""
    init_workflows()
    status = workflow_engine.get_status(instance_id)
    if not status:
        print(f"No such workflow instance: {instance_id}")
        return

    print(f"\nWorkflow: {status['workflow_name']} ({status['instance_id']})")
    print(f"Status: {status['status']}")
    print(f"Progress: {status['progress']:.0%}")
    print(f"Current step: {status['current_step']}")
    print(f"Created: {status['created_at']}")
    print(f"Started: {status['started_at'] or '(not started)'}")
    print(f"Completed: {status['completed_at'] or '(not completed)'}")
    if status["error"]:
        print(f"Error: {status['error']}")
    print("Steps:")
    for step_id, step_status in status["step_statuses"].items():
        print(f"  {step_id:<20} {step_status}")
        # step_results carries the real result dict execute_step() stored for
        # this step (same shape as a submitted task's result) - absent for
        # any step not yet run, present forever after, same "no value yet"
        # convention as the created/started/completed lines above.
        result = status["step_results"].get(step_id)
        if result and result.get("summary"):
            detail = f"    {result['summary']}"
            # Same truthy-vs-presence bug as show_task()'s tokens_used/
            # quality_score guards above (see that comment) - a step that
            # really ran and really escalated via an exception has a real,
            # present tokens_used=0/quality_score=2.0, not a missing key.
            # Confirmed live: executing a workflow step through an exploding
            # provider showed "(quality 2.0)" with the cost half of the same
            # line silently dropped.
            if "quality_score" in result:
                detail += f" (quality {result['quality_score']})"
            if "tokens_used" in result:
                detail += f" (${result.get('token_cost', 0):.5f})"
                # A step's own separate token charge (charged after the LLM
                # call returns, independently of the labor charge that gated
                # whether this step ran at all - see task_executor_v2.py's
                # _charge_token_cost()) can be declined even though the step
                # genuinely executed and completed. show_task() has flagged
                # this same shape with a [NOT CHARGED: ...] note since that
                # field existed; this sibling site, reading the identical
                # per-step result dict, never grew the matching check - a
                # step whose charge was refused printed the exact same line
                # as one that was actually billed. Confirmed live: draining
                # a department's budget down to exactly its labor cost left
                # a real, completed step reporting "($0.00500)" with no
                # indication the $0.005 was never actually charged.
                if result.get("token_cost_charged") is False:
                    detail += f" [NOT CHARGED: {result.get('token_budget_note')}]"
            print(detail)


def show_strategy(apply: bool):
    """Show (and optionally apply) CEO-level budget reallocation proposals."""
    proposals = strategic_planner.propose_reallocations()

    if not proposals:
        print("\n✓ No reallocation needed - no department is underspending enough "
              "to fund another approaching its limit.")
        return

    print(f"\n💡 Proposed Reallocations ({len(proposals)}):")
    for p in proposals:
        print(f"  {p.from_department} -> {p.to_department}: ${p.amount:,.2f}")
        print(f"    {p.reason}")

    if apply:
        strategic_planner.apply_reallocations(proposals)
        print("\n✓ Applied.")
    else:
        print("\n(Dry run - re-run with --apply to actually move the budget.)")


def run_agent(question: str, max_iterations: int = 5, full_output: bool = False):
    """Ask an agent a question it must answer from real system state.

    Unlike `submit`/`process`, which produce prose about a task, this runs
    the tool-calling loop: the model can look up actual budgets, capacity,
    departments and task history before answering. Tools are read-only, so
    nothing here can change system state no matter what the model asks for.
    """
    init_system()

    provider = LLMProvider()
    registry = build_readonly_registry()

    print(f"\n🤖 Agent ({provider.get_status()})")
    print(f"   Tools available: {', '.join(registry.names())}")
    print(f"   Question: {question}\n")

    try:
        result = run_agent_loop(question, provider, registry, max_iterations=max_iterations)
    except ToolsUnsupportedError as exc:
        print(f"✗ {exc}")
        return
    except ToolCallFailedError as exc:
        print(f"✗ Provider call failed: {exc}")
        return

    if result.tool_calls:
        print("   Tool calls:")
        # ToolCallRecord.result_preview is sliced to RESULT_PREVIEW_CHARS at
        # the point it's built (agent_loop.py), so it is gone by the time it
        # reaches here - there is no way to recover the rest of it from the
        # record itself. The full, untruncated content the model actually
        # saw still exists, in result.messages' "tool"-role entries, built
        # in the same loop and in the same order as tool_calls, one per
        # call (including failed ones, since ToolRegistry.execute never
        # raises) - so zipping the two together lines them up correctly.
        full_contents = [m.get("content", "") for m in result.messages if m.get("role") == "tool"]
        for call, full_content in zip(result.tool_calls, full_contents):
            mark = "✓" if call.ok else "✗"
            detail = "" if call.ok else f" ({call.error})"
            print(f"     {mark} {call.name}({_format_args(call.arguments)}){detail}")
            if call.ok:
                if full_output:
                    print(f"       -> {full_content}")
                else:
                    # The model answered from this result; a human reading
                    # the transcript deserves to see the same data, not just
                    # a checkmark saying the call didn't fail. Collapsed to
                    # one line - result_preview is pretty-printed JSON for
                    # some tools, and a human scanning a list of calls needs
                    # a scan, not a reformatted document. When the real
                    # result was longer than the preview, say so explicitly
                    # rather than letting a silently-cut-off JSON fragment
                    # (no closing brace, a word sliced in half) read as if
                    # it were the whole answer.
                    preview = " ".join(call.result_preview.split())
                    print(f"       -> {preview}")
                    if len(full_content) > RESULT_PREVIEW_CHARS:
                        print("          (truncated - re-run with --full-output to see all of it)")
    else:
        print("   Tool calls: none - answered without looking anything up")

    print(f"\n{result.final_content or '(no answer text)'}\n")

    # Never let an unfinished run read as a finished one: if the loop hit
    # its cap the model still wanted tools, so the text above is a partial
    # thought, not a conclusion.
    if not result.completed():
        print(f"⚠ Stopped after the {result.iterations}-iteration limit with the agent still "
              f"requesting tools - this answer is incomplete.")
        print(f"  Re-run with --max-iterations {max_iterations * 2} to give it more room.")

    print(f"   [{result.iterations} iteration(s), {result.successful_tool_calls()}/{len(result.tool_calls)} "
          f"tool calls ok, ~{result.tokens_estimate} tokens]")


def _format_args(arguments: dict) -> str:
    return ", ".join(f"{k}={v!r}" for k, v in arguments.items())


def main():
    if len(sys.argv) < 2:
        print("Team Agent System v2 - CLI with Event Bus & Parallel Execution")
        print("\nUsage:")
        print("  python main_v2.py submit <description> [--dept DEPARTMENT] [--hours N]")
        print("  python main_v2.py process [--sequential]")
        print("  python main_v2.py list [--status STATUS]")
        print("  python main_v2.py show <task_id>")
        print("  python main_v2.py status")
        print("  python main_v2.py report")
        print("  python main_v2.py budget history [department]")
        print("  python main_v2.py budget expenses [department]")
        print("  python main_v2.py workflow list")
        print("  python main_v2.py workflow instances")
        print("  python main_v2.py workflow start <template_id> [key=value ...]")
        print("  python main_v2.py workflow next <instance_id>")
        print("  python main_v2.py workflow complete <instance_id> <step_id>")
        print("  python main_v2.py workflow approve <instance_id> <step_id> [--reject]")
        print("  python main_v2.py workflow retry <instance_id>")
        print("  python main_v2.py workflow status <instance_id>")
        print("  python main_v2.py strategy [--apply]")
        print("  python main_v2.py agent-run <question> [--max-iterations N] [--full-output]")
        print("  python main_v2.py serve [--port N]")
        print("\nExample:")
        print("  python main_v2.py submit 'Fix login bug'")
        print("  python main_v2.py process          # Parallel by default")
        print("  python main_v2.py process --sequential  # Force sequential")
        print("  python main_v2.py report           # Quality, cost, budget & capacity in one report")
        print("  python main_v2.py workflow start feature_request title='Dark mode'")
        print("  python main_v2.py strategy --apply  # Reallocate budget from idle to strained departments")
        print("  python main_v2.py agent-run 'Can engineering afford a 20-hour task?'")
        print("  python main_v2.py serve --port 8765  # visual dashboard at http://127.0.0.1:8765/")
        return

    command = sys.argv[1]

    if command == "submit":
        if len(sys.argv) < 3:
            print("Usage: python main_v2.py submit <description> [--dept DEPARTMENT] [--hours N]")
            return
        desc = sys.argv[2]
        dept = None
        if "--dept" in sys.argv:
            dept, ok = _flag_value("--dept")
            if not ok:
                return
        # None -> submit_task() falls back to a keyword-based estimate
        # instead of a flat 1.0h; --hours always wins if supplied.
        hours = None
        if "--hours" in sys.argv:
            raw_hours, ok = _flag_value("--hours")
            if not ok:
                return
            try:
                hours = float(raw_hours)
            except ValueError:
                print(f"✗ --hours must be a number, got {raw_hours!r}")
                return
            if hours < 0:
                print(f"✗ --hours must be >= 0, got {hours}")
                return
        submit_task(desc, dept, estimated_hours=hours)

    elif command == "process":
        sequential = "--sequential" in sys.argv
        process_tasks(parallel=not sequential)

    elif command == "list":
        status = None
        if "--status" in sys.argv:
            status, ok = _flag_value("--status")
            if not ok:
                return
        list_tasks(status)

    elif command == "show":
        if len(sys.argv) < 3:
            print("Usage: python main_v2.py show <task_id>")
            return
        show_task(sys.argv[2])

    elif command == "status":
        show_status()

    elif command == "report":
        show_report()

    elif command == "budget":
        if len(sys.argv) < 3 or sys.argv[2] not in ("history", "expenses"):
            print("Usage: python main_v2.py budget <history|expenses> [department]")
            return
        dept = sys.argv[3] if len(sys.argv) > 3 else None
        if sys.argv[2] == "history":
            budget_history(dept)
        else:
            budget_expenses(dept)

    elif command == "workflow":
        if len(sys.argv) < 3:
            print("Usage: python main_v2.py workflow <list|instances|start|next|complete|approve|retry|status> ...")
            return
        sub = sys.argv[2]

        if sub == "list":
            workflow_list()
        elif sub == "instances":
            workflow_instances()
        elif sub == "start":
            if len(sys.argv) < 4:
                print("Usage: python main_v2.py workflow start <template_id> [key=value ...]")
                return
            workflow_start(sys.argv[3], sys.argv[4:])
        elif sub == "next":
            if len(sys.argv) < 4:
                print("Usage: python main_v2.py workflow next <instance_id>")
                return
            workflow_next(sys.argv[3])
        elif sub == "complete":
            if len(sys.argv) < 5:
                print("Usage: python main_v2.py workflow complete <instance_id> <step_id>")
                return
            workflow_complete(sys.argv[3], sys.argv[4])
        elif sub == "approve":
            if len(sys.argv) < 6:
                print("Usage: python main_v2.py workflow approve <instance_id> <step_id> <approver_id> [--reject]")
                return
            approved = "--reject" not in sys.argv
            workflow_approve(sys.argv[3], sys.argv[4], sys.argv[5], approved)
        elif sub == "retry":
            if len(sys.argv) < 4:
                print("Usage: python main_v2.py workflow retry <instance_id>")
                return
            workflow_retry(sys.argv[3])
        elif sub == "status":
            if len(sys.argv) < 4:
                print("Usage: python main_v2.py workflow status <instance_id>")
                return
            workflow_status(sys.argv[3])
        else:
            print(f"Unknown workflow subcommand: {sub}")

    elif command == "strategy":
        show_strategy(apply="--apply" in sys.argv)

    elif command == "agent-run":
        if len(sys.argv) < 3:
            print("Usage: python main_v2.py agent-run <question> [--max-iterations N] [--full-output]")
            return
        max_iterations = 5
        if "--max-iterations" in sys.argv:
            raw, ok = _flag_value("--max-iterations")
            if not ok:
                return
            try:
                max_iterations = int(raw)
            except ValueError:
                print(f"✗ --max-iterations must be a whole number, got {raw!r}")
                return
            if max_iterations < 1:
                print(f"✗ --max-iterations must be at least 1, got {max_iterations}")
                return
        full_output = "--full-output" in sys.argv
        run_agent(sys.argv[2], max_iterations=max_iterations, full_output=full_output)

    elif command == "serve":
        port = 8765
        if "--port" in sys.argv:
            raw_port, ok = _flag_value("--port")
            if not ok:
                return
            try:
                port = int(raw_port)
            except ValueError:
                print(f"✗ --port must be a whole number, got {raw_port!r}")
                return
        import web_server
        web_server.run(port=port)

    else:
        print(f"Unknown command: {command}")


if __name__ == "__main__":
    main()
