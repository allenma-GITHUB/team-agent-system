"""
Web Dashboard - a visual, browser-based view onto the same state the CLI
(main_v2.py) reads and writes. Zero third-party dependencies, per this
project's constraint: the HTTP layer is entirely `http.server`/`socketserver`
(standard library), and the frontend (static/dashboard.html) is plain
HTML/CSS/vanilla JS with no build step and no CDN scripts.

Deliberately thin: every mutation (submitting a task, processing the queue,
advancing/completing/approving/retrying a workflow step) calls straight
into main_v2.py's own submit_task()/process_tasks()/workflow_*() rather
than reimplementing them, so the dashboard and the CLI can never disagree
about what a submit, a process, or a workflow action actually does -
they're the same function reading and writing the same data/*.json files.
Read-only endpoints (status/report) mirror the data main_v2.py's
show_status()/show_report() already print, just returned as JSON instead
of formatted text.
"""
import contextlib
import io
import json
import sys
import threading
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import main_v2
from budgets import budget_manager, capacity_manager
from departments import DepartmentManager
from llm_provider import LLMProvider
from performance import analytics
from strategy import strategic_planner
from workflows import workflow_engine

STATIC_DIR = Path(__file__).parent / "static"
DASHBOARD_HTML_PATH = STATIC_DIR / "dashboard.html"

# Serializes calls that mutate task state (submit/process) AND that redirect
# stdout to capture main_v2's own print()-based trace (see
# _run_capturing_stdout). ThreadingHTTPServer runs one thread per request;
# contextlib.redirect_stdout swaps sys.stdout globally, so two concurrent
# writers would corrupt each other's captured output without this - not a
# hypothetical race, since a browser can fire the "Process Queue" button
# while a submit from another tab is still in flight.
_write_lock = threading.Lock()


def _tasks() -> list:
    main_v2.init_system()
    return json.loads(main_v2.TASKS_FILE.read_text())


def _task_summary(task: dict) -> dict:
    """A task without its (potentially large) result blob, for list views -
    but with the two scalars small enough to scan a whole table of
    (quality_score, token_cost) pulled up to the top level, so the Tasks
    list can show a per-row signal without a click-through to
    /api/tasks/<id> for every row. Same absence-means-never-computed
    convention as the detail view: a task that never executed (queued, or
    escalated before execution) gets neither key, not a zeroed one -
    checkpoint 46/47 already established why that distinction matters.

    Checked by KEY PRESENCE, not truthiness: an attempt that really ran and
    really cost/scored 0.0 (e.g. an LLM call that raised before a single
    token was spent) still has the key in `result`, genuinely computed, and
    must be told apart from a task that never got far enough to compute it
    at all - the same falsy-zero shape checkpoints 99/100/103 each fixed
    elsewhere, caught here too (checkpoint 104).

    Also carries `token_cost_charged`/`token_budget_note` when present, for
    the same reason `show_task()`/`renderTaskDetail()` and `workflow_status()`/
    `loadWorkflows()` already disclose them (checkpoints 45/134): a task's
    token charge is billed separately from its labor charge and can be
    declined even though the task genuinely ran and scored well, and a list
    row showing `token_cost` with no charged flag is indistinguishable from
    one that was actually billed (checkpoint 136)."""
    summary = {k: v for k, v in task.items() if k != "result"}
    result = task.get("result") or {}
    if "quality_score" in result:
        summary["quality_score"] = result["quality_score"]
    if "token_cost" in result:
        summary["token_cost"] = result["token_cost"]
    if "token_cost_charged" in result:
        summary["token_cost_charged"] = result["token_cost_charged"]
    if result.get("token_budget_note"):
        summary["token_budget_note"] = result["token_budget_note"]
    return summary


def _run_capturing_stdout(fn, *args, **kwargs):
    """Run fn under the write lock, returning (return_value, everything it
    printed). main_v2's CLI functions communicate outcomes (escalation
    reasons, per-task pass/fail) via print(), which a plain function call
    would otherwise discard - capturing it is how the dashboard shows the
    same story the terminal would, instead of a thinner one."""
    with _write_lock:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = fn(*args, **kwargs)
        return result, buf.getvalue()


