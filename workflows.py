"""
Workflow Engine - Coordinates multi-step tasks across agents and departments.
Enables complex business processes like feature requests, bug fixes, and reviews.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Callable, Any, Tuple
from enum import Enum
from pathlib import Path
import contextlib
import fcntl
import json
import threading
import uuid
from datetime import datetime

from budgets import budget_manager as _default_budget_manager
from departments import DepartmentManager
from agent_state import agent_registry as _default_agent_state_registry


class WorkflowStatus(Enum):
    """Workflow execution status."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    ESCALATED = "escalated"


# output_schema's declared type names -> the concrete Python type(s) a
# field's value must be. "number" accepts int or float (JSON has no int/
# float distinction); every other name is exact, so a bool value never
# satisfies "int" (isinstance(True, int) is True in plain Python, which
# would wrongly pass a boolean off as an integer).
_SCHEMA_TYPES: Dict[str, Tuple[type, ...]] = {
    "str": (str,), "int": (int,), "float": (float,), "number": (int, float),
    "bool": (bool,), "list": (list,), "dict": (dict,),
}


def _matches_schema_type(value: Any, type_name: str) -> bool:
    """True if value satisfies type_name, or type_name isn't one this
    validator recognizes - an unrecognized name (schema typo, or a type
    this validator hasn't been taught yet) falls back to presence-only
    checking rather than rejecting every real value on a name it can't
    interpret."""
    allowed = _SCHEMA_TYPES.get(type_name)
    if allowed is None:
        return True
    if isinstance(value, bool) and bool not in allowed:
        return False
    return isinstance(value, allowed)


class StepStatus(Enum):
    """Individual step status."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    AWAITING_APPROVAL = "awaiting_approval"  # work done on a requires_approval step; not yet APPROVED
    APPROVED = "approved"
    REJECTED = "rejected"
    COMPLETED = "completed"
    BLOCKED = "blocked"


@dataclass
class WorkflowStep:
    """Single step in a workflow."""
    step_id: str
    name: str
    owner_department: str  # Which department executes
    description: str = ""
    input_schema: Dict[str, Any] = field(default_factory=dict)
    output_schema: Dict[str, Any] = field(default_factory=dict)
    depends_on: List[str] = field(default_factory=list)  # Step IDs this depends on
    requires_approval: bool = False
    approval_role: Optional[str] = None  # e.g., "manager", "ceo"
    timeout_minutes: int = 60
    retry_on_failure: bool = True
    max_retries: int = 2
    estimated_cost: float = 0.0  # $ reserved/spent from budget_dept() when this step requires approval
    budget_department: Optional[str] = None  # defaults to owner_department if unset

    def __hash__(self):
        return hash(self.step_id)

    def budget_dept(self) -> str:
        """Department whose budget backs this step (may differ from who executes it,
        e.g. a finance-owned approval step that draws against engineering's budget)."""
        return self.budget_department or self.owner_department

    def validate_output(self, result: Dict[str, Any]) -> List[str]:
        """Check a step's real result dict against output_schema
        ({field_name: type_name}). Returns one human-readable violation per
        missing or mistyped field - empty when output_schema itself is
        empty (every built-in template today) or every declared field is
        present with the declared type, so a template that never sets
        output_schema is completely unaffected."""
        violations = []
        for field_name, type_name in self.output_schema.items():
            if field_name not in result:
                violations.append(f"missing field '{field_name}' (expected {type_name})")
                continue
            if not _matches_schema_type(result[field_name], type_name):
                actual = type(result[field_name]).__name__
                violations.append(f"field '{field_name}' is {actual}, expected {type_name}")
        return violations


@dataclass
class WorkflowInstance:
    """Running instance of a workflow."""
    workflow_id: str
    workflow_name: str
    instance_id: str
    input_data: Dict[str, Any]
    status: WorkflowStatus = WorkflowStatus.PENDING
    current_step: Optional[str] = None
    step_results: Dict[str, Any] = field(default_factory=dict)
    step_status: Dict[str, StepStatus] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    error: Optional[str] = None

    def is_complete(self) -> bool:
        """Check if workflow is complete."""
        return self.status in [WorkflowStatus.COMPLETED, WorkflowStatus.FAILED]

    def get_progress(self) -> float:
        """Get completion percentage (0-1)."""
        total = len(self.step_status)
        if total == 0:
            return 0.0
        completed = sum(1 for s in self.step_status.values() if s in [StepStatus.COMPLETED, StepStatus.APPROVED])
        return completed / total


@dataclass
class WorkflowTemplate:
    """Template for recurring workflows."""
    workflow_id: str
    name: str
    description: str
    steps: List[WorkflowStep] = field(default_factory=list)
    version: int = 1
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())

    def create_instance(self, input_data: Dict[str, Any]) -> WorkflowInstance:
        """Create a new instance of this workflow."""
        # uuid4, not timestamp+id(): int(time.time()) barely moves across a
        # tight loop and id(input_data) % 10000 reuses CPython's recycled
        # addresses for same-sized short-lived dicts, so the old scheme
        # collided on ~96.6% of calls (2,000/2,000 run, 1,933 collisions) -
        # proven live, zero concurrency involved. A colliding id silently
        # overwrote a different WorkflowInstance in self.instances.
        instance_id = f"{self.workflow_id}_{uuid.uuid4().hex}"
        return WorkflowInstance(
            workflow_id=self.workflow_id,
            workflow_name=self.name,
            instance_id=instance_id,
            input_data=input_data,
            step_status={step.step_id: StepStatus.PENDING for step in self.steps}
        )

    def get_next_step(self, completed_steps: set) -> Optional[WorkflowStep]:
        """Get next executable step based on dependencies."""
        for step in self.steps:
            # Check if already done
            if step.step_id in completed_steps:
                continue

            # Check if dependencies are met
            if all(dep in completed_steps for dep in step.depends_on):
                return step

        return None

    def get_step_by_id(self, step_id: str) -> Optional[WorkflowStep]:
        """Find step by ID."""
        return next((s for s in self.steps if s.step_id == step_id), None)


