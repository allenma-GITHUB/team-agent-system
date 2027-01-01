"""
Performance Tracking & Analytics - Measures and reports on agent and system metrics.
Provides data-driven insights for optimization and learning.
"""
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple, Any
from datetime import datetime, timedelta
from pathlib import Path
import contextlib
import fcntl
import json
import statistics
import threading

from agent_state import agent_registry as _default_agent_registry
from budgets import budget_manager as _default_budget_manager, capacity_manager as _default_capacity_manager
from visualization import bar_chart


def _format_amount(amount: float) -> str:
    """Dollar amount for a report line, enough decimals to stay honest
    about a sub-$1 total - 2 decimals round a few cents of llm_tokens
    spend down to "$0.00", which looks identical to no spend at all."""
    return f"${amount:,.2f}" if amount >= 1 else f"${amount:,.5f}"


@dataclass
class AgentMetrics:
    """Metrics for a single agent over time."""
    agent_id: str
    name: str
    department: str

    # Performance data
    tasks_completed: int = 0
    total_duration_hours: float = 0.0
    total_cost: float = 0.0
    quality_scores: List[float] = field(default_factory=list)
    error_count: int = 0

    # Computed metrics
    avg_quality: float = 0.0
    avg_duration_hours: float = 0.0
    cost_per_task: float = 0.0
    success_rate: float = 0.0

    last_updated: str = field(default_factory=lambda: datetime.utcnow().isoformat())

    def update(self, quality: float, duration: float, cost: float, success: bool):
        """Record task result."""
        self.tasks_completed += 1
        self.quality_scores.append(quality)
        self.total_duration_hours += duration
        self.total_cost += cost
        if not success:
            self.error_count += 1
        self._compute_metrics()

    def _compute_metrics(self):
        """Compute derived metrics."""
        if self.tasks_completed > 0:
            self.avg_quality = statistics.mean(self.quality_scores) if self.quality_scores else 0.0
            self.avg_duration_hours = self.total_duration_hours / self.tasks_completed
            self.cost_per_task = self.total_cost / self.tasks_completed
            self.success_rate = (self.tasks_completed - self.error_count) / self.tasks_completed

    def get_quality_trend(self, window: int = 5) -> Tuple[float, str]:
        """Get recent quality trend: the last `window` scores vs. whatever
        came before them.

        Requires more than `window` scores, not merely `window` of them.
        At exactly `window` total scores there is no "before" - `recent`
        would be the entire history, so the old `< window` cutoff let
        `older` fall back to `self.quality_scores[:window]`, which at that
        exact count is the *same* `window` elements as `recent`. That's not
        a dampened signal, it's a guaranteed-identical one: recent_avg ==
        older_avg by construction, so a textbook monotonic decline (e.g.
        5,4,3,2,1) read "stable" right at the one moment this method first
        stops returning "insufficient_data" and starts being trusted by
        get_recommendations()'s quality_decline check. Confirmed live
        before this fix (see tests/test_quality_trend_window_boundary.py).

        Below `window*2` total scores there still isn't a full second
        window of history, but `older` now only ever draws from scores
        strictly before `recent` (`scores[:-window]`), never from scores
        `recent` already includes - so the two windows can no longer
        overlap at all, at any count. At `window*2` or above, both windows
        are full and disjoint, same as before."""
        if len(self.quality_scores) < window + 1:
            return 0.0, "insufficient_data"

        recent = self.quality_scores[-window:]
        older = (self.quality_scores[-window*2:-window] if len(self.quality_scores) >= window*2
                 else self.quality_scores[:-window])

        recent_avg = statistics.mean(recent)
        older_avg = statistics.mean(older) if older else recent_avg

        trend = recent_avg - older_avg
        direction = "improving" if trend > 0.1 else "declining" if trend < -0.1 else "stable"

        return trend, direction


