"""
Agent State & Profile - Tracks agent identity, performance, and learned preferences.
Enables autonomous decision-making based on past experience and capabilities.
"""
import contextlib
import fcntl
import json
import threading
from dataclasses import dataclass, asdict, field
from typing import Any, Dict, List, Optional
from datetime import datetime, timedelta
from pathlib import Path

# Base hourly compensation by agent_type, before the skill_level multiplier.
# An unrecognized agent_type falls back to the flat rate this system used
# uniformly for every agent before compensation existed.
BASE_HOURLY_RATE_BY_TYPE = {
    "LeaderAgent": 250.0,
    "SpecialistAgent": 180.0,
    "ManagerAgent": 150.0,
    "CoordinatorAgent": 120.0,
}
DEFAULT_BASE_HOURLY_RATE = 100.0
SKILL_MULTIPLIER_BASE = 0.6
SKILL_MULTIPLIER_PER_LEVEL = 0.2  # skill 1 -> 0.8x, skill 3 -> 1.2x, skill 5 -> 1.6x


@dataclass
class AgentProfile:
    """Agent identity and expertise configuration."""
    agent_id: str
    name: str
    agent_type: str  # LeaderAgent, ManagerAgent, SpecialistAgent, CoordinatorAgent
    department: str
    expertise_areas: List[str]
    skill_level: int  # 1-5, where 5 is expert
    capabilities: List[str]
    constraints: List[str]
    max_concurrent_tasks: int = 3
    max_hours_per_week: float = 40.0

    def hourly_rate(self) -> float:
        """Derive an hourly cost from agent_type and skill_level, instead of
        billing every agent identically regardless of seniority."""
        base = BASE_HOURLY_RATE_BY_TYPE.get(self.agent_type, DEFAULT_BASE_HOURLY_RATE)
        multiplier = SKILL_MULTIPLIER_BASE + (SKILL_MULTIPLIER_PER_LEVEL * self.skill_level)
        return round(base * multiplier, 2)


@dataclass
class PerformanceMetrics:
    """Track agent performance over time."""
    tasks_completed: int = 0
    avg_quality_score: float = 0.0  # 1-5 scale
    avg_completion_time_hours: float = 0.0
    avg_cost_per_task: float = 0.0
    error_rate: float = 0.0  # 0-1 scale
    customer_satisfaction: float = 0.0  # 1-5 scale
    # Raw error count backing error_rate. Needed because error_rate itself
    # can't be un-averaged once a later success has diluted it - see the
    # bug this replaced, where error_rate only ever changed on a failing
    # task and so went stale (and then wrong) the moment a success followed.
    error_count: int = 0

    def update(self, quality: float, hours: float, cost: float, success: bool = True):
        """Update metrics with new task result using the incremental-mean
        formula (avg += (new - avg) / n) instead of averaging the running
        average with each new value. The latter isn't a mean at all: after
        a single task it's already off by 50% (avg = (0 + first_value) / 2),
        and it keeps overweighting whichever value arrived most recently
        rather than converging on the true per-task average.
        """
        self.tasks_completed += 1
        self.avg_quality_score += (quality - self.avg_quality_score) / self.tasks_completed
        self.avg_completion_time_hours += (hours - self.avg_completion_time_hours) / self.tasks_completed
        self.avg_cost_per_task += (cost - self.avg_cost_per_task) / self.tasks_completed
        if not success:
            self.error_count += 1
        self.error_rate = self.error_count / self.tasks_completed


@dataclass
class RelationshipScore:
    """Trust and collaboration history with other agents."""
    agent_id: str
    trust_score: float = 0.5  # 0-1 scale
    collaboration_count: int = 0
    last_collaboration: Optional[str] = None  # ISO timestamp


