#!/usr/bin/env python3
"""
A workflow step's result dict carries the exact same `tokens_used`/
`token_cost`/`token_cost_charged`/`token_budget_note` fields a submitted
task's result does (TaskExecutor.execute()/DepartmentHeadAgent.run() build
one shared shape - workflows.py's execute_step() just stores whatever
`executor.execute()` returns, unmodified, in `instance.step_results[step_id]`).
`main_v2.show_task()` and `static/dashboard.html`'s `renderTaskDetail()` both
already print a `[NOT CHARGED: ...]` note when a task's own token charge was
declined (checkpoint 45's own fix, still the live behavior today) - the
step's own separate token charge (charged AFTER the LLM call, independently
of the labor charge that gated whether the step ran at all - see
`task_executor_v2.py`'s `_charge_token_cost()`) can be declined the exact
same way even on a step that genuinely executed and completed. But
`main_v2.workflow_status()` and `dashboard.html`'s `loadWorkflows()` per-step
line - the two places that print a step's `tokens_used`/`token_cost` at
all - never checked `token_cost_charged` to begin with, unlike their own
sibling sites one field up.

Confirmed live before this fix, driving a real WorkflowEngine.execute_step()
through a real DepartmentHeadAgent whose department budget holds exactly
enough for the step's labor charge and nothing left for the token charge
(same setup test_token_budget_charge.py's own
test_insufficient_budget_for_token_cost_is_recorded_not_silently_dropped()
uses, now driven through a workflow step instead of a submitted task):

    step_results['build'] = {..., 'tokens_used': 500, 'token_cost': 0.005,
                              'token_cost_charged': False,
                              'token_budget_note': 'Insufficient budget: ...'}

    PRE-FIX workflow_status() output:
        build                completed
            Engineering team completed task (quality 4.0) ($0.00500)
    (no indication the $0.005 was ever refused - indistinguishable from a
    step whose charge actually landed)

    PRE-FIX dashboard.html loadWorkflows() per-step line: identical gap,
    same " ($0.00500)" suffix with no [NOT CHARGED: ...] note.

Fixed: both sites now check `token_cost_charged is False`
(`token_cost_charged === false` in JS) the same way `show_task()`/
`renderTaskDetail()` already do, and append the identical
`[NOT CHARGED: <token_budget_note>]` suffix (dashboard.html's wrapped in the
existing `.not-charged` span, same style `renderTaskDetail()`'s own Tokens
Used line already uses).
"""

import contextlib
import io
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main_v2
from agent_state import AgentProfile, AgentRegistry, PerformanceMetrics
from budgets import BudgetManager, CapacityManager
from performance import PerformanceAnalytics
from task_executor_v2 import DepartmentHeadAgent
from workflows import WorkflowEngine, WorkflowStep, WorkflowTemplate

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUFFIX = "wf_not_charged"
DATA_FILES = [
    f"data/test_{SUFFIX}_agents.json",
    f"data/test_{SUFFIX}_budgets.json",
    f"data/test_{SUFFIX}_metrics.json",
    f"data/test_{SUFFIX}_workflows.json",
]


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def _cleanup():
    for f in DATA_FILES:
        if os.path.exists(f):
            os.remove(f)


def _captured(fn, *args, **kwargs):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        result = fn(*args, **kwargs)
    return result, buf.getvalue()


class FixedTokenProvider:
    """Answers immediately with a known, fixed token count - same technique
    test_token_budget_charge.py uses, so the charged amount is predictable."""

    def __init__(self, tokens=500):
        self.tokens = tokens

    def supports_tools(self, task_type="general"):
        return True

    def generate_with_tools(self, messages, tool_schemas, task_type="general"):
        return {
            "content": "Plan complete.", "tool_calls": [],
            "provider": "fake", "model": "FakeModel", "tokens_estimate": self.tokens,
        }


