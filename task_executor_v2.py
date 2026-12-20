"""
Task Executor v2 - Parallel execution with event bus and agent registry
Now with autonomous agent decision-making and performance tracking.
"""
from typing import Dict, Any, List, Optional, Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import threading
import time
from core import EventBus, agent_registry, BaseAgent
from departments import DepartmentManager
from agent_state import agent_registry as _default_agent_state_registry, AgentState, AgentProfile
from agent_decisions import AgentDecisionEngine, DecisionContext
from budgets import budget_manager as _default_budget_manager, capacity_manager as _default_capacity_manager
from budgets import CapacitySnapshot
from performance import analytics as _default_analytics
from tools import build_readonly_registry, build_delegation_tool
from agent_loop import run_agent_loop


# How many hand-offs deep a single task may go before escalating. Three is
# an org-chart depth, not a technical limit: past that, "who is actually
# doing this?" stops having a useful answer, and each extra hop is another
# department's budget spent re-deciding rather than working.
MAX_DELEGATION_DEPTH = 3

# Tool-calling rounds one agent may take on a single task. Every round is a
# full round trip billed to the department, so this bounds cost, not just
# runtime. Four leaves room to look up two or three facts and then answer;
# an agent still asking for tools after that has usually misunderstood the
# task rather than nearly finished it.
AGENT_MAX_ITERATIONS = 4


@dataclass
class _DelegationRequest:
    """Internal signal from _run_locked() to run(): "delegate this, once
    you've let go of my lock." Never leaves this module and is never a
    task result - run() always converts it into one."""
    agent_id: str
    reasoning: str
    # The delegator's own confidence in ITS decision to hand this off - set
    # only when a real AgentDecisionEngine decision produced it (the
    # should_execute()-driven delegate path below). The mid-reasoning
    # delegate_to tool path has no DecisionResult to read one from, so it
    # stays None there, same "absence means never computed" rule every
    # other optional result field in this module follows.
    confidence: Optional[float] = None
    # The delegator's own real LLM token spend incurred BEFORE this
    # hand-off was decided - the gap checkpoint 131 proved and charged but
    # left with no visible field on the final result. Populated only by
    # the mid-reasoning delegate_to tool path below (run_agent_loop() has
    # already spent real tokens by the time that branch sees delegate_to
    # was called, and _charge_token_cost() already billed them). The
    # should_execute()-driven delegate path above it returns BEFORE any
    # LLM call runs - see its own comment - so it has nothing to report
    # and leaves these at their zero/None defaults. Mirrors the normal
    # completed/escalated return dict's own tokens_used/token_cost/
    # token_cost_charged/token_budget_note fields (_charge_token_cost())
    # so _dispatch_delegation() can fold the identical shape into its own
    # result instead of inventing a new one.
    tokens_used: int = 0
    token_cost: float = 0.0
    token_cost_charged: Optional[bool] = None
    token_budget_note: Optional[str] = None
    provider_used: Optional[str] = None