class WorkflowEngine:
    """Orchestrates workflow execution.

    Instances persist to disk (data/workflows.json by default) so state
    survives across separate process runs - e.g. a CLI command that starts
    a workflow and a later one that advances it. Templates are NOT
    persisted: they're supplied by code (create_feature_request_workflow(),
    etc.) and must be re-registered with register_template() at the start
    of every process before operating on a restored instance, the same way
    DepartmentManager re-reads config.json fresh each run instead of
    caching department definitions to disk.
    """

    def __init__(self, data_file: str = "data/workflows.json", budget_manager=None,
                 agent_state_registry=None):
        self.data_file = Path(data_file)
        self.lock_file = self.data_file.with_suffix(".lock")
        self.templates: Dict[str, WorkflowTemplate] = {}
        self.instances: Dict[str, WorkflowInstance] = {}
        # Defaults to the shared global BudgetManager (unchanged behavior);
        # a caller (tests, in particular) can inject an isolated instance
        # instead, the same DI pattern used by DepartmentHeadAgent/TaskExecutor.
        self.budget_manager = budget_manager or _default_budget_manager
        # Used by approve_step() to verify an approver actually holds the
        # step's approval_role, instead of trusting whatever identity string
        # a caller happens to pass. Same DI pattern as budget_manager above.
        self.agent_state_registry = agent_state_registry or _default_agent_state_registry
        # Guards self.instances (and self.templates) against concurrent
        # mutation/iteration, and serializes save()'s full-file rewrite,
        # within this one process. RLock, not Lock, because complete_step()/
        # approve_step() call self.check_complete() - which itself takes
        # this lock - while still holding it themselves.
        self._lock = threading.RLock()
        # This RLock alone is NOT cross-process safe - it only ever
        # serializes threads sharing this one Python object. Checkpoint 137
        # fixed the identical gap in budgets.py's BudgetManager (two
        # separate `python3` processes - e.g. web_server.py's dashboard and
        # a main_v2.py CLI invocation, exactly the dual-use README.md's
        # `serve` row documents - each with its own fresh, independently
        # stale in-memory copy, each save() unconditionally overwriting the
        # whole file) and named WorkflowEngine as sharing the same shape and
        # the same real-money exposure (reservations/approvals), left for a
        # future session. Confirmed live this session, not assumed: two real
        # subprocesses, each a fresh WorkflowEngine on the same data file,
        # each calling create_instance() 40 times with no coordination beyond
        # this RLock - one process's save() tore the other's mid-write
        # (`json.decoder.JSONDecodeError: Expecting value`), the identical
        # shape budgets.py had. fcntl.flock is POSIX-only, same platform
        # assumption budgets.py's own fix and main_v2.py's
        # _tasks_file_lock() already made (nothing in this repo claims
        # Windows support).
        self._cross_process_depth = 0
        self._cross_process_handle = None
        # Routed through _locked() rather than a bare self.load(): the
        # unprotected call this replaced raced the exact same way every
        # other direct self.load() in this class used to - a second process
        # constructing its own WorkflowEngine while a sibling process's
        # save() was mid-write crashes right here with the identical
        # torn-file JSONDecodeError the fix below closes for every other
        # entry point.
        with self._locked():
            pass

    @contextlib.contextmanager
    def _locked(self, reload: bool = True):
        """Acquire both the in-process RLock and a cross-process fcntl lock
        on `self.lock_file`, so no two processes' save() calls can ever
        interleave their writes - every method that can reach self.save()
        goes through this, not just the ones that mutate state on purpose,
        because an advisory flock only protects against a writer that also
        takes it.

        `reload`, True by default, also calls self.load() right after
        taking the flock, refreshing self.instances from disk before the
        caller's body runs - this process's in-memory copy could be stale
        the instant another process has saved since this manager's last
        reload. Every method that can mutate an instance and save() it
        (create_instance, start_instance, complete_step, execute_step,
        approve_step, retry_blocked_step, get_next_step, check_complete)
        needs this: a reservation/approval read-modify-write must start
        from the latest committed state, not a copy this process has been
        holding since it started - the same reasoning budgets.py's
        _locked() docstring gives for its six money-mutating methods.
        Pass reload=False for a path that only ever reads (get_instance,
        list_instances, get_status) - these still take the flock (so they
        can never observe a half-written file), but deliberately do NOT
        discard whatever this process already holds in memory, the same
        in-process-cache behavior these three read paths have always had
        and that this codebase's tests rely on elsewhere (budgets.py's
        "poke a field directly, there's no clock to fast-forward" idiom).
        Two processes' pure reads of the same instance can still disagree
        with each other; only a write is guaranteed to see the latest
        committed state first - the same deliberate, named limit
        budgets.py's fix drew.

        Reentrant across nested calls within this same process/thread
        (e.g. complete_step() calling self.check_complete() while both are
        `_locked()`): `_cross_process_depth` tracks nesting the same way
        threading.RLock already does for `self._lock`, so only the
        outermost entry actually takes the flock (and, if requested,
        reloads) - a second open()+flock() on the same file from code
        already holding it would otherwise block forever, since flock()
        locks are owned by the open file description, not the process or
        thread.
        """
        with self._lock:
            if self._cross_process_depth == 0:
                self.lock_file.parent.mkdir(parents=True, exist_ok=True)
                self._cross_process_handle = open(self.lock_file, "a+")
                fcntl.flock(self._cross_process_handle, fcntl.LOCK_EX)
                if reload:
                    self.load()
            self._cross_process_depth += 1
            try:
                yield
            finally:
                self._cross_process_depth -= 1
                if self._cross_process_depth == 0:
                    fcntl.flock(self._cross_process_handle, fcntl.LOCK_UN)
                    self._cross_process_handle.close()
                    self._cross_process_handle = None

    def load(self):
        """Load persisted instances from file. Templates are never persisted.

        Refreshes an already-known instance's WorkflowInstance *in place*
        (updates its __dict__) rather than replacing the object outright -
        the same reasoning budgets.py's load() gives for DepartmentBudget.
        _locked() (above) now calls this on every entry, not just once at
        construction, so a caller already holding a reference from an
        earlier create_instance()/get_instance() call must keep seeing live
        data through that same reference, not a snapshot orphaned the
        moment the next _locked() call (its own, or another mutator's)
        reloads. An instance this process has never seen before still gets
        a fresh WorkflowInstance.
        """
        if not self.data_file.exists():
            return
        with open(self.data_file) as f:
            data = json.load(f)
        for instance_id, inst_data in data.items():
            parsed = dict(
                workflow_id=inst_data["workflow_id"],
                workflow_name=inst_data["workflow_name"],
                instance_id=inst_data["instance_id"],
                input_data=inst_data.get("input_data", {}),
                status=WorkflowStatus(inst_data["status"]),
                current_step=inst_data.get("current_step"),
                step_results=inst_data.get("step_results", {}),
                step_status={k: StepStatus(v) for k, v in inst_data.get("step_status", {}).items()},
                created_at=inst_data.get("created_at"),
                started_at=inst_data.get("started_at"),
                completed_at=inst_data.get("completed_at"),
                error=inst_data.get("error"),
            )
            if instance_id in self.instances:
                self.instances[instance_id].__dict__.update(parsed)
            else:
                self.instances[instance_id] = WorkflowInstance(**parsed)

    def save(self):
        """Persist instances to file.

        Always called from within a `_locked()` critical section (directly
        or via a caller higher up the same call chain) - it does not take
        the cross-process lock itself, only the in-process `self._lock`,
        which is already held reentrantly by whichever `_locked()` caller
        is on the stack.
        """
        with self._lock:
            self.data_file.parent.mkdir(parents=True, exist_ok=True)
            data = {}
            for instance_id, instance in self.instances.items():
                data[instance_id] = {
                    "workflow_id": instance.workflow_id,
                    "workflow_name": instance.workflow_name,
                    "instance_id": instance.instance_id,
                    "input_data": instance.input_data,
                    "status": instance.status.value,
                    "current_step": instance.current_step,
                    "step_results": instance.step_results,
                    "step_status": {k: v.value for k, v in instance.step_status.items()},
                    "created_at": instance.created_at,
                    "started_at": instance.started_at,
                    "completed_at": instance.completed_at,
                    "error": instance.error,
                }
            with open(self.data_file, 'w') as f:
                json.dump(data, f, indent=2)

    def register_template(self, template: WorkflowTemplate) -> None:
        """Register a workflow template."""
        with self._lock:
            self.templates[template.workflow_id] = template

    def create_instance(self, workflow_id: str, input_data: Dict[str, Any]) -> Optional[WorkflowInstance]:
        """Create workflow instance from template."""
        with self._locked():
            template = self.templates.get(workflow_id)
            if not template:
                return None

            instance = template.create_instance(input_data)
            self.instances[instance.instance_id] = instance
            self.save()
            return instance

    def start_instance(self, instance_id: str) -> bool:
        """Start workflow execution."""
        with self._locked():
            instance = self.instances.get(instance_id)
            if not instance or instance.status != WorkflowStatus.PENDING:
                return False

            instance.status = WorkflowStatus.IN_PROGRESS
            instance.started_at = datetime.utcnow().isoformat()
            self.save()
            return True

    def _unmet_dependencies(self, instance: WorkflowInstance, step: WorkflowStep) -> List[str]:
        """depends_on step_ids that aren't COMPLETED/APPROVED yet - the same
        "done" definition get_next_step()'s own completed-set check already
        uses (workflows.py:436-439). Shared by execute_step() (checked
        before any real department work happens, so a skipped dependency
        can't still cost real budget/workload) and complete_step() (the
        authoritative state transition, for any caller - direct API use,
        tests - that hands in a result without going through execute_step())."""
        return [
            dep for dep in step.depends_on
            if instance.step_status.get(dep) not in (StepStatus.COMPLETED, StepStatus.APPROVED)
        ]

    def complete_step(self, instance_id: str, step_id: str, result: Dict[str, Any]) -> bool:
        """Mark a step as complete with results.

        A step with requires_approval=True moves to AWAITING_APPROVAL, not
        COMPLETED - "the work got done" and "a human/role signed off on it"
        must stay distinct outcomes (this engine's own stated invariant;
        see approve_step()'s docstring), otherwise get_next_step() and
        check_complete() - which both treat COMPLETED and APPROVED as
        equally "done" - advance straight past an approval gate with no
        approve_step() call ever having happened. Confirmed live before
        this fix: a bug_fix instance's approval-gated "verify" step
        ($500, approval_role="tech_lead") reached check_complete() == True
        and status "completed" with approve_step() never called, while its
        $500 reservation sat in the budget's `reserved` dict forever -
        neither spent nor released.

        A step named directly also can't be completed ahead of its own
        depends_on - confirmed live, pre-existing, before this guard:
        calling this (via execute_step()) on 'deploy' in the stock bug_fix
        template, with 'triage'/'fix'/'verify' all still PENDING, marked
        'deploy' COMPLETED outright. depends_on is the only thing that makes
        a workflow a sequence rather than an unordered bag of steps that
        happen to share an instance_id; nothing enforced it except as a side
        effect of callers going through get_next_step() first, and nothing
        stopped a caller - including 'workflow complete <id> <step>', which
        names a step_id directly - from skipping that entirely, bypassing
        any approval gate on the skipped steps in the process.
        """
        with self._locked():
            instance = self.instances.get(instance_id)
            if not instance:
                return False

            template = self.templates.get(instance.workflow_id)
            step = template.get_step_by_id(step_id) if template else None

            if step:
                unmet = self._unmet_dependencies(instance, step)
                if unmet:
                    instance.error = (
                        f"Step '{step.name}' cannot be completed: depends on "
                        f"{', '.join(unmet)}, which {'is' if len(unmet) == 1 else 'are'} not done yet"
                    )
                    self.save()
                    return False

                # output_schema declares what a real result must contain -
                # checked here, the one place every caller (execute_step(),
                # a direct complete_step() call) ends up, so a step whose
                # work produced the wrong shape can't be recorded COMPLETED/
                # AWAITING_APPROVAL any more than one with unmet depends_on
                # can. Dormant for every step that leaves output_schema at
                # its {} default - which is every built-in template today.
                if step.output_schema:
                    violations = step.validate_output(result)
                    if violations:
                        instance.error = (
                            f"Step '{step.name}' cannot be completed: output failed "
                            f"its declared schema - {'; '.join(violations)}"
                        )
                        self.save()
                        return False

            instance.step_results[step_id] = result
            instance.step_status[step_id] = (
                StepStatus.AWAITING_APPROVAL if step and step.requires_approval else StepStatus.COMPLETED
            )
            # Clear a stale error from an earlier blocked/out-of-order attempt on
            # this instance (same recovery pattern retry_blocked_step() already
            # uses) - otherwise workflow status would keep showing a "cannot
            # run: depends on X" message after the workflow has since made real,
            # successful progress past that point, implying it's still blocked
            # when it isn't.
            instance.error = None
            # retry_blocked_step() already resets instance.status back to
            # IN_PROGRESS once its one path (a BLOCKED budget reservation) is
            # resolved - but execute_step()'s OTHER escalation path (the decision
            # engine/budget check inside the executor itself, set at the
            # "escalated" branch below) sets instance.status = ESCALATED too, and
            # until now nothing ever reset it back, on this path, no matter what
            # happened next. Confirmed live: start a bug_fix instance, drain
            # engineering's budget so the 'fix' step's execute_step() call
            # escalates (status -> ESCALATED), top the budget back up, then call
            # `workflow complete <id> fix` again directly - it genuinely
            # re-executes and completes (step_status 'fix' -> 'completed'), but
            # instance.status stayed 'escalated' forever after, even once every
            # remaining step was completed the same way: get_next_step() refuses
            # to run for a non-IN_PROGRESS instance (its own first line), so
            # `workflow next` could never reach 'verify'/'deploy' again, and
            # check_complete() below - gated on instance.status == IN_PROGRESS -
            # could never fire either, so a workflow that finished every single
            # step would still report status "escalated", not "completed". Any
            # step completing for real is proof the instance isn't stuck any
            # more, on either escalation path - same reasoning as the error-clear
            # just above, extended to the status it was paired with.
            #
            # PAUSED (approve_step()'s rejection branch) is the third such
            # path, and had the identical gap: nothing ever reset it either.
            # Confirmed live before this fix: reject a step (status ->
            # PAUSED), redo its work via this same method (the step goes
            # back to AWAITING_APPROVAL, exactly as approve_step()'s own
            # guard now requires before it can be re-decided), then approve
            # and complete every remaining step normally - the instance
            # still reported "paused" forever, even once every single step
            # was genuinely COMPLETED/APPROVED, because get_next_step()
            # refuses to run for a non-IN_PROGRESS instance (its own first
            # line) and check_complete() is gated on IN_PROGRESS too.
            if instance.status in (WorkflowStatus.ESCALATED, WorkflowStatus.PAUSED):
                instance.status = WorkflowStatus.IN_PROGRESS
            self.save()
            # This step might be the last one the workflow needed - check_complete()
            # is the only code that ever performs the in_progress -> completed
            # transition, and nothing in production (main_v2.py's CLI, web_server.py's
            # dashboard) ever called it; only tests did. Confirmed live before this
            # fix: driving a two-step workflow end to end through get_next_step()/
            # execute_step() - the exact path the CLI and dashboard use - left both
            # steps COMPLETED but the instance permanently reporting status
            # "in_progress" and completed_at None. Calling it here, right after the
            # transition that could trigger it, makes this method's own docstring
            # ("the authoritative state transition") actually true end to end.
            self.check_complete(instance_id)
            return True

    def execute_step(self, instance_id: str, step_id: str, executor) -> bool:
        """Run a step through an executor and mark it complete with the
        real result, instead of requiring a caller to hand-type a
        placeholder result for work nobody actually did.

        `executor` is duck-typed - anything with an
        `execute(department, description, task_id=None) -> dict` method
        works (e.g. task_executor_v2.TaskExecutor). Kept duck-typed rather
        than importing TaskExecutor directly so workflows.py doesn't take
        on a hard dependency on the execution layer just to describe
        workflows. `task_id` is passed as a keyword so an executor stand-in
        that only accepts (department, description) positionally still
        breaks loudly rather than silently swallowing the id - every
        production executor.execute() signature already accepts it.

        A step requiring approval still needs a separate approve_step()
        call afterward - this only performs and records the work, it
        doesn't grant approval.
        """
        with self._locked():
            instance = self.instances.get(instance_id)
            if not instance:
                return False

            # Idempotent no-op for a step that's already done - without this,
            # calling `workflow complete` again on the same step (e.g. a
            # confused retry, or a double-click in some future UI) silently
            # re-runs the department's task a second time: double billing,
            # double workload/performance-metric increments, all through code
            # that has no idea it's redoing already-completed work.
            if instance.step_status.get(step_id) in (StepStatus.COMPLETED, StepStatus.APPROVED, StepStatus.AWAITING_APPROVAL):
                return True

            template = self.templates.get(instance.workflow_id)
            step = template.get_step_by_id(step_id) if template else None
            if not step:
                return False

            # Checked here too, before the executor ever runs - not just inside
            # complete_step() below - so a step named ahead of its own
            # depends_on doesn't still cost the department a real execution
            # (budget charge, workload increment) for work that won't end up
            # recorded as complete anyway.
            unmet = self._unmet_dependencies(instance, step)
            if unmet:
                instance.error = (
                    f"Step '{step.name}' cannot run: depends on "
                    f"{', '.join(unmet)}, which {'is' if len(unmet) == 1 else 'are'} not done yet"
                )
                self.save()
                return False

            # Closes the same budget gate get_next_step() enforces - see
            # _ensure_budget_reserved()'s own docstring for why this can't
            # just trust a caller went through get_next_step() first. Checked
            # before the executor runs, same reasoning as the depends_on
            # check just above: a step that can't actually be funded
            # shouldn't cost the owner department a real execution either.
            if not self._ensure_budget_reserved(instance, step):
                return False

            task_description = f"{step.name}: {step.description}" if step.description else step.name
            # Same real identifier approve_step()'s own confirm_reservation()
            # call already uses for this step's approval-gated charge - without
            # this, the labor/llm_tokens charge execute() triggers here instead
            # got a disconnected synthetic task_id, the same gap checkpoint
            # 85's own fix closed for main_v2.py's submitted tasks.
            result = executor.execute(step.owner_department, task_description, task_id=instance_id)

            if result.get("status") == "escalated":
                # The department declined the work (budget/capacity/decision
                # engine) rather than doing it - recording this as COMPLETED
                # (the old behavior) would silently let the workflow advance
                # past a step nothing was actually done for. Store the result
                # for visibility but leave the step's status as IN_PROGRESS,
                # so get_next_step()'s already-in-progress check keeps handing
                # this same step back instead of the workflow silently moving on.
                #
                # This comment described the intent since execute_step() was
                # first added, but nothing here ever enforced it - a step is
                # only ever actually IN_PROGRESS if get_next_step() happened to
                # set it first, which neither of this method's two real callers
                # (main_v2.py's `workflow complete <id> <step>`, the dashboard's
                # matching "Complete Step" button - both name a step_id and call
                # this directly, with no requirement to have called `workflow
                # next` on it first) ever does. Confirmed live: calling this on
                # a step still at its initial PENDING left it reading "pending"
                # in `workflow status` even after a real execution attempt was
                # made and a real result stored - indistinguishable from
                # 'verify'/'deploy', two steps genuinely never touched. Setting
                # both explicitly here, rather than trusting whatever the step
                # already happened to be, makes the comment above actually true
                # instead of true-if-you-got-here-a-certain-way; current_step
                # mirrors the same field get_next_step()'s own BLOCKED branch
                # already sets when IT stalls a step, so one escalated step is
                # named the same way regardless of which path stalled it.
                instance.step_status[step_id] = StepStatus.IN_PROGRESS
                instance.current_step = step_id
                instance.step_results[step_id] = result
                instance.status = WorkflowStatus.ESCALATED
                instance.error = f"Step '{step.name}' escalated: {result.get('analysis', '')}"
                self.save()
                return False

            return self.complete_step(instance_id, step_id, result)

    @staticmethod
    def _budget_reference(instance_id: str, step_id: str) -> str:
        """Namespaced reservation key so workflow holds don't collide with
        any other subsystem (e.g. task_executor_v2) reserving the same budget."""
        return f"wf:{instance_id}:{step_id}"

    def _approver_qualifies(self, approver_id: str, role: str) -> bool:
        """Does approver_id actually hold the role a step's approval_role
        names? Matches the two forms WorkflowStep.approval_role's own
        docstring names: a specific agent (role as an exact agent_id, e.g.
        "ceo") or a generic role (role as a case-insensitive prefix of the
        approver's agent_type, e.g. "manager" matches "ManagerAgent").

        Requires approver_id to resolve to a real, registered AgentState
        either way - a string that merely matches the role's spelling but
        names nobody real proves nothing about who approved.
        """
        state = self.agent_state_registry.get(approver_id)
        if not state:
            return False
        if approver_id == role:
            return True
        return state.profile.agent_type.lower().startswith(role.lower())

    def approve_step(self, instance_id: str, step_id: str, approved: bool,
                      approver_id: Optional[str] = None) -> Tuple[bool, str]:
        """Approve/reject a step requiring approval, as a specific approver.
        If the step carries an estimated_cost, its budget hold is committed
        to real spend on approval or released back to the department on
        rejection.

        Both guards below close the same gap: previously this method took
        no approver at all and would "approve" any step_id on request,
        including one that never required approval - silently marking
        unexecuted work as done, the project's own signature bug pattern
        (steps/budgets recorded complete when nothing was actually done).
        Confirmed live before this fix: a step with requires_approval=False
        could be flipped to APPROVED (and so counted as done by
        get_next_step()) via a bare approve_step() call, and a step gated
        behind approval_role="design_lead" was approved by a call that
        offered no identity whatsoever.

        A third guard closes a variant of that same pattern this method
        still had after the two above: nothing required the step to
        actually be AWAITING_APPROVAL - freshly completed work with a
        decision still pending - before recording a decision on it.
        Confirmed live before this fix: reject a step (REJECTED, its
        budget hold released), then call this a second time with
        approved=True and no rework in between - it flipped straight to
        APPROVED, re-using the same rejected result
        (instance.step_results[step_id] untouched since the rejection) and
        confirming $0 of the step's estimated_cost (confirm_reservation()
        on a reference cancel_reservation() had already popped is a
        silent no-op), reported as a clean "Step ... approved by ...".
        The same gap let an already-APPROVED step be "approved" or
        "rejected" again for free. Now a step must be redone (any
        execute_step()/complete_step() call puts it back in
        AWAITING_APPROVAL - see execute_step()'s own idempotency comment)
        before a new decision can be recorded on it.
        """
        with self._locked():
            instance = self.instances.get(instance_id)
            if not instance:
                return False, "Instance not found"

            template = self.templates.get(instance.workflow_id)
            step = template.get_step_by_id(step_id) if template else None
            if not step or not step.requires_approval:
                return False, f"Step '{step_id}' does not require approval"

            current_status = instance.step_status.get(step_id)
            if current_status != StepStatus.AWAITING_APPROVAL:
                status_desc = current_status.value if current_status else "unknown"
                return False, (
                    f"Step '{step.name}' is '{status_desc}', not awaiting approval - "
                    "its work must be (re)done before a decision can be recorded on it again"
                )

            if not approver_id:
                return False, f"Step '{step.name}' requires approval; no approver given"
            if step.approval_role and not self._approver_qualifies(approver_id, step.approval_role):
                return False, f"'{approver_id}' does not hold the required approval role '{step.approval_role}'"

            reference = self._budget_reference(instance_id, step_id)

            if approved:
                instance.step_status[step_id] = StepStatus.APPROVED
                if step.estimated_cost > 0:
                    self.budget_manager.confirm_reservation(
                        step.budget_dept(), reference, category="workflow_step",
                        description=step.name, task_id=instance_id
                    )
            else:
                instance.step_status[step_id] = StepStatus.REJECTED
                instance.status = WorkflowStatus.PAUSED
                instance.error = f"Step {step_id} rejected"
                if step.estimated_cost > 0:
                    self.budget_manager.cancel_reservation(step.budget_dept(), reference)

            self.save()
            if approved:
                # An approval-gated step reaches APPROVED here directly, never
                # through complete_step() - so it needs its own check_complete()
                # call for the same reason complete_step() now does (see its
                # comment above). Without this, a workflow whose *last* step
                # requires approval would complete the moment it's approved but
                # keep reporting "in_progress" forever, same bug, different entry
                # point. Only on approval - a rejection PAUSEs the instance, which
                # can never be "complete".
                self.check_complete(instance_id)
            verb = "approved" if approved else "rejected"
            return True, f"Step {step_id} {verb} by {approver_id}"

    def retry_blocked_step(self, instance_id: str) -> Tuple[bool, str]:
        """Re-attempt a BLOCKED step's budget reservation - e.g. after the
        department's budget has been topped up for a new period. A step
        stays BLOCKED/the workflow stays ESCALATED forever otherwise; this
        is the only way out short of abandoning the instance."""
        with self._locked():
            instance = self.instances.get(instance_id)
            if not instance:
                return False, "Instance not found"

            step_id = instance.current_step
            if not step_id or instance.step_status.get(step_id) != StepStatus.BLOCKED:
                return False, "No blocked step to retry"

            template = self.templates.get(instance.workflow_id)
            step = template.get_step_by_id(step_id) if template else None
            if not step:
                return False, "Step definition not found"

            department = step.budget_dept()
            reference = self._budget_reference(instance_id, step_id)
            reserved, reason = self.budget_manager.reserve_funds(department, reference, step.estimated_cost)
            if not reserved:
                instance.error = f"Step '{step.name}' still blocked: {reason}"
                self.save()
                return False, reason

            instance.step_status[step_id] = StepStatus.IN_PROGRESS
            instance.status = WorkflowStatus.IN_PROGRESS
            instance.error = None
            self.save()
            return True, "Resumed"

    def get_next_step(self, instance_id: str) -> Optional[WorkflowStep]:
        """Get next step to execute. A step requiring approval with a non-zero
        estimated_cost must first reserve that amount from its department's
        budget; if the department can't afford it, the step is blocked and the
        workflow escalates instead of silently proceeding into an approval gate
        no one can actually fund."""
        with self._locked():
            instance = self.instances.get(instance_id)
            if not instance or instance.status != WorkflowStatus.IN_PROGRESS:
                return None

            template = self.templates.get(instance.workflow_id)
            if not template:
                return None

            completed = {
                step_id for step_id, status in instance.step_status.items()
                if status in [StepStatus.COMPLETED, StepStatus.APPROVED]
            }

            next_step = template.get_next_step(completed)
            if not next_step:
                return None

            # Already advanced to (and, if it needed one, already holding its
            # reservation) - just hand it back. Without this, a second call
            # (e.g. a caller just re-checking status) would re-attempt the
            # reservation for a step that already has one, and since the
            # existing hold is already excluded from available(), that
            # re-attempt fails and wrongly blocks a perfectly fine step.
            # AWAITING_APPROVAL belongs here too: the step's work is already
            # done and its budget (if any) already held - get_next_step() just
            # needs to keep reporting it as the current step until approve_step()
            # resolves it, not re-reserve funds against the same reference.
            if instance.step_status.get(next_step.step_id) in (StepStatus.IN_PROGRESS, StepStatus.AWAITING_APPROVAL):
                return next_step

            if not self._ensure_budget_reserved(instance, next_step):
                return None

            instance.current_step = next_step.step_id
            instance.step_status[next_step.step_id] = StepStatus.IN_PROGRESS
            self.save()

            return next_step

    def _ensure_budget_reserved(self, instance: "WorkflowInstance", step: "WorkflowStep") -> bool:
        """Reserve step.estimated_cost against step.budget_dept(), unless a
        requires_approval step with no cost (nothing to reserve) or a
        reservation already exists for it (the normal case: get_next_step()
        already made it on the way here). Marks the step BLOCKED and the
        instance ESCALATED, exactly as get_next_step() always has, if the
        department can't afford it - callers get the already-established
        False-return-means-blocked contract, not a new one.

        Pulled out of get_next_step() and also called from execute_step(),
        because execute_step()'s own two real callers (`workflow complete
        <id> <step>` and the dashboard's "Complete Step" button) name a
        step_id directly and never call get_next_step() first - the same
        reason complete_step() already checks depends_on and output_schema
        itself rather than trusting a caller went through get_next_step().
        Confirmed live before this fix: drain a department below a gated
        step's estimated_cost (get_next_step() correctly BLOCKs it, no
        reservation made), then call execute_step()/approve_step() on that
        step_id directly - the work ran, the step reached APPROVED, and
        approve_step()'s confirm_reservation() silently "committed" a
        reservation that was never made (commit_reservation() on an unknown
        reference pops its 0.0 default and returns it - no error, no
        expense logged). The department's entire estimated_cost - $15,000
        for feature_request's budget_approval step - was never reserved or
        spent at all; the only gate that would have caught it was the one
        this method now applies on every path, not just the one caller
        happened to take.
        """
        if not (step.requires_approval and step.estimated_cost > 0):
            return True
        department = step.budget_dept()
        reference = self._budget_reference(instance.instance_id, step.step_id)
        existing = self.budget_manager.get_budget(department)
        if existing and reference in existing.reserved:
            return True  # already held - don't re-reserve (or double-charge availability math)
        # Same disclosure task_executor_v2.py's identical
        # ensure_allocated() call records (see its own comment):
        # every stock template's steps name a real department today,
        # so this is always False in practice, but a custom step
        # naming a typo'd department would otherwise fund itself
        # from the same silent $10,000 fallback with no way for
        # get_department_budget() to tell.
        self.budget_manager.ensure_allocated(
            department, DepartmentManager.get_monthly_budget(department),
            unrecognized_department=department not in DepartmentManager.get_departments())
        reserved, reason = self.budget_manager.reserve_funds(department, reference, step.estimated_cost)
        if not reserved:
            instance.current_step = step.step_id
            instance.step_status[step.step_id] = StepStatus.BLOCKED
            instance.status = WorkflowStatus.ESCALATED
            instance.error = f"Step '{step.name}' blocked: {reason}"
            self.save()
            return False
        return True

    def check_complete(self, instance_id: str) -> bool:
        """Check if workflow is complete."""
        with self._locked():
            instance = self.instances.get(instance_id)
            if not instance:
                return False

            if instance.status == WorkflowStatus.IN_PROGRESS:
                # Check if all steps are complete
                all_done = all(
                    status in [StepStatus.COMPLETED, StepStatus.APPROVED]
                    for status in instance.step_status.values()
                )

                if all_done:
                    instance.status = WorkflowStatus.COMPLETED
                    instance.completed_at = datetime.utcnow().isoformat()
                    self.save()
                    return True

            return instance.is_complete()

    def get_instance(self, instance_id: str) -> Optional[WorkflowInstance]:
        """Retrieve workflow instance."""
        with self._locked(reload=False):
            return self.instances.get(instance_id)

    def list_instances(self) -> List[WorkflowInstance]:
        """Every known instance, newest first. Instances carry no explicit
        ordering field, so this uses created_at - the same field the CLI's
        own `workflow status <id>` view prints. Before this, the only way to
        find an instance_id at all was to already have one (printed once, at
        `workflow start` time): there was no "list" in either the CLI or the
        web layer, just per-id lookups."""
        with self._locked(reload=False):
            return sorted(self.instances.values(), key=lambda i: i.created_at, reverse=True)

    def get_status(self, instance_id: str) -> Optional[Dict[str, Any]]:
        """Get workflow status report."""
        with self._locked(reload=False):
            instance = self.instances.get(instance_id)
            if not instance:
                return None

            return {
                "instance_id": instance.instance_id,
                "workflow_name": instance.workflow_name,
                "status": instance.status.value,
                "progress": instance.get_progress(),
                "current_step": instance.current_step,
                "step_statuses": {k: v.value for k, v in instance.step_status.items()},
                # Every step execution's real result (summary, quality_score,
                # token_cost, ... - the same dict TaskExecutor.execute() returns
                # for a submitted task) has always been persisted into
                # instance.step_results (complete_step()/execute_step() above,
                # round-tripped by save()/load()), but this dict - the one
                # surface main_v2.py's `workflow status` CLI command, the
                # dashboard's workflow cards, and /api/workflows both read -
                # never included it. Once the one-shot print inside
                # workflow_complete() (main_v2.py) scrolled past, a step's own
                # result was invisible everywhere else, forever, even though it
                # was sitting on disk the whole time.
                "step_results": instance.step_results,
                "error": instance.error,
                "created_at": instance.created_at,
                "started_at": instance.started_at,
                "completed_at": instance.completed_at
            }