class _ExecutorAdapter:
    """Minimal `execute(department, description, task_id=None) -> dict`
    stand-in execute_step() accepts by duck typing - wraps a directly
    constructed DepartmentHeadAgent (so the budget/registry/provider are
    fully controlled, the same isolation test_token_budget_charge.py's own
    `_agent()` helper gives a submitted task) rather than going through the
    real TaskExecutor, which would resolve "engineering_head" via
    core.agent_registry's own factory and silently ignore the budget_manager
    passed here. Mirrors TaskExecutor.execute()'s own summary/status/approved
    shaping exactly, since execute_step() requires a `summary` key to print
    any per-step detail line at all."""

    def __init__(self, agent: DepartmentHeadAgent):
        self.agent = agent

    def execute(self, department, description, task_id=None):
        result = self.agent.run(description, estimated_hours=1.0, task_id=task_id)
        status = result.get("status", "completed")
        summary = (f"{department.title()} team completed task"
                   if status != "escalated"
                   else f"{department.title()} team escalated task: {result.get('analysis', '')}")
        return {**result, "department": department, "status": status,
                "approved": result.get("approved", True), "summary": summary}


def _build_declined_charge_step_result():
    """Drives a real workflow step through a real DepartmentHeadAgent whose
    department budget holds exactly enough for the step's labor charge and
    nothing for its separate token charge. Returns (engine, instance_id,
    step_id, result)."""
    registry = AgentRegistry(data_file=f"data/test_{SUFFIX}_agents.json")
    state = registry.register(AgentProfile(
        agent_id="engineering_head", name="Engineering Head", agent_type="ManagerAgent",
        department="engineering", expertise_areas=["engineering"], skill_level=4,
        capabilities=["execution"], constraints=[], max_concurrent_tasks=3,
    ))
    state.current_workload = 0
    state.learned_preferences = {}
    state.metrics = PerformanceMetrics()

    budgets = BudgetManager(data_file=f"data/test_{SUFFIX}_budgets.json")
    budgets.allocate("engineering", 100)  # exactly enough for 1h * $100/h labor

    agent = DepartmentHeadAgent(
        "engineering", llm_provider=FixedTokenProvider(tokens=500), cost_per_hour=100,
        agent_state_registry=registry, budget_manager=budgets,
        capacity_manager=CapacityManager(registry=registry),
        analytics=PerformanceAnalytics(data_file=f"data/test_{SUFFIX}_metrics.json"),
    )

    engine = WorkflowEngine(data_file=f"data/test_{SUFFIX}_workflows.json")
    template = WorkflowTemplate(
        workflow_id="wf_not_charged_test", name="Not-charged test workflow", description="",
        steps=[WorkflowStep(step_id="build", name="Build", owner_department="engineering")],
    )
    engine.register_template(template)
    instance = engine.create_instance("wf_not_charged_test", {})
    engine.start_instance(instance.instance_id)

    ok = engine.execute_step(instance.instance_id, "build", _ExecutorAdapter(agent))
    assert ok, "sanity: the step must actually execute and complete"

    result = engine.get_instance(instance.instance_id).step_results["build"]
    return engine, instance.instance_id, "build", result


def test_live_step_through_exhausted_token_budget_has_declined_charge():
    """Proves the underlying shape exists in production code before testing
    either renderer against it: a step that really ran, really completed,
    and really had its token charge refused."""
    print_section("1. A Real Workflow Step's Token Charge Can Be Declined")
    _cleanup()
    try:
        _, _, _, result = _build_declined_charge_step_result()
        print(f"  step result: {result}")

        assert result["status"] == "completed", "the work still happened"
        assert result["tokens_used"] == 500
        assert result["token_cost"] == 0.005
        assert result["token_cost_charged"] is False
        assert result["token_budget_note"] is not None
        assert "Insufficient budget" in result["token_budget_note"]
    finally:
        _cleanup()
    print("\n✅ A completed step can carry a genuinely declined token charge")


def test_cli_workflow_status_shows_not_charged_note():
    """main_v2.workflow_status(), pointed (via monkeypatching the module-level
    singleton - the same object init_workflows()/every other workflow_*
    function reads) at an engine holding the real declined-charge step,
    must print the [NOT CHARGED: ...] note, not just the bare dollar figure."""
    print_section("2. CLI `workflow status` Shows [NOT CHARGED: ...] On A Declined Step")
    _cleanup()
    original_engine = main_v2.workflow_engine
    try:
        engine, instance_id, step_id, result = _build_declined_charge_step_result()
        main_v2.workflow_engine = engine

        _, status_output = _captured(main_v2.workflow_status, instance_id)
        print(status_output)

        assert "($0.00500)" in status_output, "the real cost must still be shown"
        assert "[NOT CHARGED: Insufficient budget" in status_output, (
            "pre-fix, this line showed the dollar figure with no indication "
            "the charge was ever refused"
        )
    finally:
        main_v2.workflow_engine = original_engine
        _cleanup()
    print("\n✅ CLI workflow status discloses the declined charge")


