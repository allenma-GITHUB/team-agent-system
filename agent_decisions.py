"""
Agent Decision Engine - Autonomous decision-making for agents.
Agents decide: should I do this? Who should do this? Can I do this now?
"""
from typing import Optional, List, Tuple
from dataclasses import dataclass
from agent_state import AgentState, agent_registry as _default_agent_registry


@dataclass
class DecisionContext:
    """Information about a task requiring a decision."""
    task_id: str
    task_type: str  # e.g., "code_review", "design", "analysis"
    required_skills: List[str]
    complexity: float  # 0-1 scale
    urgency: float  # 0-1 scale (deadline pressure)
    estimated_hours: float
    required_approval_level: int  # 1-5, where 5 requires executive approval


@dataclass
class DecisionResult:
    """Result of an agent's decision."""
    decision: str  # "execute", "delegate", "escalate", "reject"
    assigned_agent_id: Optional[str]
    reasoning: str
    confidence: float  # 0-1 scale
    approval_required: bool
    recommended_deadline: Optional[float] = None  # hours from now


class AgentDecisionEngine:
    """Decision-making logic for agents processing tasks."""

    def __init__(self, agent_state: AgentState, registry=None):
        self.agent = agent_state
        # Defaults to the shared global agent registry; tests (or a caller
        # managing an isolated set of agents) can inject their own instead.
        self.registry = registry or _default_agent_registry

    def can_execute(self, context: DecisionContext) -> Tuple[bool, str]:
        """Can this agent execute the task?"""
        # Check capability match
        skill_gaps = set(context.required_skills) - set(self.agent.profile.expertise_areas)
        if skill_gaps and self.agent.profile.skill_level < 4:
            return False, f"Missing expertise in: {', '.join(skill_gaps)}"

        # Check availability
        if not self.agent.is_available(context.estimated_hours):
            return False, "Insufficient capacity or workload limits"

        # Check constraints
        for constraint in self.agent.profile.constraints:
            if constraint == "cannot_execute_alone" and context.complexity > 0.7:
                return False, "Task too complex to execute alone"
            if constraint == "needs_approval_over_50k" and context.task_id.startswith("high_budget"):
                return False, "High-budget tasks need approval"

        return True, "Ready to execute"

    def should_execute(self, context: DecisionContext) -> bool:
        """Should this agent execute given preference and affinity?"""
        affinity = self.agent.learned_preferences.get(context.task_type, 0.0)

        # If highly preferred, execute
        if affinity > 0.7:
            return True

        # If disliked, delegate if possible
        if affinity < -0.5:
            return False

        # Neutral: decide based on workload and urgency. Getting full alone
        # used to always delegate, regardless of context.urgency - the field
        # existed, every caller populated it, and this comment already
        # claimed the branch read it, but nothing ever did (confirmed live:
        # a near-full agent delegated identically at urgency 0.1 and 0.9).
        # 0.5 is this field's own documented neutral point (the default
        # every real task currently passes), so treating >= 0.5 as "urgent
        # enough to delegate" keeps that existing, always-0.5 production
        # path delegating exactly as before - only a caller that actually
        # differentiates urgency (today: tests; later: a real deadline
        # signal) can now get a different answer.
        if self.agent.current_workload >= self.agent.profile.max_concurrent_tasks * 0.8:
            if context.urgency >= 0.5:
                return False  # Full and urgent: hand off to someone with room
            return True  # Full but not urgent: no rush, finish it myself

        return True  # Moderate preference + available = execute

    def find_best_delegate(self, context: DecisionContext) -> Optional[AgentState]:
        """Find best agent to delegate to.

        Excludes this agent: available_agents() returns everyone available,
        including the caller, so without this filter an agent could rank
        itself top and "delegate" a task to itself. That was harmless only
        while nothing acted on a delegate decision - once delegation
        actually executes, handing work back to the same cached agent
        re-enters its own non-reentrant lock and deadlocks the thread.

        Filters on the full required_skills set, not just required_skills[0]
        (checkpoint 38/39's noted follow-up). A task can name skills from
        more than one department - infer_required_skills("Troubleshoot this
        and review the deployment") returns ["problem_solving",
        "deployment"] - and the real delegate may only match a skill that
        isn't first in that list. Checked live before this fix: a sales_head
        delegating that exact task got no candidate at all, because only
        "problem_solving" was ever checked and no registered agent has it,
        even though engineering_head is a genuine match on "deployment".
        available_agents() itself stays single-skill (it has its own tests
        and one other caller); the broader match happens here by fetching
        the unfiltered pool and testing for any overlap instead of equality
        with one tag.

        Candidates that clear the filter above are then ranked, and ranking
        rewards covering MORE of required_skills, not just any overlap
        (checkpoint 40's follow-up). Filtering alone left a candidate
        matching one required skill and a candidate matching all of them
        scoring identically, because rank_candidate()'s skill axis only
        looked at skill_level - a coverage factor now scores the fraction
        of required_skills each candidate actually has.

        available_agents() is now called with context.estimated_hours
        instead of no argument at all. It used to default to checking every
        candidate's capacity against a hardcoded 1.0 hours regardless of the
        real task - confirmed live: a candidate already at 38 of their 40
        weekly hours still came back "available" for a 10-hour task, so a
        decide() caller with no willing/fitting delegate silently got one
        who could not actually take the work on. is_available() itself
        already checked task_hours against the weekly cap correctly; this
        was the one real call site that never passed the real number in.
        """
        required_skills = set(context.required_skills)
        candidates = [
            # available_agents() used to be called with no task_hours at all,
            # so it checked every candidate's capacity against a hardcoded
            # 1.0 hours regardless of context.estimated_hours - confirmed
            # live: a candidate at 38 of 40 weekly hours came back
            # "available" for a 10-hour task that is_available(10.0) itself
            # correctly refuses. Passing the real estimate through means a
            # candidate who cannot actually fit this task is excluded before
            # ranking, not just theoretically disqualified by a method
            # nothing here called with the right number.
            candidate for candidate in self.registry.available_agents(task_hours=context.estimated_hours)
            if candidate.profile.agent_id != self.agent.profile.agent_id
            and (not required_skills or required_skills & set(candidate.profile.expertise_areas))
        ]

        if not candidates:
            return None

        # Rank candidates by:
        # 1. Skill level match
        # 2. Breadth of required-skill coverage
        # 3. Affinity for task type
        # 4. Current workload (prefer less busy)
        # 5. Trust score with delegator

        def rank_candidate(candidate: AgentState) -> float:
            skill_match = candidate.profile.skill_level / 5.0

            # Checkpoint 40 left this scored identically for a candidate
            # matching one required skill and one matching all of them -
            # skill_match only looks at skill_level, never at how much of
            # required_skills a candidate actually covers. required_skills
            # is already known non-empty in this branch (the `required_skills
            # and` guard above short-circuits candidates to "everyone" when
            # it's empty), so coverage here measures real breadth, not an
            # edge case: 1.0 when a candidate matches every required skill,
            # proportionally less otherwise.
            coverage = (
                len(required_skills & set(candidate.profile.expertise_areas)) / len(required_skills)
                if required_skills else 1.0
            )

            # context.task_type is always the *delegator's* own department
            # (task_executor_v2.py sets task_type=self.department on every
            # DecisionContext it builds) - candidate.learned_preferences is
            # only ever written keyed by the candidate's *own* department
            # (learn_preference(self.department, ...) in _run_locked()). A
            # candidate always sits in a different department than the
            # delegator (one head per department), so this lookup's key can
            # never be present in a candidate's dict - it misses every time
            # and silently falls back to the hardcoded default, making this
            # a dead, always-0.5 term in every real ranking. Keying on the
            # candidate's own department instead asks the question this
            # factor is meant to answer - does the candidate like their own
            # kind of work - the same way self.agent's affinity below
            # already correctly reads self.department (context.task_type
            # happens to equal it for whoever currently holds the task).
            affinity = (candidate.learned_preferences.get(candidate.profile.department, 0) + 1) / 2  # 0-1
            workload_factor = (candidate.profile.max_concurrent_tasks - candidate.current_workload) / candidate.profile.max_concurrent_tasks
            trust_factor = self.agent.relationships.get(candidate.profile.agent_id, None)
            trust = trust_factor.trust_score if trust_factor else 0.5

            return (
                skill_match * 0.35 + coverage * 0.2 + affinity * 0.25
                + workload_factor * 0.15 + trust * 0.05
            )

        best = max(candidates, key=rank_candidate)
        return best if rank_candidate(best) > 0.5 else None

    def requires_approval(self, context: DecisionContext) -> bool:
        """Does this task require approval?"""
        if context.required_approval_level > self.agent.profile.skill_level:
            return True

        # High-complexity or high-cost decisions need approval
        if context.complexity > 0.8 or context.estimated_hours > 16:
            return True

        return False

    def decide(self, context: DecisionContext) -> DecisionResult:
        """Make a decision about the task."""

        # Check if we can execute at all
        can_do, reason = self.can_execute(context)
        if not can_do:
            # Try to delegate
            delegate = self.find_best_delegate(context)
            if delegate:
                return DecisionResult(
                    decision="delegate",
                    assigned_agent_id=delegate.profile.agent_id,
                    reasoning=f"Delegating to {delegate.profile.name}: {delegate.profile.agent_type}. (Own reason: {reason})",
                    confidence=0.8,
                    approval_required=False
                )
            else:
                return DecisionResult(
                    decision="escalate",
                    assigned_agent_id=None,
                    reasoning=f"Cannot execute ({reason}) and no suitable delegates available. Escalating.",
                    confidence=0.6,
                    approval_required=True
                )

        # We can do it - should we?
        #
        # should_execute()=False with no delegate used to fall straight
        # through to the "We're executing" return below, with nothing to
        # show that should_execute() had just said no - confirmed live: a
        # solo agent given a task with affinity -0.9 (strongly disliked)
        # and no other registered agent to hand it to got back
        # decision="execute", confidence=0.9, reasoning="Executing with
        # skill level 4/5, affinity: -0.9" - byte-for-byte what a happily
        # chosen execution produces, with no trace that should_execute()
        # had already determined this agent shouldn't be the one doing it.
        # The same silent-fallback shape task_executor_v2._dispatch_delegation's
        # docstring calls out and exists specifically to avoid, one layer
        # up: the record must say a decision was overridden by necessity,
        # not quietly present it as the agent's preferred choice.
        forced_despite_preference = False
        if not self.should_execute(context):
            # Try to delegate to someone who likes it more
            delegate = self.find_best_delegate(context)
            if delegate:
                # Same key mismatch as rank_candidate()'s affinity term:
                # context.task_type is self.department, not delegate's -
                # delegate.learned_preferences never has that key, so this
                # always evaluated to `0 - self.agent's own affinity`, not
                # an actual comparison against the delegate's affinity.
                # Reading the delegate's own department gives the real
                # value; self.agent's side was already correct (its own
                # department IS context.task_type here).
                affinity_diff = delegate.learned_preferences.get(delegate.profile.department, 0) - \
                               self.agent.learned_preferences.get(context.task_type, 0)
                return DecisionResult(
                    decision="delegate",
                    assigned_agent_id=delegate.profile.agent_id,
                    reasoning=f"Delegating to {delegate.profile.name} who has higher affinity ({affinity_diff:.1f} difference)",
                    confidence=0.75,
                    approval_required=False
                )
            forced_despite_preference = True

        # We're executing
        needs_approval = self.requires_approval(context)

        if forced_despite_preference:
            return DecisionResult(
                decision="execute",
                assigned_agent_id=self.agent.profile.agent_id,
                reasoning=(f"should_execute() said this task should have been delegated "
                           f"(affinity: {self.agent.learned_preferences.get(context.task_type, 0):.1f} "
                           f"or workload too high), but no suitable delegate was available - "
                           f"executing anyway with skill level {self.agent.profile.skill_level}/5"),
                # Lower and flat, like the can_execute()=False/no-delegate escalation
                # above (0.6): the uncertainty here is in the decision itself (this
                # agent didn't want the task and had no choice), not in its skill at
                # performing it, so the skill-scaled formula below would overstate
                # confidence in a decision the engine just said it wouldn't prefer.
                confidence=0.6,
                approval_required=needs_approval,
                recommended_deadline=context.estimated_hours
            )

        return DecisionResult(
            decision="execute",
            assigned_agent_id=self.agent.profile.agent_id,
            reasoning=f"Executing with skill level {self.agent.profile.skill_level}/5, affinity: {self.agent.learned_preferences.get(context.task_type, 0):.1f}",
            confidence=min(0.95, 0.5 + self.agent.profile.skill_level * 0.1),
            approval_required=needs_approval,
            recommended_deadline=context.estimated_hours
        )