class DepartmentHeadAgent(BaseAgent):
    """Autonomous agent head with decision-making, performance tracking, and learning.

    Now uses AgentState for identity, capabilities, metrics. Makes autonomous decisions
    about task execution, delegation, or escalation.
    """

    def __init__(self, department: str, agent_state: Optional[AgentState] = None,
                 llm_provider=None, cost_per_hour: Optional[float] = None,
                 agent_state_registry=None, budget_manager=None,
                 capacity_manager=None, analytics=None,
                 delegate_resolver: Optional[Callable[[str], Any]] = None,
                 tool_registry=None, **kwargs):
        super().__init__(**kwargs)
        self.department = department
        self.agent_id = f"{department}_head"
        self.llm = llm_provider
        # Maps an agent_id to a runnable agent, so this agent can hand work
        # to a sibling. Supplied by TaskExecutor, which owns the per-department
        # agent cache; None for a standalone agent, which then executes
        # delegated-away work itself and says so rather than pretending.
        self._delegate_resolver = delegate_resolver

        # TaskExecutor caches one DepartmentHeadAgent per department and
        # reuses it across worker threads, so two tasks routed to the same
        # department can call run() on this exact object concurrently. Every
        # mutation below (workload, budget spend, performance metrics) is a
        # non-atomic read-modify-write on shared state - without this lock,
        # concurrent runs silently lose updates (confirmed: 30 concurrent
        # same-department tasks recorded as few as 28 completions and
        # correspondingly short budget spend, with zero errors reported).
        self._lock = threading.Lock()

        # Every dependency below defaults to the shared global singleton
        # (same behavior as before), but a caller - typically a test that
        # wants full isolation instead of touching data/agent_states.json,
        # data/budgets.json, etc. - can inject its own instances.
        self.agent_state_registry = agent_state_registry or _default_agent_state_registry
        self.budget_manager = budget_manager or _default_budget_manager
        self.capacity_manager = capacity_manager or _default_capacity_manager
        self.analytics = analytics or _default_analytics

        # Use provided state or load from registry
        if agent_state:
            self.agent_state = agent_state
        else:
            self.agent_state = self.agent_state_registry.get(self.agent_id)
            if not self.agent_state:
                # Prefer config.json's own definition for this specific
                # agent_id (e.g. "engineering_head": skill_level 4,
                # SpecialistAgent, real capabilities/constraints) over a
                # generic stub - config.json already describes richer
                # profiles for its built-in department heads, but nothing
                # was reading them until now.
                agent_config = DepartmentManager.get_agent_config(self.agent_id)
                if agent_config:
                    profile = AgentProfile(
                        agent_id=self.agent_id,
                        name=agent_config.get("name", f"{department.title()} Manager"),
                        agent_type=agent_config.get("type", "ManagerAgent"),
                        department=department,
                        expertise_areas=agent_config.get("expertise_areas", [department]),
                        skill_level=agent_config.get("skill_level", 3),
                        capabilities=agent_config.get("capabilities", ["delegation", "execution"]),
                        constraints=agent_config.get("constraints", []),
                        max_concurrent_tasks=agent_config.get("max_concurrent_tasks", 3)
                    )
                else:
                    # Fallback: generic default state for a department config.json doesn't name
                    profile = AgentProfile(
                        agent_id=self.agent_id,
                        name=f"{department.title()} Manager",
                        agent_type="ManagerAgent",
                        department=department,
                        expertise_areas=[department],
                        skill_level=3,
                        capabilities=["delegation", "execution"],
                        constraints=[]
                    )
                self.agent_state = self.agent_state_registry.register(profile)

        # Read-only tools this agent may call while working. Built from this
        # agent's own managers, so an agent constructed with isolated budget
        # and capacity managers looks up those and not the global singletons.
        # delegate_to is added only to the default registry, not one a
        # caller supplies explicitly - existing callers (tests, the
        # standalone `agent-run` CLI command in main_v2.py, which promises
        # "nothing here can change system state no matter what the model
        # asks for") get exactly the tools they asked for and nothing more.
        if tool_registry is not None:
            self._tool_registry = tool_registry
        else:
            self._tool_registry = build_readonly_registry(
                budgets=self.budget_manager, capacity=self.capacity_manager)
            self._tool_registry.register(build_delegation_tool(self.department))

        # Compensation: derived from the agent's own seniority (agent_type,
        # skill_level) unless the caller explicitly sets a rate, instead of
        # billing a CEO and a support coordinator identically.
        self.cost_per_hour = (cost_per_hour if cost_per_hour is not None
                               else self.agent_state.profile.hourly_rate())

        # Seed a department budget from config.json on first use; leaves an
        # already-tracked period's spend alone on subsequent runs.
        #
        # get_monthly_budget() falls back to a flat $10,000 default for any
        # department DepartmentManager.get_departments() doesn't recognize -
        # main_v2.submit_task() already discloses that fallback once, at
        # submission time, for an explicit --dept/API department, but that
        # disclosure is a print statement, not persisted state: this is the
        # call that actually creates the real DepartmentBudget a typo'd or
        # hallucinated name gets billed against from here on, and nothing
        # downstream of it (get_department_budget - tools.py - most of
        # all, since an agent calls it mid-reasoning) could previously tell
        # that confident-looking $10,000 budget apart from a real one.
        # Recorded here, the one place that already knows whether this name
        # is real, rather than guessed back out of the budget's own numbers
        # later (which can't be done - a real department can legitimately
        # also be allocated exactly $10,000).
        self.budget_manager.ensure_allocated(
            department, DepartmentManager.get_monthly_budget(department),
            unrecognized_department=department not in DepartmentManager.get_departments())

    def decide_on_task(self, task: str, estimated_hours: float = 1.0,
                       task_id: Optional[str] = None) -> Dict[str, Any]:
        """Use decision engine to decide how to handle the task.

        task_id is the caller's real identifier for this work (a submitted
        task's own id, a workflow instance id, ...), when it has one - see
        DecisionContext.task_id below for why "when it has one" matters."""
        # Complexity and the approval level it implies are now read from the
        # task itself. Both were hardcoded (0.5 and 2), and both constants sat
        # on the safe side of every threshold agent_decisions.py tests them
        # against - so "cannot_execute_alone" and two of requires_approval()'s
        # three triggers could never fire for any task. Approval was reachable
        # only via estimated_hours > 16, a number typed at the CLI.
        complexity = DepartmentManager.estimate_complexity(task)
        approval_level = DepartmentManager.approval_level_for_complexity(complexity)

        # Urgency is now read from the task too, for the same reason
        # complexity is: should_execute() was just fixed to read
        # context.urgency on its near-full branch, but every task handed it
        # a hardcoded 0.5 - a lone constant that branch's own "urgent" check
        # (>= 0.5) could never distinguish from an actually-urgent task
        # using the same number. estimate_urgency()'s DEFAULT_URGENCY is
        # that same 0.5, so a task with no urgency language still behaves
        # exactly as before; only a task whose wording says "urgent"/"ASAP"
        # or "whenever"/"no rush" now diverges from that default.
        urgency = DepartmentManager.estimate_urgency(task)

        # required_skills now comes from the task text itself
        # (DepartmentManager.infer_required_skills), not from this agent's
        # own expertise_areas. The previous version copied the deciding
        # agent's own profile as the task's requirement, so can_execute()'s
        # `set(required_skills) - set(expertise_areas)` was mathematically
        # always empty - confirmed live: support_head (expertise
        # customer_service/problem_solving/documentation, skill_level 3)
        # executed "Redesign the platform architecture and negotiate a new
        # sales contract pricing strategy" without a flicker, because its
        # own expertise list was standing in as the task's requirement.
        #
        # Only inferred for agents config.json actually declares expertise
        # for (the built-in department heads). A department without a
        # config.json "agents" entry falls back to expertise_areas =
        # [department] - a placeholder, not a real skill list - so a
        # mismatch against it would prove the placeholder is incomplete,
        # not that the agent lacks a real capability. Confirmed live: with
        # inference unconditional, "Investigate a minor UI glitch" against
        # a placeholder test department escalated on a manufactured
        # "ui_design" gap that had nothing to do with the actual agent.
        # infer_required_skills() is also permissive when nothing matches
        # ([], never a gap), so a description with no recognized vocabulary
        # still can't manufacture a requirement out of nothing.
        has_declared_expertise = DepartmentManager.get_agent_config(self.agent_id) is not None
        required_skills = (
            DepartmentManager.infer_required_skills(task) if has_declared_expertise else []
        )
        decision_context = DecisionContext(
            # A caller with a real task id of its own (main_v2.process_tasks())
            # gets that id on every ExpenseRecord this decision produces -
            # see the history below. Only a caller with no identifier of its
            # own (a bare agent.run() in a test, or future standalone usage)
            # falls back to this synthetic one, which exists solely so
            # task_id is never None, not to stand in for a real task's own id.
            #
            # Checkpoint 84 wired this field through to budgets.py's
            # ExpenseRecord.task_id so a human could finally see which task a
            # given dollar of labor/token spend came from - but confirmed
            # live here, afterward: TaskExecutor.execute()/execute_parallel()
            # never received the real submitted task's id (main_v2.py's
            # zero-padded sequential "0001", shown by every CLI/dashboard
            # task view) in the first place, so this method always minted
            # its own disconnected one. `budget expenses` showed
            # task=task_1793629549 for a labor charge whose real task was
            # "0001" - two separate id spaces that never intersected, so a
            # human reading the ledger had no way to trace a dollar back to
            # the task they actually submitted. This parameter closes that:
            # the id now flows in from the one place that has the real one.
            task_id=task_id or f"task_{int(time.time())}",
            task_type=self.department,
            required_skills=required_skills,
            complexity=complexity,
            urgency=urgency,
            estimated_hours=estimated_hours,
            required_approval_level=approval_level
        )

        engine = AgentDecisionEngine(self.agent_state, registry=self.agent_state_registry)
        decision = engine.decide(decision_context)

        self._emit("agent_decision", {
            "decision": decision.decision,
            "assigned_to": decision.assigned_agent_id,
            "confidence": decision.confidence,
            "reasoning": decision.reasoning
        })

        return {
            "decision": decision.decision,
            "assigned_agent_id": decision.assigned_agent_id,
            "requires_approval": decision.approval_required,
            "confidence": decision.confidence,
            "context": decision_context,
            "raw_decision": decision  # agent_decisions.DecisionResult, for the budget bridge below
        }

    def run(self, task: str, estimated_hours: float = 1.0,
            delegation_chain: Optional[tuple] = None, allow_delegation: bool = True,
            task_id: Optional[str] = None, **kwargs) -> Dict[str, Any]:
        """Serialized per-agent: TaskExecutor reuses one DepartmentHeadAgent
        per department across worker threads, and every mutation this method
        makes (workload, budget, performance metrics) is a non-atomic
        read-modify-write on state shared by every task in this department.
        Concurrent runs on the same agent without this lock silently lose
        updates - see the comment on self._lock in __init__ for the
        confirmed repro. Tasks in *different* departments still run fully
        in parallel; only same-department tasks serialize here, which is
        also the correct place to pay that cost - a real (non-mock) LLM
        call's network latency happens inside this lock too, but that's the
        same tradeoff every other resource-constrained system makes to stay
        correct rather than merely fast.

        DELEGATION HAPPENS OUTSIDE THE LOCK, DELIBERATELY. _run_locked()
        never calls another agent; when it decides to delegate it returns a
        _DelegationRequest and this method dispatches it only after the
        `with` block has released. A thread therefore never holds two
        agents' locks at once, which is what makes an A->B->A delegation
        cycle impossible to deadlock: the alternative (delegating inline)
        is a textbook lock-ordering deadlock that would hang a pool worker
        permanently rather than raising anything you could debug.
        """
        chain = tuple(delegation_chain or ())

        with self._lock:
            outcome = self._run_locked(task, estimated_hours, chain=chain,
                                       allow_delegation=allow_delegation,
                                       task_id=task_id, **kwargs)

        if isinstance(outcome, _DelegationRequest):
            return self._dispatch_delegation(outcome, task, estimated_hours, chain, task_id=task_id)
        return outcome

    def _dispatch_delegation(self, request: "_DelegationRequest", task: str,
                             estimated_hours: float, chain: tuple,
                             task_id: Optional[str] = None) -> Dict[str, Any]:
        """Hand a task to another department's agent. Called only with this
        agent's lock already released (see run()).

        Every guard below ends in one of two honest outcomes - execute here
        and say the delegation didn't happen, or escalate - never in a
        silent fallback that lets the trace keep claiming the work went
        somewhere it didn't. That silent-fallback shape is precisely the
        bug this method exists to fix.
        """
        target_id = request.agent_id
        new_chain = chain + (self.agent_id,)

        def execute_here(note: str) -> Dict[str, Any]:
            self._emit("delegation_declined", {"intended_target": target_id, "reason": note})
            result = self.run(task, estimated_hours, delegation_chain=chain,
                              allow_delegation=False, task_id=task_id)
            result["delegation_declined"] = note
            result["intended_delegate"] = target_id
            return result

        def escalate(reason: str) -> Dict[str, Any]:
            self._emit("task_escalated", {"reasoning": reason})
            return {
                "analysis": f"Escalated, not executed: {reason}",
                "department": self.department,
                "agent_id": self.agent_id,
                "status": "escalated",
                "approved": False,
                "delegation_chain": list(new_chain),
            }

        # A cycle would otherwise recurse until the budget ran dry. Escalating
        # is the honest end state: every agent in the loop has already said it
        # does not want to do this task.
        if target_id in new_chain:
            return escalate(f"Delegation cycle detected: {' -> '.join(new_chain + (target_id,))}")

        if len(new_chain) >= MAX_DELEGATION_DEPTH:
            return escalate(f"Delegation depth limit ({MAX_DELEGATION_DEPTH}) reached via "
                            f"{' -> '.join(new_chain)}")

        # No resolver: this agent was constructed standalone rather than by a
        # TaskExecutor, so there is no way to reach a sibling. Doing the work
        # and flagging it beats escalating a task that would previously have
        # completed - but it is recorded, not swallowed.
        if not self._delegate_resolver:
            return execute_here("no delegation channel available on this agent")

        target = self._delegate_resolver(target_id)
        if target is None:
            return execute_here(f"could not resolve delegate '{target_id}' to a runnable agent")

        # Same department resolves to the same cached object and therefore the
        # same lock. Self-delegation is already excluded when ranking
        # candidates; this is the belt-and-braces check that keeps a future
        # caller from reintroducing the deadlock.
        if target is self or getattr(target, "department", None) == self.department:
            return execute_here(f"delegate '{target_id}' belongs to this same department")

        self._emit("task_delegated", {
            "to_agent": target_id,
            "to_department": getattr(target, "department", "unknown"),
            "reasoning": request.reasoning,
            "chain": list(new_chain),
        })

        result = target.run(task, estimated_hours, delegation_chain=new_chain, task_id=task_id)

        # agent_decisions.py's rank_candidate() has weighed trust_score as one
        # of find_best_delegate()'s five ranking factors since Phase 1 - but
        # RelationshipScore.trust_score only ever moves via
        # update_trust_with_agent(), and nothing on this path (or anywhere
        # else in production) ever called it: confirmed live by running five
        # real, successful delegations to the same delegate and finding
        # self.agent_state.relationships still empty afterward, so trust was
        # stuck at the hardcoded 0.5 default for every candidate, forever -
        # an inert 5% term that could never actually distinguish a reliable
        # delegate from an unreliable one. This is the one place in the
        # codebase that knows how a real delegation turned out, so it's the
        # only correct place to feed that back. Same completed+quality>=3.0
        # bar as learn_preference()'s self-affinity update just above in
        # _run_locked(), applied to the delegate instead of the delegator.
        delegation_succeeded = (
            result.get("status") == "completed" and result.get("quality_score", 0) >= 3.0
        )
        self.agent_state.update_trust_with_agent(target_id, 0.1 if delegation_succeeded else -0.1)

        # This delegator's own real token spend, if the delegate_to tool
        # path is what handed this off (see _DelegationRequest's own
        # comment - the should_execute() delegate path never reaches this
        # with anything to report). Unlike delegated_from/delegation_chain
        # just below, where only the innermost frame's view is correct and
        # an outer frame's setdefault must be a no-op, money already spent
        # by EVERY delegator in a multi-hop chain is real and must not be
        # dropped - an outer frame's plain setdefault would silently lose
        # an inner frame's entry, which is exactly the kind of
        # already-charged spend going invisible checkpoint 131 closed on
        # the billing side and this closes on the reporting side. So this
        # is a list, built with insert(0, ...) rather than append(): each
        # frame discovers its own entry on the way back UP the call stack
        # (innermost delegator's entry lands first), but inserting at the
        # front keeps the list in the same outermost-first chronological
        # order delegation_chain already uses.
        if request.tokens_used:
            result.setdefault("delegator_token_costs", []).insert(0, {
                "agent_id": self.agent_id,
                "tokens_used": request.tokens_used,
                "token_cost": request.token_cost,
                "token_cost_charged": request.token_cost_charged,
                "token_budget_note": request.token_budget_note,
                "provider": request.provider_used,
            })

        # The delegate's own result stands as the record of who did the work;
        # these fields record that a hand-off happened and who made it.
        #
        # setdefault, not assignment: in an A->B->C chain this runs once per
        # frame as the stack unwinds, and plain assignment would let A
        # overwrite B's entries - reporting that A handed the task to C (it
        # didn't, B did) and replacing the full three-agent chain with A's
        # shorter view of it. The innermost frame has the most complete
        # record, so the outer ones must not clobber it.
        result.setdefault("delegated_from", self.agent_id)
        result.setdefault("delegation_chain", list(new_chain))
        result.setdefault("delegation_reasoning", request.reasoning)
        # The delegator's own confidence in its decision to hand off, kept
        # under its own key rather than overwriting "confidence" - that key
        # already belongs to whichever agent's decision actually produced
        # this result (the delegate's, recursively), and conflating "how
        # sure was the agent who did the work" with "how sure was the agent
        # who passed it along" would silently drop one of the two. None for
        # the mid-reasoning delegate_to tool path (no DecisionResult exists
        # there to read a confidence from), matching every other optional
        # field's absence-means-never-computed convention in this module.
        if request.confidence is not None:
            result.setdefault("delegation_confidence", request.confidence)
        return result

    def _effective_staff_count(self, capacity: CapacitySnapshot) -> int:
        """How many staff this task's simulated staff_contributions should
        show - config.json's flat departments.<dept>.staff number, flexed
        within this department head's own declared staff_range band
        (agents.<dept>_head.staff_range, e.g. [5, 15] for engineering) by
        how booked that department's real registered agents are right now.

        staff_range has been declared since this project's very first
        commit and had zero consumers anywhere - get_staff_count() always
        returned the flat config number regardless of load. Confirmed live
        before this fix: an idle department and one at 90% utilization
        produced the exact same staff_contributions count.

        The flat number is kept as the pivot, not discarded: at exactly
        50% utilization this returns precisely what get_staff_count()
        always has, so a department sitting at its "normal" load looks
        the same as before. Only above or below that midpoint does it
        flex proportionally toward the declared ceiling or floor, clamped
        so it can never leave the explicit band the department head's own
        config declares. A department with no declared staff_range (a
        custom one created via create_department(), or a built-in one
        missing an "agents" entry) falls back to the flat number
        unchanged, same as before this fix existed.

        This is a simulation knob, not a literal headcount prediction -
        nothing here tracks real hiring/firing, same honest-projection
        caveat active_hours/availability_until already document for their
        own corner of this system.
        """
        baseline = DepartmentManager.get_staff_count(self.department)
        staff_range = DepartmentManager.get_staff_range(self.department)
        if not staff_range or staff_range[1] <= staff_range[0]:
            return baseline

        low, high = staff_range
        utilization = capacity.utilization_pct()
        if utilization >= 0.5:
            scaled = baseline + (high - baseline) * ((utilization - 0.5) / 0.5)
        else:
            scaled = baseline - (baseline - low) * ((0.5 - utilization) / 0.5)
        return max(low, min(high, round(scaled)))

    def _charge_token_cost(self, tokens_used: int, provider_used: str,
                           task_id: Optional[str]):
        """Bill this department's budget for real LLM token spend, after the
        call that incurred it has already happened. Shared by every path
        through _run_locked() that reaches a real LLM call and then returns
        - the normal completed/escalated path below, and the mid-reasoning
        delegate_to early-return above it - because both paths spend real
        tokens before they know how the task will end, and neither is an
        estimate to gate on the way the labor charge is: the work already
        happened and cannot be undone if this fails.

        Extracted so the delegate_to path (see _run_locked()'s own comment
        on it) cannot silently skip this the way it did before this fix:
        that branch returns a _DelegationRequest before the bottom of this
        method ever ran, so the charge below - mock_cost computed from
        tokens_used, logged under category="llm_tokens" - never fired for
        it. Confirmed live: a provider that spent 4,000 tokens reasoning
        before calling delegate_to left the delegator's department
        expense_breakdown()["llm_tokens"] at 0.0, with only the (already
        correct, already charged) labor cost on record - the real token
        spend was computed nowhere this call could reach and simply
        vanished. Skipped for a zero-token call (no LLM, or a provider that
        reported no tokens) rather than logging a $0.00 expense on every
        task.

        Returns (mock_cost, token_cost_charged, token_budget_note) for the
        caller's own return dict - token_budget_note stays None unless the
        charge was declined, matching every other optional field's
        absence-means-never-computed convention in this module.
        """
        mock_cost = tokens_used * 0.00001
        token_cost_charged = True
        token_budget_note = None
        if mock_cost > 0:
            token_cost_charged, token_budget_reason = self.budget_manager.request_expense(
                department=self.department, amount=mock_cost, category="llm_tokens",
                description=f"{tokens_used} tokens via {provider_used}",
                task_id=task_id, agent_id=self.agent_id,
            )
            if not token_cost_charged:
                # Can't refuse or undo work already done - the same
                # attempt-really-happened accounting the labor charge uses
                # elsewhere in this method. Recorded honestly instead of
                # silently dropped a second time.
                token_budget_note = token_budget_reason
        self._emit("token_budget_check", {
            "tokens": tokens_used, "cost": mock_cost, "charged": token_cost_charged,
            "note": token_budget_note,
        })
        return mock_cost, token_cost_charged, token_budget_note

    def _run_locked(self, task: str, estimated_hours: float = 1.0,
                    chain: tuple = (), allow_delegation: bool = True,
                    task_id: Optional[str] = None, **kwargs) -> Dict[str, Any]:
        self._emit("agent_start", {"task": task, "department": self.department, "agent_id": self.agent_id})
        start = time.time()

        # Staffing capacity is informational for now (there's no cross-department
        # rerouting yet), but a stretched-thin department should show up in traces.
        # "Stretched thin" is CapacityManager.is_over_capacity()'s own threshold
        # check (0.85 by default, the same one recommend_actions() uses) - previously
        # computed nowhere this trace could use it, leaving a reader to re-derive the
        # threshold from the raw utilization number instead of being told outright.
        capacity = self.capacity_manager.snapshot(self.department)
        over_capacity = self.capacity_manager.is_over_capacity(self.department)
        self._emit("capacity_check", {
            "utilization": capacity.utilization_pct(),
            "agent_count": capacity.agent_count,
            "slack": capacity.slack(),
            "over_capacity": over_capacity
        })

        decision_info = self.decide_on_task(task, estimated_hours=estimated_hours, task_id=task_id)
        decision = decision_info["raw_decision"]
        # Re-read from the resolved context rather than trusting the
        # parameter directly: when this method's own caller had no real id
        # (task_id=None), decide_on_task() is what actually mints the
        # synthetic fallback - this line is how that resolved value (real or
        # synthetic) reaches the budget charges below either way.
        task_id = decision_info["context"].task_id

        # decision.confidence (AgentDecisionEngine.decide()'s own 0-1 score
        # for how sure it is in this particular decision) has been computed
        # on every decision since Phase 1, emitted into the "agent_decision"
        # trace event, and discarded there - decide_on_task()'s own returned
        # dict carries a "confidence" key too, but _run_locked() only ever
        # reads "raw_decision"/"context" back out of it (see above). Every
        # return below now carries the real value through to the task's own
        # persisted result, the same way quality_score/reasoning already do,
        # instead of a human having no way to see it outside a trace that
        # only exists for the lifetime of one process run.
        if decision.decision == "escalate":
            self._emit("task_escalated", {"reasoning": decision.reasoning})
            return {
                "analysis": f"Escalated, not executed: {decision.reasoning}",
                "department": self.department,
                "agent_id": self.agent_id,
                "status": "escalated",
                "approved": False,
                "confidence": decision.confidence,
            }

        # Delegation is decided here but dispatched by run(), after this
        # method's lock is released - see run()'s docstring for why holding
        # it across another agent's call deadlocks.
        #
        # This return sits BEFORE the budget charge below on purpose: an
        # agent that hands work to someone else must not be billed for it,
        # and the delegate charges its own department when it runs. Until
        # now nothing acted on this decision at all - the task fell through
        # to the budget charge and was executed here while the event trace
        # and metrics recorded a handoff that never happened.
        if allow_delegation and decision.decision == "delegate" and decision.assigned_agent_id:
            return _DelegationRequest(
                agent_id=decision.assigned_agent_id,
                reasoning=decision.reasoning,
                confidence=decision.confidence,
            )

        # Every task draws on the department budget, not just the ones big
        # enough to need approval - otherwise routine work is free and only
        # large tasks are resource-constrained, which understates real cost.
        if decision.approval_required:
            approved, reason = self.budget_manager.approve_decision(
                decision, department=self.department, cost_per_hour=self.cost_per_hour,
                task_id=task_id
            )
        else:
            approved, reason = self.budget_manager.request_expense(
                department=self.department, amount=estimated_hours * self.cost_per_hour,
                category="labor", description=decision.reasoning, agent_id=self.agent_id,
                task_id=task_id
            )
        self._emit("budget_check", {
            "approved": approved, "reason": reason, "approval_required": decision.approval_required
        })
        if not approved:
            self._emit("task_escalated", {"reasoning": f"Budget denied: {reason}"})
            return {
                "analysis": f"Escalated, not executed: {reason}",
                "department": self.department,
                "agent_id": self.agent_id,
                "status": "escalated",
                "approved": False,
                "confidence": decision.confidence,
            }

        # Check workload
        self.agent_state.add_task(estimated_hours)

        prompt = (
            f"As the {self.department.title()} Head, analyze this task and provide "
            f"a brief plan with key action items:\n{task}"
        )
        if self.llm and self.llm.supports_tools(self.department):
            # Say the numbers are available, so the model looks them up rather
            # than inventing a plausible budget - inventing one is exactly what
            # it did for every task before tools existed.
            prompt += (
                "\n\nYou can look up this organization's real state with the tools "
                "provided (budgets, staffing capacity, departments, task history). "
                "Use them for any figure you rely on instead of estimating, then "
                "give your plan."
            )

        analysis = f"{self.department.title()} team analyzed the task and produced a plan."
        tokens_used = 0
        provider_used = "mock"
        quality_score = 0.0
        used_tools = False
        tool_calls_made = 0
        tool_calls_failed = 0
        # Which tool failed and why - run.tool_calls already carries this
        # (ToolCallRecord.name/.error) but was only ever reduced to the bare
        # count above, so "a hallucinated tool name" and "a malformed
        # argument" both looked identical from outside this method: just a
        # failed-count going up by one. Populated below, alongside
        # tool_calls_failed, from the same loop over run.tool_calls.
        tool_call_errors = []
        # Set when the agent stopped without finishing. Checked after the
        # bookkeeping below, which must happen either way - an unfinished
        # run still consumed budget, workload and tokens.
        incomplete_reason = None

        if self.llm:
            try:
                if self.llm.supports_tools(self.department):
                    used_tools = True
                    run = run_agent_loop(
                        prompt, self.llm, self._tool_registry,
                        max_iterations=AGENT_MAX_ITERATIONS, task_type=self.department,
                    )

                    # The agent can now decide to delegate explicitly, mid-
                    # reasoning, by calling the delegate_to tool - rather than
                    # delegation only ever being inferred upstream by
                    # decide_on_task()'s can_execute()/should_execute() checks
                    # before any tool loop runs. The LAST successful call wins
                    # (a model that reconsiders mid-run gets to say so), and it
                    # overrides whatever final text came after it: an agent
                    # that asked to hand off the task does not also get to
                    # have "completed" it.
                    #
                    # Only honored when allow_delegation is True - when False,
                    # this call is a retry forced by _dispatch_delegation
                    # (execute_here) after an earlier delegation attempt was
                    # declined, and it must actually do the work this time
                    # rather than ask to delegate again.
                    delegation_call = allow_delegation and next(
                        (call for call in reversed(run.tool_calls)
                         if call.name == "delegate_to" and call.ok),
                        None,
                    )
                    if delegation_call:
                        target_department = delegation_call.arguments.get("department")
                        reason = delegation_call.arguments.get("reason", "no reason given")
                        self._emit("tool_delegation_requested", {
                            "target_department": target_department,
                            "reason": reason,
                            "iterations": run.iterations,
                            "tool_calls": len(run.tool_calls),
                        })
                        # Same cleanup the normal path does at the end of a run
                        # (see the comment there): workload was already taken
                        # on above and must be released regardless of how this
                        # method returns. The budget charge above is NOT
                        # released - the agent really did spend this department's
                        # time reasoning (and possibly calling other tools)
                        # before deciding to hand off, the same "attempt really
                        # happened" accounting the max-iterations path already
                        # uses. No performance/analytics are recorded here,
                        # matching the decision-engine delegate path: this
                        # agent didn't do the task, so it isn't scored on it.
                        #
                        # The TOKEN cost of that same reasoning was, until
                        # this fix, never billed at all: run_agent_loop()
                        # already happened by this point and really did spend
                        # run.tokens_estimate tokens, but this branch returned
                        # before reaching the mock_cost/request_expense charge
                        # further down this method - the exact "a real LLM
                        # call that ends in delegation goes completely unbilled"
                        # gap checkpoint 129 found and 130 carried forward.
                        # Charged here via the same helper the normal path
                        # uses below, so this department pays for tokens it
                        # actually spent regardless of how the call ends.
                        mock_cost, token_cost_charged, token_budget_note = self._charge_token_cost(
                            run.tokens_estimate, run.provider, task_id)
                        self.agent_state.remove_task(estimated_hours)
                        self.agent_state_registry.save()
                        return _DelegationRequest(
                            agent_id=f"{target_department}_head",
                            reasoning=f"Agent requested hand-off via delegate_to tool: {reason}",
                            tokens_used=run.tokens_estimate,
                            token_cost=mock_cost,
                            token_cost_charged=token_cost_charged,
                            token_budget_note=token_budget_note,
                            provider_used=run.provider,
                        )

                    # run.final_content can legitimately be "" on a
                    # genuinely COMPLETED run - agent_loop.AgentRunResult.
                    # completed()'s own docstring warns callers "not [to]
                    # merely check[] that final_content is non-empty" for
                    # exactly this reason. `run.final_content or analysis`
                    # treated that empty string as falsy and silently kept
                    # the "<Dept> team analyzed the task and produced a
                    # plan" mock placeholder set above - reporting a plan
                    # that was never produced, on both the completed and
                    # max-iterations paths. Checked explicitly instead, so
                    # the placeholder is only ever kept when no real LLM
                    # call ran at all (self.llm is None - this branch is
                    # never reached then, so `analysis` stays untouched).
                    if run.final_content:
                        analysis = run.final_content
                    elif run.completed():
                        analysis = "(none: the agent completed with no final answer text)"
                    else:
                        analysis = "(none: the agent produced no final answer text before stopping)"
                    tokens_used = run.tokens_estimate
                    provider_used = run.provider
                    tool_calls_made = len(run.tool_calls)
                    tool_calls_failed = tool_calls_made - run.successful_tool_calls()
                    tool_call_errors = [
                        {"tool": call.name, "error": call.error}
                        for call in run.tool_calls if not call.ok
                    ]

                    # quality_score is NOT a quality measurement and never has
                    # been - it was a hardcoded 4.0 for "the HTTP call didn't
                    # throw". It is now an execution-health signal: whether the
                    # agent finished, and whether the tools it reached for
                    # actually worked. That is a real, varying observable, but
                    # judging whether the ANSWER was any good still needs a
                    # verifier this system doesn't have yet.
                    if not run.completed():
                        incomplete_reason = (
                            f"agent stopped after the {run.iterations}-iteration limit "
                            f"while still requesting tools")
                        quality_score = 1.0
                    elif tool_calls_failed:
                        quality_score = 3.0
                    else:
                        quality_score = 4.0

                    self._emit("llm_response", {
                        "provider": provider_used,
                        "model": run.model,
                        "tokens": tokens_used,
                        "tool_calls": tool_calls_made,
                        "tool_calls_failed": tool_calls_failed,
                        "iterations": run.iterations,
                        "stopped_reason": run.stopped_reason,
                    })
                else:
                    # Provider can't call tools (gemini/groq/nvidia here). Degrade
                    # to the original single completion rather than failing the
                    # task - and record that tools were not used, so a report
                    # never implies a lookup that never happened.
                    result = self.llm.generate(prompt, task_type=self.department)
                    # result.get("content", analysis) looked like a safe
                    # fallback to the mock placeholder set above, but every
                    # real generate() return - mock included - always carries
                    # a "content" key, so that default never actually fires.
                    # A provider that returns successfully (no exception) but
                    # with a genuinely empty completion (safety filtering, an
                    # empty response body - gemini/groq/nvidia can all do
                    # this) silently became `analysis = ""` here, and
                    # quality_score was then hardcoded to 4.0 two lines below
                    # regardless - the exact sibling of the run.final_content
                    # bug the tool-calling branch above this one was already
                    # fixed for, just left open on this branch. Confirmed
                    # live: a stand-in provider returning {"content": "", ...}
                    # with no exception left this method's return as
                    # status="completed", approved=True, quality_score=4.0,
                    # analysis="" - a blank, unreviewable answer reported as
                    # the agent's best possible output.
                    content = result.get("content")
                    if content:
                        analysis = content
                        quality_score = 4.0
                    else:
                        analysis = "(none: the provider returned no content for this call)"
                        incomplete_reason = "the provider returned no content for this call"
                        quality_score = 1.0
                    tokens_used = result.get("tokens_estimate", 0)
                    provider_used = result.get("provider", "mock")
                    self._emit("llm_response", {
                        "provider": provider_used,
                        "model": result.get("model", "Unknown"),
                        "tokens": tokens_used,
                        "tool_calls": 0,
                    })
            except Exception as e:
                # A provider raising (API outage, all models overloaded, a
                # malformed response) is not a lower-quality answer - it is
                # no answer at all. Falling through with the generic
                # placeholder `analysis` set above and no incomplete_reason
                # would report this task "completed"/"approved" with text
                # that implies real analysis happened, which is the exact
                # bug family (escalations recorded as done) checkpoints 27,
                # 28, and 34 each closed one instance of - this was the
                # instance left open for an outright exception, with no
                # test ever having exercised this branch. Confirmed live:
                # an exploding provider returned status="completed",
                # approved=True, quality_score=2.0 pre-fix.
                self._emit("llm_error", {"error": str(e), "provider": provider_used})
                quality_score = 2.0
                incomplete_reason = f"the LLM call raised {type(e).__name__}: {e}"
                analysis = "(none: the LLM call failed before producing output)"

        duration = time.time() - start  # wall-clock time of this call - near-instant for a mock LLM

        # The budget charge above (labor: estimated_hours * cost_per_hour) is
        # priced BEFORE the LLM call runs and never hears about the real
        # token cost, which only becomes known after the call returns - see
        # _charge_token_cost()'s own docstring for the confirmed-live repro
        # and why this is charged separately, after the fact, rather than
        # folded into that earlier estimate.
        mock_cost, token_cost_charged, token_budget_note = self._charge_token_cost(
            tokens_used, provider_used, task_id)

        # Metrics track effort in business hours (the same estimated_hours the
        # budget check above priced this task at), not wall-clock duration.
        # A mock LLM call finishes in milliseconds regardless of whether the
        # task represents 1 hour or 40 - recording wall-clock time here would
        # make every duration-based metric (avg_turnaround_time, the
        # workload_rebalance/skill_gap recommendations) permanently near-zero
        # and meaningless.
        effort_hours = estimated_hours

        # Record performance - both the per-agent learning state (used for
        # delegation/preference decisions) and the org-wide analytics report
        # (performance.py), which otherwise never hears about any task run.
        self.agent_state.record_performance(
            quality=quality_score,
            hours=effort_hours,
            cost=mock_cost,
            success=quality_score >= 3.0
        )
        self.analytics.record_task(
            agent_id=self.agent_id,
            agent_name=self.agent_state.profile.name,
            department=self.department,
            quality=quality_score,
            duration=effort_hours,
            cost=mock_cost,
            success=quality_score >= 3.0
        )

        # Update preference for this task type
        self.agent_state.learn_preference(self.department, 0.3 if quality_score >= 3.0 else -0.2)

        self._emit("agent_complete", {
            "status": "incomplete" if incomplete_reason else "success",
            "duration": duration,
            "tokens": tokens_used,
            "quality": quality_score,
            "workload": self.agent_state.current_workload
        })

        staff_count = self._effective_staff_count(capacity)

        # Clean up workload
        self.agent_state.remove_task(estimated_hours)
        self.agent_state_registry.save()

        # An agent that ran out of iterations mid-thought has NOT done the
        # task, and must never be recorded as having done it - that is the
        # exact defect fixed in checkpoints 27 and 28, and the loop's own
        # stopped_reason exists so this layer can tell the difference.
        #
        # The budget charge above is deliberately NOT refunded: the attempt
        # really did consume tokens and staff time. Reporting the spend
        # while reporting the task as unfinished is the accurate pair.
        if incomplete_reason:
            self._emit("task_escalated", {"reasoning": incomplete_reason})
            return {
                "analysis": f"Escalated, not executed: {incomplete_reason}. "
                            f"Partial output: {analysis[:200]}",
                "department": self.department,
                "agent_id": self.agent_id,
                "status": "escalated",
                "approved": False,
                "confidence": decision.confidence,
                "llm_provider": provider_used,
                "tokens_used": tokens_used,
                "token_cost": mock_cost,
                "token_cost_charged": token_cost_charged,
                "token_budget_note": token_budget_note,
                "quality_score": quality_score,
                "used_tools": used_tools,
                "tool_calls": tool_calls_made,
                "tool_calls_failed": tool_calls_failed,
                "tool_call_errors": tool_call_errors,
                # record_performance()/analytics.record_task() above ran
                # unconditionally, before this incomplete_reason check -
                # same for capacity/over_capacity (top of this method) and
                # staff_count (just above). All three were already computed
                # and persisted to agent_states.json/performance_metrics.json
                # on this path; only this return dict forgot to carry them
                # out, leaving main_v2.py's own
                # `if result.get('metrics')`/`if result.get('staffing_capacity')`
                # print blocks dead here even though the data they'd show is
                # real. Same shape as checkpoints 72/88/90 (computed,
                # recorded, never surfaced) - confirmed live: an exploding
                # provider left tasks_completed/avg_quality_score genuinely
                # updated in the registry while this dict carried none of it.
                "metrics": {
                    "avg_quality": self.agent_state.metrics.avg_quality_score,
                    "tasks_completed": self.agent_state.metrics.tasks_completed,
                    "error_rate": self.agent_state.metrics.error_rate,
                    "avg_cost_per_task": self.agent_state.metrics.avg_cost_per_task,
                    "avg_completion_time_hours": self.agent_state.metrics.avg_completion_time_hours
                },
                "staffing_capacity": {
                    "utilization_pct": capacity.utilization_pct(),
                    "agent_count": capacity.agent_count,
                    "slack": capacity.slack(),
                    "over_capacity": over_capacity,
                    "as_of": capacity.timestamp,
                },
                "staff_contributions": [
                    {"role": f"{self.department.title()} Staff {i + 1}", "contribution": f"Task component {i + 1}"}
                    for i in range(staff_count)
                ]
            }

        return {
            "analysis": analysis,
            "department": self.department,
            "agent_id": self.agent_id,
            "status": "completed",
            "approved": True,
            "confidence": decision.confidence,
            "llm_provider": provider_used,
            "tokens_used": tokens_used,
            "token_cost": mock_cost,
            "token_cost_charged": token_cost_charged,
            "token_budget_note": token_budget_note,
            "quality_score": quality_score,
            "used_tools": used_tools,
            "tool_calls": tool_calls_made,
            "tool_calls_failed": tool_calls_failed,
            "tool_call_errors": tool_call_errors,
            "metrics": {
                "avg_quality": self.agent_state.metrics.avg_quality_score,
                "tasks_completed": self.agent_state.metrics.tasks_completed,
                "error_rate": self.agent_state.metrics.error_rate,
                "avg_cost_per_task": self.agent_state.metrics.avg_cost_per_task,
                "avg_completion_time_hours": self.agent_state.metrics.avg_completion_time_hours
            },
            # The department-load reading _effective_staff_count() actually
            # used to pick staff_count above, previously only visible in the
            # "capacity_check" trace event emitted earlier in this method -
            # a trace that dies with the process, same shape as checkpoint
            # 88's decision.confidence. Without this, a human reading
            # staff_contributions days later (via show/the dashboard) has no
            # way to tell whether that count reflects an idle department or
            # one at 90% utilization - the two numbers that actually produced
            # it. capacity.timestamp (CapacitySnapshot's own field, never
            # consumed anywhere before this) is included as "as_of" so the
            # reading is dated to the moment this task was staffed, not
            # confused with current/live department load.
            "staffing_capacity": {
                "utilization_pct": capacity.utilization_pct(),
                "agent_count": capacity.agent_count,
                "slack": capacity.slack(),
                "over_capacity": over_capacity,
                "as_of": capacity.timestamp,
            },
            "staff_contributions": [
                {"role": f"{self.department.title()} Staff {i + 1}", "contribution": f"Task component {i + 1}"}
                for i in range(staff_count)
            ]
        }