def test_cli_workflow_status_omits_note_for_a_real_charge():
    """A step whose token charge actually landed must show no note at all -
    the fix must not render [NOT CHARGED] unconditionally once tokens_used
    is present."""
    print_section("3. CLI `workflow status` Shows No Note For A Real Charge")
    _cleanup()
    original_engine = main_v2.workflow_engine
    try:
        registry = AgentRegistry(data_file=f"data/test_{SUFFIX}_agents.json")
        state = registry.register(AgentProfile(
            agent_id="engineering_head", name="Engineering Head", agent_type="ManagerAgent",
            department="engineering", expertise_areas=["engineering"], skill_level=4,
            capabilities=["execution"], constraints=[], max_concurrent_tasks=3,
        ))
        state.current_workload = 0
        state.learned_preferences = {}
        state.metrics = PerformanceMetrics()
        budgets = BudgetManager(data_file=f"data/test_{SUFFIX}_budgets.json")
        budgets.allocate("engineering", 100000)  # plenty for both labor and tokens
        agent = DepartmentHeadAgent(
            "engineering", llm_provider=FixedTokenProvider(tokens=500), cost_per_hour=100,
            agent_state_registry=registry, budget_manager=budgets,
            capacity_manager=CapacityManager(registry=registry),
            analytics=PerformanceAnalytics(data_file=f"data/test_{SUFFIX}_metrics.json"),
        )
        engine = WorkflowEngine(data_file=f"data/test_{SUFFIX}_workflows.json")
        template = WorkflowTemplate(
            workflow_id="wf_not_charged_test", name="Not-charged test workflow", description="",
            steps=[WorkflowStep(step_id="build", name="Build", owner_department="engineering")],
        )
        engine.register_template(template)
        instance = engine.create_instance("wf_not_charged_test", {})
        engine.start_instance(instance.instance_id)
        engine.execute_step(instance.instance_id, "build", _ExecutorAdapter(agent))

        main_v2.workflow_engine = engine
        _, status_output = _captured(main_v2.workflow_status, instance.instance_id)
        print(status_output)

        assert "($0.00500)" in status_output
        assert "NOT CHARGED" not in status_output
    finally:
        main_v2.workflow_engine = original_engine
        _cleanup()
    print("\n✅ A real charge renders no spurious note")


# --- dashboard.html ---------------------------------------------------

def _dashboard_source() -> str:
    return open(os.path.join(REPO_ROOT, "static", "dashboard.html"), encoding="utf-8").read()


def _node_available() -> bool:
    from shutil import which
    return which("node") is not None