@dataclass
class DepartmentMetrics:
    """Aggregated metrics for a department."""
    department: str
    agent_ids: List[str] = field(default_factory=list)

    total_tasks: int = 0
    avg_quality: float = 0.0
    avg_cost_per_task: float = 0.0
    success_rate: float = 0.0

    last_updated: str = field(default_factory=lambda: datetime.utcnow().isoformat())

    def compute_from_agents(self, agent_metrics: Dict[str, AgentMetrics]):
        """Compute department metrics from agents."""
        agents = [m for m in agent_metrics.values() if m.department == self.department]
        self.agent_ids = [a.agent_id for a in agents]

        if not agents:
            return

        # No "> 0" filter here: every entry in `agents` already has at least
        # one completed task (AgentMetrics is only created by record_task(),
        # which updates it immediately), so a genuine zero average (e.g. an
        # agent whose tasks all took 0 hours) is real data, not "no data
        # yet" - filtering it out would both skew the mean and, when it's
        # the only agent, crash statistics.mean() on an empty list.
        self.total_tasks = sum(a.tasks_completed for a in agents)
        self.avg_quality = statistics.mean([a.avg_quality for a in agents])
        self.avg_cost_per_task = statistics.mean([a.cost_per_task for a in agents])
        self.success_rate = statistics.mean([a.success_rate for a in agents])


@dataclass
class SystemMetrics:
    """Overall system performance metrics."""
    total_tasks: int = 0
    total_cost: float = 0.0
    avg_quality: float = 0.0
    avg_turnaround_time: float = 0.0
    system_success_rate: float = 0.0

    bottleneck_agent: Optional[str] = None
    bottleneck_department: Optional[str] = None

    last_updated: str = field(default_factory=lambda: datetime.utcnow().isoformat())