def _parse_bool(value, field_name: str) -> bool:
    """Require a real JSON boolean for a yes/no request field instead of
    coercing whatever was sent.

    Every boolean-flag handler used to do `bool(body.get(key, default))`.
    Python's bool() on any non-empty string - including the string
    "false" - is True, so a client that sent the JSON string "false"
    instead of the JSON boolean false (plausible from a hand-built
    payload, stringified form data, or a script/agent constructing JSON
    from text) got silently treated as "true". For `approved` on
    /api/workflow/approve that means a rejection sent as "false" actually
    approves the step and reports a clean success - the same
    fabricated-confidence shape as this project's signature bug family
    (checkpoints 27/28/34), just via a type-trust gap instead of a
    status-field gap. Rejecting anything that isn't already a real bool
    closes that gap for every caller at once, including a missing key:
    body.get(key, default) hands back `default` itself here, and a
    caller's own True/False default is already a real bool.
    """
    if not isinstance(value, bool):
        raise ValueError(f"{field_name} must be a boolean (true/false), got {value!r}")
    return value


def build_status_payload() -> dict:
    """Mirrors main_v2.show_status(), structured as JSON instead of printed."""
    tasks = _tasks()
    counts = {
        "total": len(tasks),
        "queued": sum(1 for t in tasks if t["status"] == "queued"),
        "completed": sum(1 for t in tasks if t["status"] == "completed"),
        "escalated": sum(1 for t in tasks if t["status"] == "escalated"),
        "failed": sum(1 for t in tasks if t["status"] == "failed"),
    }

    departments = []
    for dept in DepartmentManager.get_departments():
        budget = budget_manager.get_budget(dept)
        snapshot = capacity_manager.snapshot(dept)
        departments.append({
            "name": dept,
            "task_count": sum(1 for t in tasks if t["department"] == dept),
            "budget": None if not budget else {
                "allocated": budget.allocated,
                "spent": budget.spent,
                "reserved": budget.reserved_total(),
                "available": budget.available(),
                "utilization_pct": budget.utilization_pct(),
                "period": budget.period,
                "days_until_rollover": budget.days_until_rollover(),
            },
            "capacity": None if snapshot.total_capacity <= 0 else {
                "agent_count": snapshot.agent_count,
                "workload": snapshot.current_workload,
                "total": snapshot.total_capacity,
                "utilization_pct": snapshot.utilization_pct(),
            },
        })

    return {
        "tasks": counts,
        "llm_provider": LLMProvider().get_status(),
        "departments": departments,
        "over_budget_departments": budget_manager.over_budget_departments(),
    }


def build_report_payload() -> dict:
    """Mirrors main_v2.show_report() (PerformanceAnalytics.generate_report()),
    structured as JSON instead of pre-formatted text."""
    system = analytics.get_system_metrics()
    return {
        "system": asdict(system),
        "top_performers": [
            {"name": name, "value": value}
            for name, value in analytics.get_top_performers("quality", 5)
        ],
        "recommendations": analytics.get_recommendations(budgets=budget_manager),
        "resources": analytics.get_resource_summary(budgets=budget_manager, capacity=capacity_manager),
        "capacity_recommendations": capacity_manager.recommend_actions(),
        "collaboration": analytics.get_collaboration_summary(),
    }


def build_workflow_templates_payload() -> list:
    """Every registered workflow template main_v2.py's `workflow list`
    command already prints (template_id, name, step count, version) - the
    one piece of information the new POST /api/workflow/start route's
    caller needs to know which template_ids are even valid, and had zero
    web consumers for the same reason build_workflows_payload() below
    didn't until it was added: nothing over the wire ever asked.

    `version` was a real WorkflowTemplate field with no reader anywhere
    (CLI or web) until this fix - included here so it's visible somewhere
    at least once, not just defaulted and silently dropped."""
    main_v2.init_workflows()
    return [
        {
            "template_id": template_id,
            "name": factory().name,
            "steps": len(factory().steps),
            "version": factory().version,
        }
        for template_id, factory in main_v2.WORKFLOW_TEMPLATES.items()
    ]


def build_workflows_payload() -> list:
    """Every live workflow instance's status, in the exact per-instance shape
    WorkflowEngine.get_status() has always computed for main_v2.py's CLI
    `workflow status <id>` command - status, progress, current_step,
    step_statuses, step_results, error. That command requires already knowing an
    instance_id (printed once, at `workflow start` time, and nowhere else);
    there has never been a way to list running instances at all, in the CLI
    or over the wire - workflows.py has had zero consumers outside main_v2.py
    since the dashboard was added. Newest first, via list_instances() - the
    same ordering main_v2.py's own `workflow instances` command uses, so the
    two consumers can't drift."""
    main_v2.init_workflows()
    return [workflow_engine.get_status(i.instance_id) for i in workflow_engine.list_instances()]