def _render_workflows_via_node(workflows: list) -> str:
    """Runs the real, unmodified loadWorkflows() (plus the helpers it calls:
    escapeHtml, pctClass, bar) under node, with `api()`/`fetch` stubbed to
    hand back a canned /api/workflows payload - same "no JS engine in the
    committed test suite" extraction technique checkpoints 109-111/133 use
    for renderTaskDetail(), extended to loadWorkflows() itself (previously
    only ever regex-checked, never actually executed, because of the
    wireWorkflowCardActions() DOM call at its end - stubbed here via an
    empty querySelectorAll rather than skipped)."""
    import tempfile

    src = _dashboard_source()

    def extract(name):
        m = re.search(rf"(async )?function {name}\(", src)
        assert m, f"{name}() not found in dashboard.html"
        start = m.start()
        i = src.index("{", start)
        depth = 0
        end = None
        while i < len(src):
            if src[i] == "{":
                depth += 1
            elif src[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
            i += 1
        assert end, f"unbalanced braces extracting {name}()"
        return src[start:end]

    script = f"""
const document = {{
  getElementById: (id) => ({{
    set textContent(v) {{}},
    set innerHTML(v) {{ if (id === "workflow-list") global.__captured = v; }},
    set hidden(v) {{}},
  }}),
  querySelectorAll: () => [],
}};
function $(sel) {{ return document.getElementById(sel.replace('#', '')); }}
global.__captured = "";
const wfLogs = {{}};
global.fetch = async (path) => ({{ ok: true, json: async () => ({json.dumps(workflows)}) }});
{extract("escapeHtml")}
{extract("pctClass")}
{extract("bar")}
{extract("api")}
{extract("wireWorkflowCardActions")}
{extract("loadWorkflows")}
loadWorkflows().then(() => process.stdout.write(global.__captured));
"""
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(script)
        path = f.name
    try:
        out = subprocess.run(["node", path], capture_output=True, text=True, check=True)
        return out.stdout
    finally:
        os.remove(path)


def _make_workflow_payload(step_result: dict) -> dict:
    return {
        "instance_id": "wf_not_charged_test_abc123", "workflow_name": "Not-charged test workflow",
        "status": "in_progress", "current_step": "build", "progress": 0.0,
        "created_at": "now", "started_at": "now", "completed_at": None, "error": None,
        "step_statuses": {"build": "completed"},
        "step_results": {"build": step_result},
    }


def test_dashboard_source_checks_token_cost_charged_in_step_line():
    """Pins the fix's presence in the real file: the per-step tokens_used
    block must now reference token_cost_charged, not just tokens_used/
    token_cost, and the existing presence-check guards (checkpoint 111) must
    still be exactly as they were."""
    print_section("4. loadWorkflows()'s Step Line Checks token_cost_charged")

    source = _dashboard_source()
    section = source.split("async function loadWorkflows")[1].split("async function postWorkflow")[0]

    assert 'if ("tokens_used" in result) extra +=' not in section, (
        "regressed: the fix must wrap the tokens_used block in braces to add "
        "the token_cost_charged check, not a bare single-statement if"
    )
    assert 'if ("tokens_used" in result) {' in section
    assert "result.token_cost_charged === false" in section
    assert '"not-charged"' in section
    assert "result.token_budget_note" in section
    # Regression guard (checkpoint 111): the truthy form must not come back.
    assert "if (result.tokens_used)" not in section


def test_dashboard_live_render_shows_not_charged_note():
    print_section("5. Live Node Repro: Declined Step Charge Renders [NOT CHARGED: ...]")
    if not _node_available():
        print("  node not available in this environment - skipping live render, "
              "source check above still covers the fix")
        return

    declined = {
        "summary": "Engineering team completed task", "quality_score": 4.0,
        "tokens_used": 500, "token_cost": 0.005,
        "token_cost_charged": False, "token_budget_note": "Insufficient budget: $0.01 requested, $0.00 available",
    }
    html = _render_workflows_via_node([_make_workflow_payload(declined)])
    print(f"  rendered HTML:\n{html}\n")

    assert "($0.00500)" in html
    assert "[NOT CHARGED: Insufficient budget: $0.01 requested, $0.00 available]" in html
    assert 'class="not-charged"' in html


def test_dashboard_live_render_omits_note_for_a_real_charge():
    print_section("6. Live Node Repro: A Real Charge Renders No Note")
    if not _node_available():
        print("  node not available in this environment - skipping")
        return

    charged = {
        "summary": "Engineering team completed task", "quality_score": 4.0,
        "tokens_used": 500, "token_cost": 0.005, "token_cost_charged": True,
    }
    html = _render_workflows_via_node([_make_workflow_payload(charged)])
    print(f"  rendered HTML:\n{html}\n")

    assert "($0.00500)" in html
    assert "NOT CHARGED" not in html
    assert "not-charged" not in html


def main():
    print("\n" + "=" * 60)
    print("  WORKFLOW STEP [NOT CHARGED] VISIBILITY TEST")
    print("=" * 60)

    test_live_step_through_exhausted_token_budget_has_declined_charge()
    test_cli_workflow_status_shows_not_charged_note()
    test_cli_workflow_status_omits_note_for_a_real_charge()
    test_dashboard_source_checks_token_cost_charged_in_step_line()
    test_dashboard_live_render_shows_not_charged_note()
    test_dashboard_live_render_omits_note_for_a_real_charge()

    print("\n" + "=" * 60)
    print("  ALL TESTS PASSED")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