class PerformanceAnalytics:
    """Analyzes and reports on performance metrics."""

    def __init__(self, data_file: str = "data/performance_metrics.json"):
        self.data_file = Path(data_file)
        self.lock_file = self.data_file.with_suffix(".lock")
        self.agent_metrics: Dict[str, AgentMetrics] = {}
        self.department_metrics: Dict[str, DepartmentMetrics] = {}
        self.system_metrics = SystemMetrics()
        # Guards save() (and record_task()'s read-modify-write into
        # agent_metrics ahead of it) against concurrent department-head
        # threads all calling record_task() for their own just-completed
        # task at once. Same unguarded concurrent-full-file-rewrite
        # corruption proven live in budgets.py's identical save() - see
        # its own lock comment for the repro; this class has the exact
        # same shape (one shared instance, one save() with no
        # synchronization, called straight off TaskExecutor's parallel
        # per-department worker threads).
        self._lock = threading.RLock()
        # This RLock alone does NOT make cross-PROCESS access safe - it only
        # serializes threads sharing this one Python object, the exact gap
        # checkpoints 137/138/139 closed for budgets.py/workflows.py/
        # agent_state.py via fcntl.flock, per README.md's own `serve` row
        # (web_server.py and a separately-invoked main_v2.py CLI command,
        # each its own process, each reading and writing the same
        # data/performance_metrics.json through this module's shared
        # `analytics` singleton). Confirmed live (see
        # tests/test_performance_cross_process_lock.py): two real python3
        # subprocesses, each a fresh PerformanceAnalytics, each calling
        # record_task() 60 times for distinct new agent_ids against one
        # shared data file with no coordination beyond the pre-fix
        # in-process-only RLock, hit the identical torn-file
        # `JSONDecodeError` checkpoints 137/138/139 already proved - and on
        # runs that didn't crash, whichever process's save() landed last
        # silently overwrote the file with only its own 60 agents, dropping
        # the other's 60 outright (71 on disk across three real runs, not
        # the true 120).
        #
        # Fixed the same way as budgets.py/workflows.py (overwrite-on-
        # reload), NOT agent_state.py's merge-only variant: record_task()
        # is the only mutator of agent_metrics anywhere in this codebase
        # (confirmed - get_agent_metrics()/get_department_metrics() have no
        # caller that mutates the object they return), and it always
        # read-modifies-writes fully inside this same _locked() critical
        # section, the same self-contained shape budgets.py's six mutating
        # methods have. There is no AgentState-style external direct
        # mutation on an already-held AgentMetrics reference between a get()
        # and a later save() to protect against here, so reloading an
        # already-known agent's __dict__ from disk on every entry is safe.
        self._cross_process_depth = 0
        self._cross_process_handle = None
        with self._locked():
            pass

    @contextlib.contextmanager
    def _locked(self, reload: bool = True):
        """Acquire both the in-process RLock and a cross-process fcntl lock
        on `self.lock_file`, so no two processes' save() calls can ever
        interleave their writes - every path that can reach save()
        (record_task(), save() itself, the constructor's initial load) goes
        through this.

        `reload`, True by default, also calls self.load() right after
        taking the flock, refreshing self.agent_metrics from disk before the
        caller's body runs. record_task() (the only mutator) needs this: it
        read-modifies-writes real metrics and must start from the latest
        committed figures, not a copy this process has been holding since
        it started. Read-only paths (get_department_metrics,
        get_system_metrics, get_top_performers, get_recommendations,
        generate_report) pass reload=False - they still take the flock (so
        they can never read mid-write from a concurrent save()), but
        deliberately do not discard whatever this process is already
        holding in memory. The resulting limitation is the same one
        budgets.py's _locked() names and accepts: two processes' PURE reads
        can still disagree with each other, only a write is guaranteed to
        see the latest committed state first.

        Reentrant across nested calls within this same process/thread (e.g.
        record_task() calling self.save() while both are `_locked()`):
        `_cross_process_depth` tracks nesting the same way threading.RLock
        already does for `self._lock`, so only the outermost entry actually
        takes the flock (and, if requested, reloads).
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
        """Load metrics from file.

        Refreshes an already-known agent's AgentMetrics *in place* (updates
        its __dict__) rather than replacing the object outright - same
        reasoning as budgets.py's load(): a caller already holding a
        reference from an earlier get_agent_metrics() call must keep seeing
        live data through that same reference, not a snapshot orphaned the
        moment the next _locked() call (its own, or another mutator's)
        reloads. Safe to overwrite here (unlike agent_state.py's
        merge-only load()) because record_task() is this class's only
        mutator and it always runs fully inside the same _locked() critical
        section this reload is part of - there is no external direct
        mutation on an already-held AgentMetrics object to discard.

        department_metrics/system_metrics are NOT reloaded here - neither
        ever was, pre-existing and out of scope for this fix:
        department_metrics is computed fresh on every
        get_department_metrics() call and never actually stored in
        self.department_metrics (always saved as `{}`), and system_metrics
        is likewise recomputed fresh by get_system_metrics() on every call,
        not read back from disk. Documented here rather than fixed
        silently - a real but separate defect from the cross-process race
        this session is closing.
        """
        if self.data_file.exists():
            with open(self.data_file) as f:
                data = json.load(f)

                # Load agent metrics
                for agent_id, agent_data in data.get("agents", {}).items():
                    if agent_id in self.agent_metrics:
                        self.agent_metrics[agent_id].__dict__.update(agent_data)
                    else:
                        self.agent_metrics[agent_id] = AgentMetrics(**agent_data)

    def save(self):
        """Save metrics to file.

        Always called from within a `_locked()` critical section (directly,
        or via record_task() higher up the same call chain) - it does not
        take the cross-process lock itself, only the in-process `self._lock`,
        which is already held reentrantly by whichever `_locked()` caller is
        on the stack.
        """
        with self._lock:
            self.data_file.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "agents": {aid: asdict(m) for aid, m in self.agent_metrics.items()},
                "departments": {did: asdict(m) for did, m in self.department_metrics.items()},
                "system": asdict(self.system_metrics)
            }
            with open(self.data_file, 'w') as f:
                json.dump(data, f, indent=2, default=str)

    def record_task(self, agent_id: str, agent_name: str, department: str,
                   quality: float, duration: float, cost: float, success: bool = True):
        """Record task execution result."""
        with self._locked():
            if agent_id not in self.agent_metrics:
                self.agent_metrics[agent_id] = AgentMetrics(
                    agent_id=agent_id,
                    name=agent_name,
                    department=department
                )

            metrics = self.agent_metrics[agent_id]
            metrics.update(quality, duration, cost, success)
            self.save()

    def get_agent_metrics(self, agent_id: str) -> Optional[AgentMetrics]:
        """Get metrics for specific agent."""
        return self.agent_metrics.get(agent_id)

    def get_department_metrics(self, department: str) -> Optional[DepartmentMetrics]:
        """Get metrics for specific department."""
        with self._locked(reload=False):
            dept_metrics = DepartmentMetrics(department=department)
            dept_metrics.compute_from_agents(self.agent_metrics)
            return dept_metrics if dept_metrics.agent_ids else None

    def get_system_metrics(self) -> SystemMetrics:
        """Compute system-wide metrics.

        The whole body runs under `self._lock`, the same "hold the lock
        across the whole body" shape checkpoint 113 established for save()/
        record_task() - this method (and get_top_performers()/
        get_recommendations()/generate_report()'s own direct iteration
        below) never took it before, despite reading the exact
        `self.agent_metrics` dict record_task() mutates mid-method (it both
        inserts a new key on an agent's first task and appends to that
        agent's `quality_scores` list on every task, all while holding this
        same lock). Confirmed live: looping this method from reader threads
        while record_task() ran concurrently from writer threads crashed
        with "RuntimeError: dictionary changed size during iteration" on
        `list(self.agent_metrics.values())` below (checkpoint 129).
        """
        with self._locked(reload=False):
            if not self.agent_metrics:
                return self.system_metrics

            agents = list(self.agent_metrics.values())

            # No "> 0" filter: `agents` is non-empty (guarded above) and every
            # entry already has at least one completed task, so a real zero
            # average is data, not absence of data - see compute_from_agents()
            # for the crash this used to cause (statistics.mean([]) whenever
            # every agent's average happened to be exactly 0, e.g. all-0-hour
            # tasks) and the silent skew it caused otherwise.
            self.system_metrics.total_tasks = sum(a.tasks_completed for a in agents)
            self.system_metrics.total_cost = sum(a.total_cost for a in agents)
            self.system_metrics.avg_quality = statistics.mean([a.avg_quality for a in agents])
            self.system_metrics.avg_turnaround_time = statistics.mean([a.avg_duration_hours for a in agents])
            self.system_metrics.system_success_rate = statistics.mean([a.success_rate for a in agents])

            # Find bottlenecks
            slowest_agent = max(agents, key=lambda a: a.avg_duration_hours, default=None)
            if slowest_agent:
                self.system_metrics.bottleneck_agent = slowest_agent.agent_id

            # Same "slowest wins" rule one level up. DepartmentMetrics doesn't
            # track turnaround at all (only avg_quality/avg_cost_per_task/
            # success_rate - see compute_from_agents()), so this groups `agents`
            # by department directly rather than going through
            # get_department_metrics(). Declared on SystemMetrics since the
            # field was added but never computed here - always None regardless
            # of real data.
            dept_durations: Dict[str, List[float]] = {}
            for a in agents:
                dept_durations.setdefault(a.department, []).append(a.avg_duration_hours)
            if dept_durations:
                self.system_metrics.bottleneck_department = max(
                    dept_durations, key=lambda dept: statistics.mean(dept_durations[dept])
                )

            return self.system_metrics

    # Maps each supported `metric` to the AgentMetrics attribute it both
    # ranks by and reports. get_top_performers() used to derive this name
    # as f"avg_{metric}" and fall back to 0 via getattr()'s default - which
    # happened to match for "quality" (avg_quality) and was hand-cased for
    # "speed" (avg_duration_hours, not avg_speed), but silently fell
    # through to that 0 default for "cost" and "success": AgentMetrics has
    # no avg_cost or avg_success field, only cost_per_task/success_rate.
    # Confirmed live - three agents at real cost_per_task 10.0/50.0/200.0
    # ranked in the correct order but every reported value was 0 - a
    # fabricated tie that looks like "no cost data", not the fix of a
    # ranking that was already right. Both branches are unexercised by any
    # existing caller (web_server.py and this module's own generate_report()
    # only ever request "quality") or test, which is why this survived.
    _METRIC_ATTR = {
        "quality": "avg_quality",
        "speed": "avg_duration_hours",
        "cost": "cost_per_task",
        "success": "success_rate",
    }

    def get_top_performers(self, metric: str = "quality", limit: int = 5) -> List[Tuple[str, float]]:
        """Get top performing agents by metric. Whole body under `self._lock`
        - same reasoning as get_system_metrics()'s own lock comment; this
        method's `list(self.agent_metrics.values())` crashed the same way
        under concurrent record_task() calls before this fix."""
        with self._locked(reload=False):
            agents = list(self.agent_metrics.values())

            if metric == "quality":
                ranked = sorted(agents, key=lambda a: a.avg_quality, reverse=True)
            elif metric == "speed":
                ranked = sorted(agents, key=lambda a: a.avg_duration_hours)
            elif metric == "cost":
                ranked = sorted(agents, key=lambda a: a.cost_per_task)
            elif metric == "success":
                ranked = sorted(agents, key=lambda a: a.success_rate, reverse=True)
            else:
                return []

            attr = self._METRIC_ATTR[metric]
            return [(a.name, getattr(a, attr)) for a in ranked[:limit]]

    def get_recommendations(self, budgets=None, rollover_forfeiture_threshold: float = 0.5) -> List[Dict[str, str]]:
        """Get AI-powered recommendations for optimization."""
        recommendations = []

        # Rollover forfeitures, checked first and independent of
        # self.agent_metrics below: over_budget_departments() already gives
        # a push-side signal for a department straining against its
        # allocation, but the opposite failure mode - a department that just
        # rolled into a new period having left most of an old one unspent -
        # had none; rollover_history() (checkpoint 78) only let an operator
        # go looking for it. Only the latest rollover per department is
        # considered: an older one either already prompted a reallocation or
        # didn't, and re-flagging it every call would just accumulate noise
        # for a period that's long since closed. Ratioed against
        # spent_in_period + unused_forfeited - the period's own known total -
        # rather than the department's *current* `allocated`, which can have
        # changed (re-`allocate()`d) since the reported period actually ran.
        budgets = budgets or _default_budget_manager
        latest_by_department: Dict[str, Any] = {}
        for rollover in budgets.rollover_history():
            latest_by_department.setdefault(rollover.department, rollover)
        for rollover in latest_by_department.values():
            period_total = rollover.spent_in_period + rollover.unused_forfeited
            if period_total <= 0:
                continue
            forfeited_pct = rollover.unused_forfeited / period_total
            if forfeited_pct >= rollover_forfeiture_threshold:
                recommendations.append({
                    "type": "rollover_underspend",
                    "department": rollover.department,
                    "issue": f"{forfeited_pct:.0%} (${rollover.unused_forfeited:,.2f}) of its "
                             f"{rollover.period} period ending {rollover.rolled_at} went unspent and was forfeited",
                    "action": f"Reconsider {rollover.department}'s next allocation or route more work to it",
                })

        # From here on, every loop reads `self.agent_metrics` (and, through
        # get_quality_trend(), each AgentMetrics' own `quality_scores` list,
        # mutated in place by record_task() under this same lock) - held for
        # the rest of this method, the same "hold the lock across the whole
        # [agent_metrics-touching part of the] body" shape checkpoint 113
        # established and get_system_metrics()/get_top_performers() now also
        # use. Confirmed live before this fix: these loops' repeated
        # `self.agent_metrics.values()` iteration crashed with "RuntimeError:
        # dictionary changed size during iteration" under concurrent
        # record_task() calls (checkpoint 129). The rollover/budgets section
        # above touches no agent_metrics state, so it deliberately stays
        # outside this lock.
        with self._locked(reload=False):
            if not self.agent_metrics:
                return recommendations

            # Check for low performers. The threshold lives in one place so the
            # comparison and the disclosed target can never drift apart again -
            # they used to: this fired at 0.7 but told the reader the target was
            # 95%, a number nothing in this method ever actually checked against
            # (confirmed live: an agent at 80% success - below the claimed 95%
            # target, above the real 0.7 one - got no recommendation at all).
            low_success_rate_threshold = 0.7
            for agent in self.agent_metrics.values():
                if agent.success_rate < low_success_rate_threshold:
                    recommendations.append({
                        "type": "training_needed",
                        "agent": agent.name,
                        "issue": f"Success rate {agent.success_rate:.0%} below target "
                                 f"{low_success_rate_threshold:.0%}",
                        "action": f"Provide training or mentoring for {agent.name}"
                    })

            # Check for declining quality trends. get_quality_trend() has existed
            # on AgentMetrics since this file's early history and is exercised
            # by nothing - not generate_report(), not this method, not any test
            # or web consumer (confirmed: it's the only method in this module
            # with zero callers anywhere in the codebase). It catches something
            # avg_quality structurally cannot: avg_quality is an all-time mean,
            # so an agent who was excellent for 20 tasks and has been sliding
            # for their last 5 still shows a healthy average right up until the
            # decline has already dragged it down - confirmed live with a
            # 10-task series (4.8s dropping to ~3.0s) that averaged 3.88/5.0
            # while get_quality_trend() already read -1.76 "declining". This is
            # the earliest signal available, before success_rate or
            # avg_duration_hours (the two axes already checked here and below)
            # would ever catch the same agent.
            for agent in self.agent_metrics.values():
                trend, direction = agent.get_quality_trend()
                if direction == "declining":
                    recommendations.append({
                        "type": "quality_decline",
                        "agent": agent.name,
                        "issue": f"Quality trending down ({trend:+.1f} over recent tasks, "
                                 f"avg {agent.avg_quality:.1f}/5.0 doesn't show it yet)",
                        "action": f"Review {agent.name}'s recent work for a cause before it shows up in the average"
                    })

            # Check for overworked agents
            for agent in self.agent_metrics.values():
                if agent.avg_duration_hours > 8:
                    recommendations.append({
                        "type": "workload_rebalance",
                        "agent": agent.name,
                        "issue": f"Average task duration {agent.avg_duration_hours:.1f}h exceeds capacity",
                        "action": f"Redistribute work or expand {agent.name}'s capacity"
                    })

            # Check for bottlenecks. No "> 0" filter: self.agent_metrics is
            # non-empty (guarded above) and every entry has at least one
            # completed task, so a real zero average is data, not "no data"
            # (see AgentMetrics.update()/record_task()) - filtering it out
            # both skews this average and can crash statistics.mean() on an
            # empty list if every agent's average happens to be exactly 0.
            system_avg = statistics.mean([a.avg_duration_hours for a in self.agent_metrics.values()])
            for agent in self.agent_metrics.values():
                if agent.avg_duration_hours > system_avg * 1.5:
                    recommendations.append({
                        "type": "skill_gap",
                        "agent": agent.name,
                        "issue": f"Significantly slower than peers ({agent.avg_duration_hours:.1f}h vs {system_avg:.1f}h avg)",
                        "action": f"Assess skill gaps and provide targeted training"
                    })

            return recommendations

    def get_collaboration_summary(self, registry=None) -> List[Dict[str, Any]]:
        """Trust/collaboration history across all agents, ranked by how much
        of it there is - AgentRegistry.collaboration_summary() has recorded
        this since checkpoint 61 but nothing has ever read it back (see that
        method's own docstring). Defaults to the shared global agent_registry,
        same injection shape as get_resource_summary()'s budgets/capacity."""
        registry = registry or _default_agent_registry
        return sorted(
            registry.collaboration_summary(),
            key=lambda rel: rel["collaboration_count"],
            reverse=True
        )

    def get_resource_summary(self, budgets=None, capacity=None) -> Dict[str, Any]:
        """Budget and capacity snapshot to sit alongside quality/cost metrics.

        Defaults to the shared global budget_manager/capacity_manager (same
        singletons task_executor_v2.py and workflows.py draw from); callers
        that want an isolated view (e.g. tests) can inject their own.
        """
        budgets = budgets or _default_budget_manager
        capacity = capacity or _default_capacity_manager
        return {
            "budget": budgets.organization_summary(),
            "expense_breakdown": budgets.expense_breakdown(),
            "over_budget_departments": budgets.over_budget_departments(),
            "capacity_utilization": capacity.organization_utilization(),
            "capacity_recommendations": capacity.recommend_actions(),
        }

    def generate_report(self, budgets=None, capacity=None, registry=None) -> str:
        """Generate text report of all metrics."""
        report = []
        report.append("\n" + "="*60)
        report.append("SYSTEM PERFORMANCE REPORT")
        report.append("="*60)

        # System metrics
        system = self.get_system_metrics()
        report.append(f"\nSystem Overview:")
        report.append(f"  Total Tasks: {system.total_tasks}")
        report.append(f"  Avg Quality: {system.avg_quality:.1f}/5.0")
        report.append(f"  Success Rate: {system.system_success_rate:.0%}")
        report.append(f"  Avg Turnaround: {system.avg_turnaround_time:.1f}h")
        report.append(f"  Total Cost: ${system.total_cost:,.2f}")

        # Bottlenecks: computed by get_system_metrics() above (bottleneck_agent
        # since this field's introduction, bottleneck_department newly for
        # real as of this checkpoint - previously declared on SystemMetrics
        # but never assigned, always None regardless of real data). Guarded
        # on presence the same way Top Performers below is: absence means no
        # agent has completed a task yet, not a genuine "no bottleneck".
        if system.bottleneck_agent:
            agent = self.agent_metrics.get(system.bottleneck_agent)
            agent_label = agent.name if agent else system.bottleneck_agent
            agent_hours = agent.avg_duration_hours if agent else 0.0
            report.append(f"  Bottleneck Agent: {agent_label} ({agent_hours:.1f}h avg)")
        if system.bottleneck_department:
            # Direct `self.agent_metrics` iteration, same as the "Quality By
            # Agent" one below - both held no lock before this fix, despite
            # record_task() mutating this same dict from another thread
            # under self._lock (checkpoint 129).
            with self._locked(reload=False):
                dept_agents = [a for a in self.agent_metrics.values() if a.department == system.bottleneck_department]
            dept_hours = statistics.mean([a.avg_duration_hours for a in dept_agents]) if dept_agents else 0.0
            report.append(f"  Bottleneck Department: {system.bottleneck_department} ({dept_hours:.1f}h avg)")

        # Top performers
        top_quality = self.get_top_performers("quality", 3)
        if top_quality:
            report.append(f"\nTop Performers (Quality):")
            for name, score in top_quality:
                report.append(f"  - {name}: {score:.1f}/5.0")

        # Quality by agent, as bars - the top-3 list above ranks the best,
        # this shows where *everyone* stands relative to the 5.0 ceiling
        # and to each other at a glance, not just as a column of numbers.
        with self._locked(reload=False):
            agents_by_quality = sorted(self.agent_metrics.values(), key=lambda a: a.avg_quality, reverse=True)
        if agents_by_quality:
            report.append(f"\nQuality By Agent:")
            report.append(bar_chart([
                (a.name, a.avg_quality / 5.0, f"{a.avg_quality:.1f}/5.0")
                for a in agents_by_quality
            ]))

        # Recommendations
        recs = self.get_recommendations(budgets=budgets)
        if recs:
            report.append(f"\nRecommendations:")
            for rec in recs:
                # Every recommendation before rollover_underspend was keyed
                # by "agent"; this one is department-scoped like
                # CapacityManager.recommend_actions()'s own entries (which
                # never reach this text report, only the dashboard's merged
                # list) - same `agent or department` fallback
                # static/dashboard.html's loadReport() already uses so one
                # piece of code doesn't have to assume every entry's shape.
                report.append(f"  - {rec.get('agent') or rec.get('department')}: {rec['action']}")

        # Trust & collaboration - only shown once a real delegation has
        # happened (collaboration_summary() returns [] otherwise), so a
        # fresh system's report stays clean the same way the sections below it do.
        collaboration = self.get_collaboration_summary(registry=registry)
        if collaboration:
            report.append(f"\nAgent Trust & Collaboration:")
            report.append(bar_chart([
                (f"{rel['from_agent']} -> {rel['to_agent']}", rel["trust_score"],
                 f"{rel['trust_score']:.2f} trust ({rel['collaboration_count']} collaboration{'s' if rel['collaboration_count'] != 1 else ''})")
                for rel in collaboration
            ]))

        # Resource overview (budget + capacity) - only shown once something's
        # actually been allocated, so a fresh system's report stays clean.
        budgets = budgets or _default_budget_manager
        capacity = capacity or _default_capacity_manager
        resources = self.get_resource_summary(budgets=budgets, capacity=capacity)
        budget_summary = resources["budget"]
        if budget_summary["total_allocated"] > 0:
            report.append(f"\nResource Overview:")
            report.append(f"  Budget Allocated: ${budget_summary['total_allocated']:,.2f}")
            report.append(f"  Budget Spent: ${budget_summary['total_spent']:,.2f}")
            report.append(f"  Budget Reserved: ${budget_summary['total_reserved']:,.2f}")
            report.append(f"  Budget Available: ${budget_summary['total_available']:,.2f}")
            report.append(f"  Capacity Utilization: {resources['capacity_utilization']:.0%}")

            if resources["over_budget_departments"]:
                report.append(f"  [!] Over-Budget Departments: {', '.join(resources['over_budget_departments'])}")

            # Per-department budget utilization, highest (most strained) first -
            # the org-wide totals above can't show a department pinned at 95%
            # hiding behind one that's barely touched its allocation.
            depts_by_util = sorted(budgets.budgets.values(), key=lambda b: b.utilization_pct(), reverse=True)
            if depts_by_util:
                report.append(f"\nBudget Utilization By Department:")
                report.append(bar_chart([
                    (b.department, b.utilization_pct(),
                     f"{b.utilization_pct():.0%} (${b.spent:,.0f}/${b.allocated:,.0f})")
                    for b in depts_by_util
                ]))

            # Per-category spend ("labor", "llm_tokens", "workflow_step") -
            # the department bars above show WHO is spending, this shows
            # WHAT the money went to. expense_breakdown() has read every
            # ExpenseRecord's category since the budget system existed;
            # nothing summed it back up until now (checkpoint 68).
            #
            # A sub-$1 total (a handful of llm_tokens charges, priced at the
            # placeholder $0.00001/token rate) rounds to "$0.00" at 2 decimal
            # places - a real, nonzero spend rendered as if nothing was
            # spent at all. main_v2.py's own per-task token-cost line
            # already uses 5 decimals for exactly this reason; matched here
            # instead of reintroducing the same "convenient fiction" for the
            # org-wide total.
            breakdown = resources["expense_breakdown"]
            if breakdown:
                total_spend = sum(breakdown.values())
                report.append(f"\nSpend By Category:")
                report.append(bar_chart([
                    (category, (amount / total_spend) if total_spend > 0 else 0.0,
                     f"{_format_amount(amount)} ({(amount / total_spend) if total_spend > 0 else 0.0:.0%})")
                    for category, amount in sorted(breakdown.items(), key=lambda kv: kv[1], reverse=True)
                ]))

        # Per-department staffing utilization and hiring/underutilization
        # recommendations - deliberately OUTSIDE the `total_allocated > 0`
        # gate above, not nested inside it as it was before this fix.
        # CapacityManager reads real registered agents and their real
        # current_workload; it has no idea what any department's budget is,
        # so a department can be genuinely, demonstrably over capacity with
        # zero budget allocated anywhere in the org - a fresh system, or one
        # where budgets simply haven't been set up yet.
        #
        # Confirmed live before this fix: one agent registered to
        # "repro_dept" at 4/4 max_concurrent_tasks (100% utilization, real
        # workload) with NO budget ever allocated for any department
        # produced a `capacity.recommend_actions()` entry
        # (`{"type": "hiring_needed", "department": "repro_dept", ...}`) -
        # and `generate_report()` printed neither "Capacity Utilization By
        # Department" nor "Capacity Recommendations" anywhere in the text,
        # silently dropping a real, actionable signal in exactly the
        # "clean run, quietly wrong/incomplete" shape this project's
        # reporting code exists to avoid. The `total_allocated > 0` gate
        # above was added (see this method's own history) to stop a fresh
        # system from showing an all-zero Resource Overview panel - a
        # reason that applies to the dollar figures above, never to
        # capacity, which this fix's two sections read nothing from.
        #
        # This was already a drift from the web dashboard: build_report_payload()
        # (web_server.py) has always put capacity_recommendations at the top
        # level of /api/report, independent of budget.total_allocated, and
        # dashboard.html's loadReport() has always merged it into the
        # Recommendations list unconditionally - so the dashboard already
        # showed this exact signal while the CLI text report silently did
        # not. Moving the gate here does not change the dashboard at all;
        # it brings the CLI in line with what the dashboard already did.
        staffed = sorted(
            (s for s in capacity.organization_report().values() if s.agent_count > 0),
            key=lambda s: s.utilization_pct(), reverse=True
        )
        if staffed:
            report.append(f"\nCapacity Utilization By Department:")
            report.append(bar_chart([
                (s.department, s.utilization_pct(),
                 f"{s.utilization_pct():.0%} ({s.current_workload}/{s.total_capacity} tasks)")
                for s in staffed
            ]))

        if resources["capacity_recommendations"]:
            report.append(f"\nCapacity Recommendations:")
            for rec in resources["capacity_recommendations"]:
                report.append(f"  - {rec['department']}: {rec['action']}")

        report.append("\n" + "="*60 + "\n")
        return "\n".join(report)


# Global analytics instance
analytics = PerformanceAnalytics()