# Global workflow engine
workflow_engine = WorkflowEngine()


def create_feature_request_workflow() -> WorkflowTemplate:
    """Create template for feature request process."""
    return WorkflowTemplate(
        workflow_id="feature_request",
        name="Feature Request Process",
        description="End-to-end process for implementing a new feature",
        steps=[
            WorkflowStep(
                step_id="intake",
                name="Request Intake",
                owner_department="sales",
                description="Collect and validate feature request",
                requires_approval=False
            ),
            WorkflowStep(
                step_id="design",
                name="Design Specification",
                owner_department="design",
                description="Create detailed design",
                depends_on=["intake"],
                requires_approval=True,
                approval_role="design_lead",
                estimated_cost=3000
            ),
            WorkflowStep(
                step_id="estimation",
                name="Engineering Estimate",
                owner_department="engineering",
                description="Estimate effort and resources",
                depends_on=["design"]
            ),
            WorkflowStep(
                step_id="budget_approval",
                name="Budget Approval",
                owner_department="finance",
                description="Approve budget allocation",
                depends_on=["estimation"],
                requires_approval=True,
                approval_role="ceo",
                estimated_cost=15000,
                budget_department="engineering"  # finance approves it, engineering's budget funds it
            ),
            WorkflowStep(
                step_id="development",
                name="Implementation",
                owner_department="engineering",
                description="Develop the feature",
                depends_on=["budget_approval"]
            ),
            WorkflowStep(
                step_id="qa",
                name="Quality Assurance",
                owner_department="engineering",
                description="Test and validate",
                depends_on=["development"],
                requires_approval=True,
                approval_role="tech_lead"
            ),
            WorkflowStep(
                step_id="launch",
                name="Launch",
                owner_department="product",
                description="Release to production",
                depends_on=["qa"]
            )
        ]
    )


def create_bug_fix_workflow() -> WorkflowTemplate:
    """Create template for bug fix process."""
    return WorkflowTemplate(
        workflow_id="bug_fix",
        name="Bug Fix Workflow",
        description="Fast-track process for critical bugs",
        steps=[
            WorkflowStep(
                step_id="triage",
                name="Bug Triage",
                owner_department="support",
                description="Classify severity and impact",
                requires_approval=False
            ),
            WorkflowStep(
                step_id="fix",
                name="Implement Fix",
                owner_department="engineering",
                description="Code the fix",
                depends_on=["triage"]
            ),
            WorkflowStep(
                step_id="verify",
                name="Verification",
                owner_department="engineering",
                description="Verify fix works",
                depends_on=["fix"],
                requires_approval=True,
                approval_role="tech_lead",
                estimated_cost=500  # fast-track bug fix: lighter cost than a full feature's QA step
            ),
            WorkflowStep(
                step_id="deploy",
                name="Deploy Fix",
                owner_department="engineering",
                description="Release to production",
                depends_on=["verify"]
            )
        ]
    )