class OrganizationDecisionMaker:
    """High-level decisions made by leadership (LeaderAgent)."""

    def __init__(self, leader_agent_id: str, registry=None):
        registry = registry or _default_agent_registry
        self.leader = registry.get(leader_agent_id)
        if not self.leader or self.leader.profile.agent_type != "LeaderAgent":
            raise ValueError(f"Agent {leader_agent_id} is not a LeaderAgent")

    def approve_decision(self, decision: DecisionResult, budget_available: float) -> bool:
        """Leader approves or rejects a decision."""
        if not decision.approval_required:
            return True

        # Check budget
        #
        # `if decision.recommended_deadline` would treat a legitimately
        # 0-hour decision (decide() sets recommended_deadline=context.
        # estimated_hours verbatim for every "execute" DecisionResult) as
        # falsy and fall back to the $500 mock cost instead of the real
        # $0 - the same truthy-zero bug budgets.BudgetManager's own
        # approve_decision() (its sibling bridge for this exact dataclass)
        # was already fixed to avoid, just never closed here. Confirmed
        # live: a zero-hour decision gated by approval_level alone (not
        # size) was rejected against a $10 budget_available because this
        # read it as "no estimate given" and billed $500. Only a real
        # absence (None, as every delegate/escalate DecisionResult leaves
        # it) should fall back to the mock cost.
        estimated_cost = (
            decision.recommended_deadline * 100
            if decision.recommended_deadline is not None else 500
        )
        if estimated_cost > budget_available:
            return False

        # Check strategic alignment (simplified)
        if decision.confidence < 0.6:
            return False

        return True

    def resolve_conflict(self, agent1_decision: DecisionResult, agent2_decision: DecisionResult) -> DecisionResult:
        """Resolve conflicting decisions (e.g., timeline disputes)."""
        # Merge decisions, preferring higher confidence
        if agent1_decision.confidence > agent2_decision.confidence:
            return agent1_decision
        return agent2_decision