def build_budget_rollovers_payload(department=None) -> dict:
    """Every recorded BudgetManager.rollover_log entry, newest first - the
    read surface checkpoint 77's own session named and deliberately left
    for later: `days_until_rollover` (in build_status_payload above) shows
    the *upcoming* countdown, but a rollover that already happened was only
    ever visible by reading budget_manager.rollover_log directly or the
    persisted "rollovers" array in data/budgets.json - no CLI command or
    API route surfaced it. Mirrors main_v2.py's `budget history` command
    exactly, both calling straight into rollover_history() so neither can
    drift from the other.

    Checkpoint 120 closed this same disclosure gap for the CLI
    (`budget history`/`budget expenses`): rollover_history() filters
    `department` by plain string equality with no validation, so a typo'd
    or hallucinated name ("Engineering", "marketing_ops") came back with
    the exact same empty list a real, genuinely-unstaffed department
    would. That's why this returns a dict (`{"rollovers": [...]}`) rather
    than the bare list it used to - a "note" key is the only way to carry
    the same disclosure the CLI prints, and a bare array has nowhere to
    put it."""
    payload = {"rollovers": [asdict(r) for r in budget_manager.rollover_history(department)]}
    if department and department not in DepartmentManager.get_departments():
        payload["note"] = (
            f"'{department}' is not a recognized department name - expected "
            f"one of {', '.join(DepartmentManager.get_departments())}. The "
            "result above may just mean the filter doesn't match anything real."
        )
    return payload


def build_budget_expenses_payload(department=None) -> dict:
    """Every recorded BudgetManager.expense_log entry, newest first - the
    read surface budgets.py's recent_expenses() docstring names as the
    "ledger behind the aggregate": /api/report's expense_breakdown already
    shows per-category totals, but which task or agent incurred each
    dollar, and why, had no API route of its own. Mirrors
    build_budget_rollovers_payload() exactly, both calling straight
    through to the BudgetManager method so this can't drift from the
    CLI's `budget expenses` output - the dict shape and disclosure note
    are the same fix, for the same reason."""
    payload = {"expenses": [asdict(e) for e in budget_manager.recent_expenses(department)]}
    if department and department not in DepartmentManager.get_departments():
        payload["note"] = (
            f"'{department}' is not a recognized department name - expected "
            f"one of {', '.join(DepartmentManager.get_departments())}. The "
            "result above may just mean the filter doesn't match anything real."
        )
    return payload


def build_strategy_payload() -> list:
    """Every reallocation StrategicPlanner.propose_reallocations() would
    make right now - the same CEO-level donor-to-recipient signal
    main_v2.py's `strategy` command has printed since strategy.py was
    built, with zero web consumers until now (the same gap shape
    build_workflows_payload() above closed for workflows.py: real logic,
    one CLI consumer, nothing over the wire). Deliberately mirrors the
    CLI's default (no `--apply`) - this is the read-only preview only;
    actually moving budget stays a reviewed CLI action
    (`strategy --apply`), per this project's "safety boundaries enforced
    in code, not convention" rule. Returns an empty list on most days,
    same as propose_reallocations() itself - nothing crossing either
    threshold is the common case, not an error."""
    return [asdict(p) for p in strategic_planner.propose_reallocations()]