class TaskExecutor:
    """Executes tasks with parallel support and event tracing."""

    def __init__(self, llm_provider, bus: Optional[EventBus] = None, max_workers: int = 4,
                 agent_state_registry=None, budget_manager=None,
                 capacity_manager=None, analytics=None):
        self.llm = llm_provider
        self.bus = bus or EventBus()
        self.max_workers = max_workers
        self.agents = {}
        # Guards first-creation of each department's cached agent (below) -
        # without it, two worker threads racing to process the first task
        # for a brand-new department can each see "not cached yet" and each
        # construct their own separate DepartmentHeadAgent, each with its
        # own separate lock. That defeats DepartmentHeadAgent's own
        # per-agent lock entirely, since it only protects one object at a
        # time - two objects for "the same" department don't share a lock.
        # Confirmed by repro: this raced roughly 1 in 4 runs of a
        # 15-department, 5-tasks-each concurrent load before this fix.
        self._agents_lock = threading.Lock()
        # Passed through to every DepartmentHeadAgent this executor creates -
        # None means "use the shared global singletons" (unchanged default
        # behavior); a caller can inject isolated instances for full
        # isolation (e.g. in tests, without touching data/*.json).
        self.agent_state_registry = agent_state_registry
        self.budget_manager = budget_manager
        self.capacity_manager = capacity_manager
        self.analytics = analytics

    def get_agent_for_department(self, department: str) -> BaseAgent:
        """Get or create an agent for a department. Uses a registered override if
        one exists (see agent_registry), otherwise the generic LLM-backed head.

        Double-checked locking: the common case (agent already cached) never
        touches the lock; only the rare first-creation race window does.
        """
        if department not in self.agents:
            with self._agents_lock:
                if department not in self.agents:  # re-check: another thread may have won the race
                    agent_name = f"{department}_head"
                    if agent_registry.get(agent_name):
                        self.agents[department] = agent_registry.create(agent_name, bus=self.bus, llm_provider=self.llm)
                    else:
                        self.agents[department] = DepartmentHeadAgent(
                            department, bus=self.bus, llm_provider=self.llm,
                            agent_state_registry=self.agent_state_registry,
                            budget_manager=self.budget_manager,
                            capacity_manager=self.capacity_manager,
                            analytics=self.analytics,
                            delegate_resolver=self._resolve_delegate
                        )

        return self.agents[department]

    def _resolve_delegate(self, agent_id: str) -> Optional[BaseAgent]:
        """Map a delegate's agent_id to the agent that can actually run it.

        The decision engine ranks AgentStates from the registry, which
        includes agents that are not department heads and so have no
        executor of their own (e.g. "eng_lead"). Work is therefore routed
        to the head of that agent's department - the one object per
        department that TaskExecutor caches, and so the one whose lock
        genuinely serializes that department's shared state.

        A department head's agent_id is always "{department}_head"
        (DepartmentHeadAgent.__init__ sets it that way), and
        get_agent_for_department() constructs one on demand - it does not
        need an AgentState to already exist on disk or in memory. Checked
        for every configured department FIRST, before falling back to an
        AgentState lookup: without this, delegating to a department that
        has not yet run any task in this process fails to resolve even
        though the department is real and fully capable of running.
        Confirmed before this fix: a fresh registry with no prior
        engineering task, `_resolve_delegate("engineering_head")` returned
        None, and the delegation silently fell back to "no channel, execute
        here instead" - indistinguishable from delegating to a department
        that genuinely does not exist.
        """
        for department in DepartmentManager.get_departments():
            if agent_id == f"{department}_head":
                return self.get_agent_for_department(department)

        registry = self.agent_state_registry or _default_agent_state_registry
        state = registry.get(agent_id)
        if not state:
            return None
        return self.get_agent_for_department(state.profile.department)

    def execute(self, department: str, task_description: str, estimated_hours: float = 1.0,
               task_id: Optional[str] = None) -> Dict[str, Any]:
        """Execute a task (single, synchronous).

        task_id is the caller's own real identifier for this work (e.g.
        main_v2.py's submitted-task id, or a workflow instance id) - see
        decide_on_task()'s comment for why a disconnected synthetic one was
        all every ExpenseRecord this produced ever carried before this
        parameter existed. Omit it and that synthetic fallback still
        applies, unchanged, for a caller with no real id of its own."""
        self.bus.emit("task_execute_start", {
            "task": task_description[:60],
            "department": department
        })

        start = time.time()
        agent = self.get_agent_for_department(department)
        result = agent.run(task_description, estimated_hours=estimated_hours, task_id=task_id)
        duration = time.time() - start
        status = result.get("status", "completed")

        self.bus.emit("task_execute_end", {
            "duration": duration,
            "department": department,
            "status": status
        })

        execution_steps = result.get("staff_contributions", [])
        summary = (f"{department.title()} team completed task in {duration:.2f}s"
                   if status != "escalated"
                   else f"{department.title()} team escalated task after {duration:.2f}s: {result.get('analysis', '')}")
        # DepartmentHeadAgent.run() already returns tokens_used, token_cost,
        # quality_score, used_tools, tool_calls(_failed), llm_provider, and
        # (on a delegated task) delegation_chain/delegated_from/etc. - all of
        # it discarded here until now, because this method hand-picked a
        # fixed set of keys instead of passing the rest through. That's the
        # same shape of bug as the token cost that never reached the budget
        # (checkpoint 45): a real, already-computed number existed and simply
        # never reached the caller - here it's tasks.json and show_task
        # rather than budgets.py. Spread the raw result first, then layer
        # this method's own derived/normalized keys on top, so no field of
        # a future DepartmentHeadAgent.run() gets silently dropped again.
        return {
            **result,
            "department": department,
            "analysis": result.get("analysis", ""),
            "status": status,
            "approved": result.get("approved", True),
            "staff_count": len(execution_steps),
            "execution_steps": execution_steps,
            "summary": summary,
            "details": f"Task: {task_description[:60]}..."
        }

    def execute_parallel(self, tasks: List[tuple]) -> List[Dict[str, Any]]:
        """Execute multiple tasks in parallel.

        Args:
            tasks: List of (department, description),
                   (department, description, estimated_hours), or
                   (department, description, estimated_hours, task_id) tuples.
                   estimated_hours defaults to 1.0 if omitted; task_id
                   defaults to None (execute()'s own synthetic fallback)
                   if omitted.

        Returns:
            List of results in original order
        """
        self.bus.emit("parallel_execution_start", {
            "num_tasks": len(tasks),
            "max_workers": self.max_workers
        })

        results = [None] * len(tasks)
        start_time = time.time()

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {}
            for i, task_tuple in enumerate(tasks):
                dept, desc, *rest = task_tuple
                estimated_hours = rest[0] if rest else 1.0
                task_id = rest[1] if len(rest) > 1 else None
                futures[executor.submit(self.execute, dept, desc, estimated_hours, task_id)] = i

            completed = 0
            for future in as_completed(futures):
                idx = futures[future]
                try:
                    results[idx] = future.result()
                    completed += 1
                    self.bus.emit("parallel_task_completed", {
                        "completed": completed,
                        "total": len(tasks)
                    })
                except Exception as e:
                    self.bus.emit("parallel_task_error", {
                        "index": idx,
                        "error": str(e)
                    })
                    results[idx] = {"error": str(e)}

        total_duration = time.time() - start_time
        self.bus.emit("parallel_execution_end", {
            "total_duration": total_duration,
            "tasks_completed": completed
        })

        return results