@dataclass
class AgentState:
    """Complete state of an agent including profile, metrics, relationships."""
    profile: AgentProfile
    metrics: PerformanceMetrics = field(default_factory=PerformanceMetrics)
    relationships: Dict[str, RelationshipScore] = field(default_factory=dict)
    current_workload: int = 0  # number of active tasks
    # Hours committed by those active tasks - kept in lockstep with
    # current_workload (incremented in add_task(), released in remove_task())
    # so is_available() can weigh a task's SIZE, not just whether another
    # task slot is free. Like current_workload, this is a live in-flight
    # total, not a true calendar-week accumulator: nothing resets it on a
    # period boundary, because nothing records *when* in the week a task
    # ran. That's an honest limitation, not the bug this checkpoint fixes -
    # see is_available()'s docstring.
    active_hours: float = 0.0
    learned_preferences: Dict[str, float] = field(default_factory=dict)  # task_type -> affinity
    # ISO timestamp when current tasks complete. Recomputed from active_hours
    # on every add_task()/remove_task() as "now + active_hours", the same
    # honest-projection shape active_hours itself documents: it assumes this
    # agent works its current backlog with no interruptions starting this
    # instant, not a real calendar/queue-aware ETA (nothing here tracks when
    # in the week a task actually started). None means no outstanding
    # backlog - there is nothing to be "available until".
    availability_until: Optional[str] = None

    def __post_init__(self):
        # Guards `relationships` against the exact "shared dict mutated from
        # one thread while another iterates it" crash checkpoint 113 fixed
        # for AgentRegistry/PerformanceAnalytics's own save() paths, one
        # level deeper: update_trust_with_agent() mutates THIS agent's own
        # relationships dict directly (task_executor_v2.py calls it on
        # self.agent_state from whichever department-head thread just
        # finished a delegation), with no registry-level lock in scope at
        # all, while AgentRegistry.collaboration_summary() iterates every
        # registered agent's relationships from a completely different
        # thread (a report request, the dashboard's collaboration panel).
        # Confirmed live: 3,000 concurrent update_trust_with_agent() calls
        # on one agent crashed 8 reader threads looping a bare
        # `state.relationships.items()` with "RuntimeError: dictionary
        # changed size during iteration" (see checkpoint 129's Next Steps
        # and tests/test_agent_registry_reader_race.py). Not a dataclass
        # field - asdict()/the JSON save path only walk declared fields, so
        # a plain instance attribute set here never reaches disk and never
        # needs a (de)serialization case of its own. RLock so a method that
        # already holds it can safely call another that also takes it.
        self._lock = threading.RLock()

    def is_available(self, task_hours: float) -> bool:
        """Check if agent has capacity for new task.

        `task_hours` was accepted and documented ("capacity for new task")
        since this method was written, but the body never referenced it -
        confirmed live: an agent with current_workload well under
        max_concurrent_tasks reported available for a 1-hour task and a
        10,000,000-hour task identically, because nothing ever compared
        task_hours to anything. max_hours_per_week existed the whole time
        as the field this should have been checked against, and was only
        ever read here as a static on/off switch (<= 0), never as an actual
        cap. Now a task that alone - or added to whatever this agent is
        already carrying - would blow the weekly hour budget is correctly
        reported unavailable, same as a task that would blow the concurrent-
        task-count budget already was.
        """
        if self.current_workload >= self.profile.max_concurrent_tasks:
            return False
        if self.profile.max_hours_per_week <= 0:
            return False
        if self.active_hours + task_hours > self.profile.max_hours_per_week:
            return False
        return True

    def add_task(self, hours: float = 1.0):
        """Increment current workload and the hours it commits, and refresh
        availability_until to match (see its own field comment for exactly
        what the projection does and doesn't mean)."""
        self.current_workload = min(self.current_workload + 1, self.profile.max_concurrent_tasks)
        self.active_hours += hours
        self._refresh_availability_until()

    def remove_task(self, hours: float = 1.0):
        """Decrement current workload and release the hours it committed,
        and refresh availability_until to match."""
        self.current_workload = max(self.current_workload - 1, 0)
        self.active_hours = max(0.0, self.active_hours - hours)
        self._refresh_availability_until()

    def _refresh_availability_until(self):
        """Recompute availability_until from the current active_hours total.
        None (no outstanding backlog) once active_hours drops back to zero -
        see the field's own comment for why this is a live projection, not a
        real calendar-aware ETA."""
        if self.active_hours <= 0:
            self.availability_until = None
        else:
            self.availability_until = (datetime.utcnow() + timedelta(hours=self.active_hours)).isoformat()

    def record_performance(self, quality: float, hours: float, cost: float, success: bool = True):
        """Record task result in metrics."""
        self.metrics.update(quality, hours, cost, success)

    def update_trust_with_agent(self, other_agent_id: str, delta: float):
        """Update trust score with another agent (delta: -1 to +1)."""
        with self._lock:
            if other_agent_id not in self.relationships:
                self.relationships[other_agent_id] = RelationshipScore(other_agent_id)

            rel = self.relationships[other_agent_id]
            rel.trust_score = max(0, min(1, rel.trust_score + delta))
            rel.collaboration_count += 1
            rel.last_collaboration = datetime.utcnow().isoformat()

    def relationships_snapshot(self) -> Dict[str, RelationshipScore]:
        """A point-in-time copy of the `relationships` dict, safe for a
        caller on another thread to iterate without racing
        update_trust_with_agent() for the dict structure itself (see its own
        lock comment, and __post_init__'s) - the crash this closes is
        specifically "dictionary changed size during iteration" on
        `relationships`. The copy is shallow: each entry is still the same
        live RelationshipScore object update_trust_with_agent() may later
        mutate in place (trust_score/collaboration_count/last_collaboration),
        so a caller reading those fields after the snapshot can still see a
        value as of a slightly later moment than the copy - an acceptable,
        pre-existing level of staleness (no different from reading any other
        live counter elsewhere in this codebase), not the structural crash
        this method exists to prevent."""
        with self._lock:
            return dict(self.relationships)

    def learn_preference(self, task_type: str, affinity: float):
        """Record agent's affinity for task types (1=love, 0=neutral, -1=hate)."""
        self.learned_preferences[task_type] = affinity