class DashboardRequestHandler(BaseHTTPRequestHandler):
    server_version = "TeamAgentDashboard/1.0"

    def log_message(self, fmt, *args):
        # main_v2's own print()s (captured and echoed back in API responses)
        # are the audit trail this tool cares about; the default per-request
        # access log would just be noise on top of it.
        pass

    # ---- response helpers ----

    def _send_json(self, payload, status: int = 200):
        body = json.dumps(payload, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html: str, status: int = 200):
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self):
        """Returns {} for an empty body, a dict for valid JSON, or None for
        malformed JSON (the caller turns that into a 400)."""
        length = int(self.headers.get("Content-Length") or 0)
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

    # ---- routing ----

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/":
            self._send_html(DASHBOARD_HTML_PATH.read_text())
        elif path == "/favicon.ico":
            # Every browser requests this unprompted; a 404 is harmless but
            # noisy in devtools for no reason - a quiet empty response reads
            # cleaner than a JSON 404 body for something nobody sent.
            self.send_response(204)
            self.end_headers()
        elif path == "/api/status":
            self._send_json(build_status_payload())
        elif path == "/api/report":
            self._send_json(build_report_payload())
        elif path == "/api/workflows":
            self._send_json(build_workflows_payload())
        elif path == "/api/workflow-templates":
            self._send_json(build_workflow_templates_payload())
        elif path == "/api/strategy":
            self._send_json(build_strategy_payload())
        elif path == "/api/budget-rollovers":
            department = parse_qs(parsed.query).get("department", [None])[0]
            self._send_json(build_budget_rollovers_payload(department))
        elif path == "/api/budget-expenses":
            department = parse_qs(parsed.query).get("department", [None])[0]
            self._send_json(build_budget_expenses_payload(department))
        elif path == "/api/tasks":
            self._send_json([_task_summary(t) for t in _tasks()])
        elif path.startswith("/api/tasks/"):
            task_id = path.rsplit("/", 1)[-1]
            task = next((t for t in _tasks() if t["id"] == task_id), None)
            if task is None:
                self._send_json({"error": f"Task {task_id} not found"}, status=404)
            else:
                self._send_json(task)
        else:
            self._send_json({"error": f"no such route: GET {path}"}, status=404)

    def do_POST(self):
        path = urlparse(self.path).path
        body = self._read_json_body()
        if body is None:
            self._send_json({"error": "malformed JSON body"}, status=400)
            return

        if path == "/api/submit":
            self._handle_submit(body)
        elif path == "/api/process":
            self._handle_process(body)
        elif path == "/api/agent-run":
            self._handle_agent_run(body)
        elif path == "/api/workflow/start":
            self._handle_workflow_start(body)
        elif path == "/api/workflow/next":
            self._handle_workflow_next(body)
        elif path == "/api/workflow/complete":
            self._handle_workflow_complete(body)
        elif path == "/api/workflow/approve":
            self._handle_workflow_approve(body)
        elif path == "/api/workflow/retry":
            self._handle_workflow_retry(body)
        else:
            self._send_json({"error": f"no such route: POST {path}"}, status=404)

    def _handle_submit(self, body: dict):
        description = (body.get("description") or "").strip()
        if not description:
            self._send_json({"error": "description is required"}, status=400)
            return

        department = body.get("department") or None
        estimated_hours = body.get("estimated_hours")
        if estimated_hours is not None:
            try:
                estimated_hours = float(estimated_hours)
            except (TypeError, ValueError):
                self._send_json({"error": "estimated_hours must be a number"}, status=400)
                return

        task_id, log = _run_capturing_stdout(
            main_v2.submit_task, description, department=department, estimated_hours=estimated_hours)

        if task_id is None:
            # submit_task() itself rejected the request (e.g. negative hours)
            # and printed exactly why - that printed reason IS the error.
            self._send_json({"error": log.strip() or "submission rejected"}, status=400)
            return

        task = next(t for t in _tasks() if t["id"] == task_id)
        self._send_json({"task": task, "log": log}, status=201)

    def _handle_process(self, body: dict):
        try:
            sequential = _parse_bool(body.get("sequential", False), "sequential")
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
            return
        _, log = _run_capturing_stdout(main_v2.process_tasks, parallel=not sequential)
        self._send_json({"tasks": [_task_summary(t) for t in _tasks()], "log": log})

    def _handle_agent_run(self, body: dict):
        """main_v2.py's `agent-run` command - the read-only tool-calling Q&A
        loop (agent_loop.py) - has had zero web consumers since it shipped:
        a human on the dashboard could submit/process tasks but had no way
        to ask the same question the CLI already answers by looking up real
        budgets/capacity/departments/tasks. Mirrors _handle_submit/
        _handle_process: calls straight into main_v2.run_agent() under the
        same stdout-capturing lock so the dashboard shows the exact trace
        (tool calls, answer, any "stopped at iteration limit" warning) the
        CLI would print, rather than a reimplemented summary that could
        drift from it. Nothing here mutates data/*.json - the tools
        run_agent() can call are the same read-only registry build_readonly_
        registry() always builds - so this needs no _write_lock exemption
        and no new state for loadTasks()/loadStatus() to pick up."""
        question = (body.get("question") or "").strip()
        if not question:
            self._send_json({"error": "question is required"}, status=400)
            return

        max_iterations = body.get("max_iterations", 5)
        try:
            max_iterations = int(max_iterations)
        except (TypeError, ValueError):
            self._send_json({"error": f"max_iterations must be a whole number, got {max_iterations!r}"},
                             status=400)
            return
        if max_iterations < 1:
            self._send_json({"error": f"max_iterations must be at least 1, got {max_iterations}"}, status=400)
            return

        try:
            full_output = _parse_bool(body.get("full_output", False), "full_output")
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
            return

        _, log = _run_capturing_stdout(
            main_v2.run_agent, question, max_iterations=max_iterations, full_output=full_output)
        self._send_json({"log": log})

    # ---- workflow mutation routes ----
    #
    # main_v2.py's `workflow start/next/complete/approve/retry` - the only
    # way to actually drive a multi-step business process (feature_request,
    # bug_fix) forward - had zero web routes, even after /api/workflows
    # gave the dashboard read-only visibility into running instances: a
    # human watching the dashboard could see a workflow was stuck awaiting
    # approval and had no way to clear it without dropping to the CLI.
    # Each handler below is the same thin pattern as _handle_submit/
    # _handle_process/_handle_agent_run: validate, call straight into
    # main_v2's own function under the write lock, and return the log it
    # printed plus a fresh get_status() so the dashboard never has to
    # reimplement what either one means.

    def _handle_workflow_start(self, body: dict):
        template_id = (body.get("template_id") or "").strip()
        if not template_id:
            self._send_json({"error": "template_id is required"}, status=400)
            return

        input_data = body.get("input") or {}
        if not isinstance(input_data, dict):
            self._send_json({"error": "input must be an object of key/value pairs"}, status=400)
            return
        input_pairs = [f"{key}={value}" for key, value in input_data.items()]

        instance_id, log = _run_capturing_stdout(main_v2.workflow_start, template_id, input_pairs)
        if instance_id is None:
            # workflow_start() itself rejected an unknown template_id and
            # printed exactly why (including the valid template list) -
            # that printed reason IS the error, same convention as
            # _handle_submit's "submission rejected" path.
            self._send_json({"error": log.strip() or "could not start workflow"}, status=400)
            return

        self._send_json({"instance": workflow_engine.get_status(instance_id), "log": log}, status=201)

    def _require_instance_id(self, body: dict):
        """Returns (instance_id, None) or (None, error_message)."""
        instance_id = (body.get("instance_id") or "").strip()
        if not instance_id:
            return None, "instance_id is required"
        return instance_id, None

    def _handle_workflow_next(self, body: dict):
        instance_id, error = self._require_instance_id(body)
        if error:
            self._send_json({"error": error}, status=400)
            return

        _, log = _run_capturing_stdout(main_v2.workflow_next, instance_id)
        status = workflow_engine.get_status(instance_id)
        if status is None:
            self._send_json({"error": log.strip() or f"no such workflow instance: {instance_id}"}, status=404)
            return
        self._send_json({"instance": status, "log": log})

    def _handle_workflow_complete(self, body: dict):
        instance_id, error = self._require_instance_id(body)
        if error:
            self._send_json({"error": error}, status=400)
            return
        step_id = (body.get("step_id") or "").strip()
        if not step_id:
            self._send_json({"error": "step_id is required"}, status=400)
            return

        _, log = _run_capturing_stdout(main_v2.workflow_complete, instance_id, step_id)
        status = workflow_engine.get_status(instance_id)
        if status is None:
            self._send_json({"error": log.strip() or f"no such workflow instance: {instance_id}"}, status=404)
            return
        self._send_json({"instance": status, "log": log})

    def _handle_workflow_approve(self, body: dict):
        instance_id, error = self._require_instance_id(body)
        if error:
            self._send_json({"error": error}, status=400)
            return
        step_id = (body.get("step_id") or "").strip()
        approver_id = (body.get("approver_id") or "").strip()
        if not step_id or not approver_id:
            self._send_json({"error": "step_id and approver_id are required"}, status=400)
            return
        try:
            approved = _parse_bool(body.get("approved", True), "approved")
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
            return

        _, log = _run_capturing_stdout(
            main_v2.workflow_approve, instance_id, step_id, approver_id, approved)
        status = workflow_engine.get_status(instance_id)
        if status is None:
            self._send_json({"error": log.strip() or f"no such workflow instance: {instance_id}"}, status=404)
            return
        self._send_json({"instance": status, "log": log})

    def _handle_workflow_retry(self, body: dict):
        instance_id, error = self._require_instance_id(body)
        if error:
            self._send_json({"error": error}, status=400)
            return

        _, log = _run_capturing_stdout(main_v2.workflow_retry, instance_id)
        status = workflow_engine.get_status(instance_id)
        if status is None:
            self._send_json({"error": log.strip() or f"no such workflow instance: {instance_id}"}, status=404)
            return
        self._send_json({"instance": status, "log": log})


def run(port: int = 8765, bind: str = "127.0.0.1"):
    main_v2.init_system()
    server = ThreadingHTTPServer((bind, port), DashboardRequestHandler)
    actual_port = server.server_address[1]
    print(f"Team Agent System dashboard: http://{bind}:{actual_port}/  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    run(port=int(sys.argv[1]) if len(sys.argv) > 1 else 8765)