class AgentRegistry:
    """Central registry and persistence for all agent states."""

    def __init__(self, data_file: str = "data/agent_states.json"):
        self.data_file = Path(data_file)
        self.lock_file = self.data_file.with_suffix(".lock")
        self.agents: Dict[str, AgentState] = {}
        # Guards register()'s check-then-act (below) AND save() itself -
        # two threads racing to register the same brand-new agent_id for
        # the first time could otherwise each create and cache a separate
        # AgentState, one of which silently loses every update made to it
        # afterward. Also closes a second, separately-proven race: nothing
        # previously serialized save() against concurrent callers outside
        # register() (task_executor_v2.py calls
        # agent_state_registry.save() directly on its own, per-task,
        # per-department-thread completion path) - the same
        # concurrent-full-file-rewrite corruption proven live in
        # budgets.py's identical unguarded save() (see its own lock
        # comment for the repro). RLock, not Lock, so register()'s
        # already-held lock can call self.save() without deadlocking.
        self._lock = threading.RLock()
        # This RLock alone does NOT make cross-PROCESS access safe - it only
        # ever serializes threads sharing this one Python object, the exact
        # gap checkpoints 137/138 closed for budgets.py/workflows.py via
        # fcntl.flock, per README.md's own `serve` row (web_server.py and a
        # separately-invoked main_v2.py CLI command, each its own process,
        # each reading and writing the same data/agent_states.json).
        # Confirmed live here too (see
        # tests/test_agent_registry_cross_process_lock.py): two real
        # python3 subprocesses, each a fresh AgentRegistry, each
        # register()-ing 40 distinct new agent_ids against one shared data
        # file with no coordination beyond the pre-fix in-process-only
        # RLock, hit the identical torn-file `JSONDecodeError` checkpoints
        # 137/138 already proved for budgets.py/workflows.py - and even on
        # the runs that didn't crash, whichever process's save() landed
        # last silently overwrote the file with only ITS OWN 40 agents,
        # dropping the other's 40 outright (40 on disk, not the real 80).
        #
        # Fixed the same way (_locked(), below) but NOT identically to
        # budgets.py/workflows.py's reload: those classes' every mutation
        # happens inside a method that is itself wrapped in _locked(), so
        # reloading by overwriting an already-known entry's __dict__ from
        # disk is always safe - there is no in-memory change to that entry
        # that could have happened outside the critical section. AgentState
        # is different: task_executor_v2.py calls add_task()/remove_task()/
        # record_performance() directly on an AgentState object it already
        # holds (protected only by that object's own per-instance lock, see
        # AgentState.__post_init__), with NO registry-level lock held at
        # all, and only calls registry.save() afterward to persist it. An
        # overwrite-from-disk reload here would silently discard that exact
        # unsaved mutation the instant another thread's register() or
        # save() reloaded in between - a real regression a first draft of
        # this fix produced before this comment, not a theoretical one.
        # So _locked()'s reload for this class is MERGE-ONLY: it adds any
        # agent_id present on disk but not yet in self.agents (so register()
        # can see a sibling process's new agent before deciding to create
        # one of its own, and so save() can pick up a sibling's new agents
        # instead of wiping them out), and leaves every already-known
        # agent_id's AgentState object completely untouched - see load()'s
        # own docstring.
        self._cross_process_depth = 0
        self._cross_process_handle = None
        with self._locked():
            pass

    @contextlib.contextmanager
    def _locked(self, reload: bool = True):
        """Acquire both the in-process RLock and a cross-process fcntl
        lock on `self.lock_file`, so no two processes' save() calls can
        ever interleave their writes. Every path that can reach save()
        (register(), save() itself, and the constructor's initial load)
        goes through this.

        Unlike budgets.py's/workflows.py's `_locked()`, `reload=True` here
        does a MERGE-ONLY reload (see load()) rather than an overwrite:
        AgentState fields are routinely mutated directly by callers
        (task_executor_v2.py's add_task()/remove_task()/
        record_performance()) outside of any registry-held lock, between
        a get()/register() call and a later, separate save() call -
        overwriting an already-known agent's in-memory object from disk on
        every reload would silently discard that exact in-flight mutation
        right before it was persisted. Merge-only reload still closes the
        two real, demonstrated gaps (a sibling process's brand-new
        agent_id going unseen by register()'s duplicate check, and save()
        wiping out a sibling's already-saved new agents) without risking
        that regression. The real, remaining, deliberately-undosed limit:
        if two different OS processes independently mutate the SAME
        agent_id's fields (not just add distinct new ones) before either
        saves, whichever saves last still wins outright for that agent's
        record - this fix does not add per-field merging, only
        per-agent-id merging of entries a process didn't know about yet.

        Reentrant across nested calls within this same process/thread
        (e.g. register() calling self.save() while both are `_locked()`):
        `_cross_process_depth` tracks nesting the same way threading.RLock
        already does for `self._lock`, so only the outermost entry
        actually takes the flock (and, if requested, reloads).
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
        """Load agent states from file.

        MERGE-ONLY: an agent_id already present in self.agents is left
        completely untouched - only an agent_id this process has never
        seen before gets added. See `_locked()`'s docstring for why this
        deliberately differs from budgets.py's/workflows.py's load(),
        which overwrites an already-known entry's fields from disk on
        every reload. That overwrite is safe there because every mutation
        to a DepartmentBudget/WorkflowInstance happens inside the same
        `_locked()` critical section that just reloaded it; it is NOT safe
        here, because AgentState fields are mutated directly by callers
        (task_executor_v2.py) outside of any registry-held lock, between a
        get()/register() call and a later, separate save() call - an
        overwrite would silently discard that in-flight mutation the
        instant another thread's register()/save() reloaded in between.
        """
        if self.data_file.exists():
            with open(self.data_file) as f:
                data = json.load(f)
                # Reconstruct AgentState objects from JSON
                for agent_id, agent_data in data.items():
                    if agent_id in self.agents:
                        continue
                    profile_data = agent_data["profile"]
                    profile = AgentProfile(**profile_data)

                    metrics_data = agent_data["metrics"]
                    metrics = PerformanceMetrics(**metrics_data)

                    # Reconstruct relationships
                    relationships = {}
                    for rel_id, rel_data in agent_data.get("relationships", {}).items():
                        relationships[rel_id] = RelationshipScore(**rel_data)

                    state = AgentState(
                        profile=profile,
                        metrics=metrics,
                        relationships=relationships,
                        current_workload=agent_data.get("current_workload", 0),
                        active_hours=agent_data.get("active_hours", 0.0),
                        learned_preferences=agent_data.get("learned_preferences", {}),
                        availability_until=agent_data.get("availability_until")
                    )
                    self.agents[agent_id] = state

    def save(self):
        """Persist agent states to file.

        Routed through `_locked()` (reload=True, the default) rather than
        a bare file write: task_executor_v2.py calls this directly, after
        mutating an AgentState it already holds, from whichever
        department-head thread just finished a task - the merge-only
        reload picks up any agent a sibling OS process has registered and
        saved since this process last loaded, so this process's own
        full-dict dump doesn't wipe that agent out (the 40-on-disk-instead-
        of-80 data loss confirmed live before this fix - see `_locked()`'s
        own docstring for the demonstrated repro and the narrower,
        documented limit this does NOT close).
        """
        with self._locked():
            self.data_file.parent.mkdir(parents=True, exist_ok=True)
            data = {}
            for agent_id, state in self.agents.items():
                data[agent_id] = {
                    "profile": asdict(state.profile),
                    "metrics": asdict(state.metrics),
                    "relationships": {rel_id: asdict(rel) for rel_id, rel in state.relationships.items()},
                    "current_workload": state.current_workload,
                    "active_hours": state.active_hours,
                    "learned_preferences": state.learned_preferences,
                    "availability_until": state.availability_until
                }
            with open(self.data_file, 'w') as f:
                json.dump(data, f, indent=2)

    def register(self, profile: AgentProfile) -> AgentState:
        """Register a new agent or return existing. Double-checked locking:
        the common case (already registered) never touches the lock.

        The `_locked()` entry below reloads (merge-only) before the second
        check, so a sibling OS process's own register() of this exact
        agent_id since this process last loaded is now visible here too -
        without this, two processes racing to register the same brand-new
        agent_id each created and saved their own separate AgentState, and
        whichever process's save() ran last silently won, orphaning every
        update the other had already made to the one that lost.
        """
        if profile.agent_id in self.agents:
            return self.agents[profile.agent_id]

        with self._locked():
            if profile.agent_id in self.agents:  # a sibling thread or process may have won the race
                return self.agents[profile.agent_id]
            state = AgentState(profile=profile)
            self.agents[profile.agent_id] = state
            self.save()
        return state

    def get(self, agent_id: str) -> Optional[AgentState]:
        """Retrieve agent state."""
        return self.agents.get(agent_id)

    def collaboration_summary(self) -> List[Dict[str, Any]]:
        """Every recorded trust relationship across all registered agents.

        update_trust_with_agent() has written RelationshipScore.collaboration_count
        and last_collaboration on every real delegation since trust feedback went
        live (checkpoint 61) - but nothing has ever read either field back:
        grep for both outside their own declaration/write site turns up only
        test assertions, no report, no dashboard, no decision path. Confirmed
        live before this method existed: ten real delegations between two
        agents drove trust_score to 1.0 and collaboration_count to 10, and
        generate_report()'s output was unchanged either way.

        Relationships are directional, not a symmetric pair - update_trust_with_agent()
        is only ever called on the delegator's own AgentState, recording that
        agent's view of the delegate (task_executor_v2.py never calls the
        reverse). So each entry here is one agent's recorded history with
        another, not a deduplicated two-agent pair.

        Two dicts are iterated here, mutated from two different kinds of
        caller - `self.agents` itself (grown by register(), which already
        holds `self._lock` while it does) and, one level deeper, each
        individual state's own `relationships` (grown by
        update_trust_with_agent(), which holds that *state's* own lock, not
        this registry's - see AgentState.__post_init__). Both are taken:
        `self._lock` for the outer iteration (the same "hold the lock across
        the whole body" shape checkpoint 113 established for save()), and
        each state's `relationships_snapshot()` for the inner one, so a
        concurrent register() and a concurrent update_trust_with_agent() can
        no longer crash this method the way both were confirmed to
        (checkpoint 129).
        """
        with self._lock:
            summary = []
            for agent_id, state in self.agents.items():
                for other_id, rel in state.relationships_snapshot().items():
                    summary.append({
                        "from_agent": agent_id,
                        "to_agent": other_id,
                        "trust_score": rel.trust_score,
                        "collaboration_count": rel.collaboration_count,
                        "last_collaboration": rel.last_collaboration,
                    })
            return summary

    def all(self) -> Dict[str, AgentState]:
        """Get all agents, as a snapshot copy - not the live `self.agents`
        dict.

        Every real caller (budgets.py's CapacityManager.snapshot()/
        departments()/organization_utilization()) iterates the returned
        dict's `.values()` *after* this call returns, in the caller's own
        frame - a lock held only for this method's body can't protect an
        iteration that happens once the lock has already been released.
        Confirmed live: a reader looping `all().values()` while register()
        inserted new agents from another thread crashed with "RuntimeError:
        dictionary changed size during iteration" (checkpoint 129). Taking
        the snapshot under `self._lock` is enough on its own - once copied,
        later mutations to `self.agents` can't affect a now-independent
        dict, so the caller needs no lock of its own to iterate it safely.
        """
        with self._lock:
            return dict(self.agents)

    def available_agents(self, skill_required: Optional[str] = None,
                          task_hours: float = 1.0) -> List[AgentState]:
        """Get agents available for work, optionally filtered by skill.

        `task_hours` reaches `is_available()` unchanged - it used to be
        hardcoded to `1.0` here regardless of the real task, so a delegate
        already carrying 38 of their 40 weekly hours still came back
        "available" for a task that would need 10 more. `is_available()`
        itself has checked `task_hours` against the weekly cap correctly
        since it was fixed (see its own docstring); this call site just
        never passed the real number through. The default of `1.0`
        preserves every caller that doesn't know or care about the task's
        actual size (e.g. tests/test_agent_decisions.py's demo).

        The whole body runs under `self._lock` (checkpoint 113's "hold the
        lock across the whole body" shape, applied here for the first time)
        - unlike all(), nothing needs to escape past this method's return
        still referencing live registry state: the result is a fresh list
        of AgentState *references*, but filtering/sorting it is already done
        by the time this returns, so no further iteration of `self.agents`
        itself happens in the caller's frame. Confirmed live before this
        fix: the same "dictionary changed size during iteration" crash as
        all(), triggered by the list comprehension over `self.agents.values()`
        below racing register().
        """
        with self._lock:
            available = [
                state for state in self.agents.values()
                if state.is_available(task_hours)
            ]

            if skill_required:
                available = [
                    state for state in available
                    if skill_required in state.profile.expertise_areas
                ]

            # Sort by affinity for task type (if known) and then by availability.
            #
            # learned_preferences is only ever written keyed by an agent's own
            # department (learn_preference(self.department, ...) in
            # task_executor_v2.py's _run_locked()) - never by a skill tag.
            # skill_required is a skill/expertise string like "backend", and the
            # one real production caller (agent_decisions.py's
            # find_best_delegate()) passes no skill_required at all, so this key
            # was always either a skill tag that can never be a learned_preferences
            # key, or None, which can't be a dict key either - the affinity term
            # evaluated to the hardcoded default for every candidate, every time,
            # silently degenerating "sort by affinity, then availability" into
            # "sort by availability" alone. Confirmed live: a candidate with
            # learned_preferences={"engineering": 1.0} (max real affinity for
            # their own department's work) sorted behind a zero-affinity peer
            # purely on lower workload. Same key-mismatch shape checkpoint 99
            # already fixed in agent_decisions.py's rank_candidate()/decide() -
            # keying on the agent's own department instead asks the question
            # this factor is meant to answer (does this agent like their own
            # kind of work), the same way those two sites now do.
            return sorted(available, key=lambda s: (-s.learned_preferences.get(s.profile.department, 0), s.current_workload))


# Global registry instance
agent_registry = AgentRegistry()
