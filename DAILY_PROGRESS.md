# Daily Progress Report - December 13, 2026

## 🔎 CHECKPOINT 126: `get_department_budget()` STILL FABRICATED CONFIDENCE AFTER A TASK ACTUALLY RAN - CHECKPOINT 125 ONLY DISCLOSED IT ONCE, AT SUBMISSION, NEVER IN THE PERSISTED STATE A LATER TOOL CALL READS

### Housekeeping: local `main` had drifted from `origin/main` again, nothing lost

Session started with local `HEAD` detached one commit ahead of local `main`
(`952819b`, checkpoint 125's own commit) - the same "prior session's work
never fast-forwarded onto `main`" shape checkpoints 119/121 already found
and fixed. Checked before acting: `git merge-base --is-ancestor` confirmed
`952819b` was a clean fast-forward of local `main`, and `git fetch origin`
showed `origin/main` was **already** at `952819b` - unlike checkpoint 119's
case, nothing was actually unpushed; only the local `main` branch pointer
was stale. Fast-forwarded local `main` to match, confirmed `git push`
reported "Everything up-to-date", and ran the full 108-file suite before
starting new work - all green. No data loss, nothing to re-push.

### 🔎 Proven live before touching anything

Checkpoint 125 (`main_v2.submit_task()`) and checkpoints 117-121 (five
earlier read-side call sites) closed this project's fabricated-confidence
disclosure gap everywhere a *filter* could silently match zero real
results. This session found a sixth, structurally different instance: a
*persisted budget record itself*, not a filter, carrying the same
fabricated confidence onward into every later read, with no annotation
surviving past the one print statement checkpoint 125 added.

The chain: `main_v2.submit_task()` accepts an unrecognized `--dept`/API
`department` on purpose (`create_department()` means an unrecognized name
can be legitimate) and now prints a `Note:` line once, at submission.
But `task_executor_v2.DepartmentHeadAgent.__init__()` is what actually
*creates* the department's budget record, via
`budget_manager.ensure_allocated(department,
DepartmentManager.get_monthly_budget(department))` -
`get_monthly_budget()` falls back to a flat $10,000/mo for any name
`DepartmentManager.get_departments()` doesn't recognize. That call had no
way to say so: the `DepartmentBudget` it persists is byte-for-byte
identical in shape to a real department's. Every read after that point -
critically, `tools.py`'s `get_department_budget()`, the one surface an
agent calls *mid-reasoning*, in a different process, long after
submission's one-time print has scrolled off - saw a fully-populated,
confident budget with no way to tell it apart from real configuration.

Confirmed live, direct `ToolRegistry.execute()` call against a
`BudgetManager` already carrying a task-seeded `"mktng_ops"` budget:

```
registry.execute("get_department_budget", {"department": "mktng_ops"})
-> ok=True {"department": "mktng_ops", "allocated": 10000, "spent": 0.0,
            "reserved": 0, "available": 10000.0, "utilization_pct": 0.0}
```

No note at all, even though `"mktng_ops"` is not a real department - and
the existing `allocated is None` check in `get_department_budget()`
can't catch this (a budget object genuinely exists by then), and neither
can the numbers (a real department can legitimately also be allocated
exactly $10,000 - see `tests/test_tools.py`'s own `"qa_tools_eng"`
fixture). Reproduced through the full real CLI pipeline too (`submit
--dept mktng_ops` -> `process` -> a direct tool-registry read against the
resulting `data/budgets.json`, in an isolated temp dir): the submission
prints checkpoint 125's `Note:` line once, and every reading afterward -
the only kind an agent mid-reasoning would ever see - was silent.

### 🔧 Fix

**`budgets.py`**: `DepartmentBudget` gains a new field,
`unrecognized_department: bool = False`, recorded once at creation and
never re-derived later. `allocate()`/`ensure_allocated()` both gain a
matching `unrecognized_department` kwarg (default `False`, so every
existing caller - an explicit admin allocation, a real department's
`config.json`-seeded budget, a test's own synthetic namespace - is
unaffected) that does nothing but get stamped onto the new
`DepartmentBudget`; it never changes what gets allocated or refuses the
call, the same "disclose, don't refuse" shape every prior checkpoint in
this family uses.

**`task_executor_v2.py`** (`DepartmentHeadAgent.__init__`) and
**`workflows.py`** (`get_next_step()`'s approval-gated-step budget seed)
- the two real call sites that create a budget for a department name they
didn't choose - now pass
`unrecognized_department=(department not in
DepartmentManager.get_departments())` at the one moment they already know
the answer, instead of leaving it to be guessed back out of the numbers
later (which, per above, can't be done reliably).

**`tools.py`**'s `get_department_budget()` reads the flag back: when
`budget.unrecognized_department` is `True`, the payload gains the same
style of `"note"` field checkpoint 117's `get_department_capacity()` fix
already added for its own sibling gap, naming that the budget was
auto-created from a flat fallback and pointing at `list_departments`.

Deliberately **not** done: validating `department` against
`DepartmentManager.get_departments()` at *read* time in
`get_department_budget()` (the checkpoint 117-121 shape). That was tried
and rejected - it would flag every test's own synthetic department
namespace (`"qa_tools_eng"` and similar, allocated directly via
`allocate()`) as "unrecognized," which `tests/test_capacity_tool_unknown_
department_note.py`'s existing `test_budget_tool_unaffected_by_this_
change` already pins must never happen. The intrinsic flag, set only by
the two callers that actually fabricate a department on the system's
behalf, is the only signal that distinguishes "nobody real configured
this" from "a test (or a real `create_department()` caller) deliberately
set this up," since the numbers and the name alone cannot.

### Behavior change: yes, named here per CLAUDE.md

`get_department_budget()` now returns an extra `"note"` key for a budget
whose department was unrecognized at creation time - scoped to exactly
the departments checkpoint 125 already flagged as fallback-fabricated at
submission. A real department's budget, and a budget any test allocates
directly via `allocate()`/`ensure_allocated()` without the new kwarg, are
byte-for-byte unaffected. `DepartmentBudget`'s on-disk shape gains one new
field (`unrecognized_department`); existing `data/budgets.json` entries
load with the dataclass default (`False`), so no migration is needed.

### 🧪 Validation

New `tests/test_budget_tool_unrecognized_department_persists.py`, 4
tests: (1) a real `DepartmentHeadAgent` constructed for an unrecognized
department, run end-to-end through the real pipeline, then read back via
a *fresh* `ToolRegistry`/`BudgetManager` pair gets the note; (2) the
identical real-pipeline construction for a real department (`engineering`)
gets no spurious note; (3) a department allocated directly via
`allocate()` - the pattern every isolated test fixture in this suite
uses - still gets no note, pinning the design constraint that ruled out
read-time validation; (4) the flag is set once at creation and a later
`ensure_allocated()` call for the same department (whatever it passes)
cannot retroactively flip it.

Confirmed the test catches the regression: stashed the fix, re-ran - failed
immediately and deterministically (`AttributeError: 'DepartmentBudget'
object has no attribute 'unrecognized_department'`); restored the fix,
re-ran clean. `python3 -m py_compile budgets.py task_executor_v2.py
workflows.py tools.py tests/test_budget_tool_unrecognized_department_
persists.py` - clean. New test file run twice back-to-back - both green
(dollar totals differ only because state accumulates across runs within
the same process, same as every other test in this suite). Full
`tests/test_*.py` suite - **109/109 files, twice back-to-back, zero
failures** - independently re-run and confirmed after the fact, not just
taken on report. Exercised live through the real CLI end-to-end in an
isolated temp dir (`submit --dept mktng_ops` -> `process` -> a direct
tool-registry read against the resulting `data/budgets.json`): the note
appears for `mktng_ops`, stays absent for a never-touched real department
read the same way. Restored `data/agent_states.json`/
`data/performance_metrics.json` and removed every generated
`data/budgets.json`/`data/workflows.json` after every run, per
`CLAUDE.md`.

### 🔬 Research (Slice 6 re-check: security advisories touching `http.server`)

Checkpoint 125's Next Steps named slice 6 as due per the rotation; the
full six-slice date table confirms it (last checked 2026-12-08, oldest of
all six). Searched for anything new since then. **Four CVEs turned up
that this log hasn't seen before** - `CVE-2026-116566`
(`socket.getaddrinfo()` accepting embedded null bytes in host/port,
enabling connection redirection), `CVE-2026-1502` (`http.client` proxy
CONNECT tunnel header CRLF injection), `CVE-2026-103995` (`http.client`
response body/chunk-length parsing mishandling non-hex/negative values),
and `CVE-2026-124249` (`http.cookiejar` deleting another domain's cookies
via a crafted expired `Set-Cookie`). **None apply to this codebase**,
confirmed by grepping the entire non-test tree: `web_server.py` only ever
acts as an HTTP *server* (`http.server`/`socketserver`), never a client,
so `http.client`'s parsing/tunnel CVEs and `http.cookiejar` have no
reachable call site here at all. The only outbound HTTP code
(`llm_provider.py`'s real-provider branches) goes through third-party SDK
packages (`requests`, `anthropic`, `openai`) - confirmed none of the
three are installed in this environment (`ModuleNotFoundError` on all
three) - and even when configured, those SDKs use their own HTTP stacks
(`urllib3`/`httpx`), not this codebase's own code calling
`socket.getaddrinfo()`/`http.client`/`http.cookiejar` directly, which a
full-tree grep confirms doesn't happen anywhere in this project's own
source. **No code or dependency change.** Full detail and sources in
`RESEARCH_LOG.md`'s 2026-12-13 entry.

### 📝 Next Steps

- **Closed this session**: `get_department_budget()`'s fabricated-
  confidence gap for a department whose budget was auto-created by
  `ensure_allocated()`'s flat-default fallback - the sixth instance of the
  checkpoint 117-121/125 disclosure-gap family, and the first one that
  lives in persisted state rather than a read-time filter. `budgets.py`'s
  `DepartmentBudget.unrecognized_department` field is now the mechanism
  any future read site in this family can check, the same way
  `KNOWN_TASK_STATUSES`/`DepartmentManager.get_departments()` already
  serve the filter-shaped instances.
- A background research fork spent real effort this session ruling out
  several near-misses before landing on the one above, for the record
  (not reopened, no code changed for any of them): `CapacityManager.
  snapshot()`/`is_over_capacity()`/`earliest_relief()`'s own lack of
  department validation (already disclosed at its only user-input-
  reachable call site, `tools.py`'s `get_department_capacity()`,
  checkpoint 117 - every other caller iterates
  `DepartmentManager.get_departments()`); `strategy.py`'s greedy donor/
  recipient "dust" (<$0.01) handling in `propose_reallocations()` (the
  remaining/donor decrements are correctly nested inside the `amount >
  0.01` guard - a first read suggested otherwise, re-reading the actual
  indentation ruled it out); `workflows.py`'s `check_complete()` reading
  `all()` as vacuously `True` over an empty `step_status` dict (a real gap
  in the abstract, but no live path registers or instantiates a zero-step
  `WorkflowTemplate` today - every template is one of the fixed hardcoded
  factories `main_v2.py`'s `WORKFLOW_TEMPLATES` dict wires up, all with
  real steps); and `task_executor_v2.py:570`'s dead `quality_score = 0.0`
  initializer (confirmed still unreachable - every real `TaskExecutor`
  construction site always passes a real `LLMProvider()`). Also confirmed
  `DAILY_ROUTINE_PROMPT.md`'s own named backlog (declared
  `expertise_areas` in `config.json`, `delegate_to` as an agent tool, real
  token cost visible to budgets) is **already fully implemented** in
  current code - that file has drifted from what's actually landed and is
  worth a sync pass from its owner per its own instructions, independent
  of any code change.
- Next session's research slice should be slice 1 (model/provider
  landscape, last checked 2026-12-07) per the rotation - re-derive against
  the full six-slice table before relying on this note.
- All standing policy-question items from checkpoints 42-125's Next Steps
  (token-cost rate, placeholder department heads, `must_approve_over_
  100k`, `agent_decisions.py:57`'s task-id-prefix budget-tier hack,
  `customer_satisfaction`, `EventBus.subscribe()` zero subscribers,
  `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/
  `max_retries`, `AgentProfile.capabilities`, `core.py`'s
  `agent_registry`/`skill_registry`, `rollover_forfeiture_threshold`'s
  hardcoded default, the three workflow templates'
  `design_lead`/`ceo`/`tech_lead` `approval_role` identity-scheme fork,
  `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s
  `_task_summary()` list/detail split (intentional, unchanged),
  `rank_candidate()`'s `workload_factor` ranking-quality note, the
  negation-handling residual limits, `strategy.py`'s
  `apply_reallocations()` lock-bypass (still no live concurrent caller),
  checkpoint 109's resurfaced `can_execute()` `skill_level < 4` skill-gap-
  bypass policy question, the `llm_provider.py` mock-provider's never-
  filters-`list_tasks`-by-`status` design question, and whether
  `OrganizationDecisionMaker` should be wired up or retired - unchanged,
  still open. The skill_level gate remains the most actionable owner
  decision pending.

### Files Modified
- `budgets.py` - `DepartmentBudget.unrecognized_department` field;
  `allocate()`/`ensure_allocated()` gain the matching kwarg.
- `task_executor_v2.py` - `DepartmentHeadAgent.__init__()`'s
  `ensure_allocated()` call now passes `unrecognized_department`.
- `workflows.py` - `get_next_step()`'s equivalent `ensure_allocated()`
  call, same change.
- `tools.py` - `get_department_budget()` discloses the flag via a `"note"`
  field.
- `tests/test_budget_tool_unrecognized_department_persists.py` - new, 4
  tests.
- `RESEARCH_LOG.md` - 2026-12-13 slice 6 re-check entry.

---

# Daily Progress Report - December 12, 2026

## 🔎 CHECKPOINT 125: `submit_task()`'S `department` OVERRIDE HAD THE WRITE-SIDE VERSION OF THE FABRICATED-CONFIDENCE BUG CHECKPOINTS 117-121 CLOSED ON THE READ SIDE

### Proven live before touching anything

Checkpoints 117-121 closed this project's "fabricated-confidence"
disclosure gap - a typo'd or hallucinated filter value coming back with
the identical shape as a real value that has nothing to show - across
five *read* call sites: `get_department_capacity()` (tools.py),
`list_tasks()` (agent tool + CLI, both layers), and
`budget_history()`/`budget_expenses()` (CLI + the web API one layer
further out). Looking for the next instance of this family, the one
call site that is not a read at all stood out: `main_v2.submit_task()`'s
`department` parameter, wired to the CLI's `--dept` flag and the web
API's POST `/api/submit` `department` field, goes straight into a new
task record with no validation - unlike the `department=None` default
path, which always routes through `DepartmentManager.route_task()` and
therefore can only ever produce a real department name.

Confirmed live, in an isolated temp directory:

```
submit_task("Fix the thing", department="mktng_ops", estimated_hours=2.0)
-> "✓ Task 0001 submitted to MKTNG_OPS (est. 2.0h)"   (nothing else printed)

DepartmentManager.get_staff_count("mktng_ops")    -> 5       (flat fallback)
DepartmentManager.get_monthly_budget("mktng_ops") -> 10000   (flat fallback)
```

A hallucinated department name is silently accepted and confidently
echoed back in upper case. Worse than the read-side instances of this
bug: once that task is processed, `TaskExecutor`'s
`ensure_allocated(department, get_monthly_budget(department))` commits a
real $10,000/month budget record to `data/budgets.json` for a department
that was never configured - this isn't an ambiguous report, it's
persisted financial/staffing state manufactured from a typo, with
nothing anywhere in the chain saying so.

### 🔧 Fix

**`main_v2.py`**: `submit_task()` now checks `department not in
DepartmentManager.get_departments()` - the same canonical list every
prior fix in this family already uses - whenever a department was
*explicitly* supplied (gated on `if department`, so the `None`
auto-routed path, which cannot produce an unrecognized name, is
untouched). When the name isn't recognized, it prints a
`Note: '<department>' is not a recognized department name - expected
one of ...` line before the submission confirmation, naming that the
fallback budget/staff numbers aren't real configuration. The task is
still accepted, not rejected - `create_department()` exists precisely to
add legitimate new departments, so refusing outright would break that
path - but the fabrication is no longer silent.

Because the web API's `/api/submit` handler calls straight into
`submit_task()` and returns whatever it printed as the `log` field
(`_run_capturing_stdout()`, `web_server.py`), this one call site fixes
both surfaces, the same way `submit_task()` already does for every other
behavior it owns. No changes needed in `web_server.py` itself.

### Behavior change: a new task under an unrecognized department now prints an extra line; nothing about what gets submitted or stored changes

The task record, its fallback budget ($10,000/mo) and staff count (5)
are byte-for-byte what they always were - `departments.py` wasn't
touched. The only change is the `Note:` line (CLI stdout, and therefore
also the web API's `log` field) appearing before the confirmation
whenever `--dept`/`department` names something `get_departments()`
doesn't recognize. A real department - including one just added via
`create_department()`, which writes straight to `config.json` and so is
immediately visible to `get_departments()`'s own fresh read - submits
exactly as before, with no note.

### 🧪 Validated

- `python3 -m py_compile main_v2.py tests/test_submit_unknown_department_note.py`
  - clean.
- New test file (`tests/test_submit_unknown_department_note.py`) run
  twice back-to-back - idempotent, all five cases pass both times: CLI
  `--dept <bad>` gets the note (and is still accepted); CLI
  `--dept <real department>` (all seven) gets no note; CLI with no
  `--dept` at all is unaffected; a direct `submit_task()` call confirms
  the fallback numbers themselves are unchanged; and the web API's
  POST `/api/submit` surfaces the identical note in its `log` field for
  a bad department and none for a real one.
- Full suite: `for f in tests/test_*.py; do python3 "$f"; done` -
  108/108 pass (107 pre-existing + the new file), including
  `tests/test_cli_budget_unknown_department_note.py`/
  `tests/test_web_budget_unknown_department_note.py` (this family's
  prior fixes, unaffected) and `tests/test_web_server.py` (the shared
  `/api/submit` route, still passing).
- Restored `data/agent_states.json`/`data/performance_metrics.json` and
  removed the generated `data/budgets.json`/`data/workflows.json`
  afterward, per CLAUDE.md.

### 🔬 Research (Slice 5 re-check: observability - OTel GenAI semconv stability)

Per checkpoint 124's rotation, slice 5 (last checked 2026-12-06) was
due. Re-checked whether OTel's GenAI semantic conventions have reached
Stable since the 2026-09-11 baseline sweep: **they have not** - still
Development status, no 1.0 tag on the now-separate
`semantic-conventions-genai` repo. **No code or dependency change.**
Full detail and sources in `RESEARCH_LOG.md`'s 2026-12-12 entry.

### 📝 Next Steps

- **Closed this session**: `main_v2.py`'s `submit_task()` now discloses
  when an explicitly-supplied `--dept`/API `department` isn't a real
  department name, mirroring checkpoints 117-121's read-side fix for the
  write path that actually creates persisted budget/staffing state.
- Next session's research slice should be slice 6 per the rotation -
  re-derive which slice that is against the full six-slice table before
  relying on this note; it wasn't re-confirmed this session.
- All standing policy-question items from checkpoints 42-124's Next
  Steps remain open and unchanged by this session: token-cost rate,
  placeholder department heads, `must_approve_over_100k`,
  `agent_decisions.py:57`'s task-id-prefix budget-tier hack,
  `customer_satisfaction`, `EventBus.subscribe()` zero subscribers,
  `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/
  `max_retries`, `AgentProfile.capabilities`, `core.py`'s
  `agent_registry`/`skill_registry`, the weekly-hours accumulator being
  a live projection rather than a calendar-aware one (by design, see
  `active_hours`'s own field comment), `main_v2.run_agent()`'s injection
  point, `rollover_forfeiture_threshold`'s hardcoded default, the three
  workflow templates' `design_lead`/`ceo`/`tech_lead` `approval_role`
  identity-scheme fork, `DecisionResult.decision`'s dead `"reject"`
  branch, `web_server.py`'s `_task_summary()` list/detail split
  (intentional, unchanged), `rank_candidate()`'s `workload_factor`
  ranking-quality note, the negation-handling residual limits,
  `strategy.py`'s `apply_reallocations()` lock-bypass (still no live
  concurrent caller), checkpoint 109's resurfaced `can_execute()`
  `skill_level < 4` skill-gap-bypass policy question, the
  `llm_provider.py` mock-provider's never-filters-`list_tasks`-by-
  `status` design question, and whether `OrganizationDecisionMaker`
  should be wired up or retired - unchanged, still open. The
  skill_level gate remains the most actionable owner decision pending.

### Files Modified
- `main_v2.py` - `submit_task()`'s unrecognized-department disclosure.
- `tests/test_submit_unknown_department_note.py` - new regression test
  (CLI + direct call + web API).
- `RESEARCH_LOG.md` - 2026-12-12 slice 5 re-check entry.

# Daily Progress Report - December 11, 2026

## 🔎 CHECKPOINT 124: `OrganizationDecisionMaker.approve_decision()` HAD THE SAME TRUTHY-ZERO BUG CHECKPOINT 100 ALREADY FIXED IN ITS SIBLING, JUST NEVER CLOSED HERE

### Proven live before touching anything

With the workflow-approval family (122/123) closed and the disclosure-gap
family (117-121) already confirmed closed, looked for a fresh "same bug,
different entry point" instance of this project's other recurring shape -
a real `0.0` treated as "absent" by a bare truthy check - starting from
`DecisionResult.recommended_deadline`, the exact field checkpoint 100
already fixed one consumer of (`budgets.BudgetManager.approve_decision()`).
`agent_decisions.py` has a second, independent consumer of the same field:
`OrganizationDecisionMaker.approve_decision()` (the CEO-level approval
bridge for `DecisionResult`), computing:

```python
estimated_cost = decision.recommended_deadline * 100 if decision.recommended_deadline else 500  # mock cost
```

Checkpoint 100's own fix to the sibling method in `budgets.py` replaced
exactly this shape (`... if x else default`) with an explicit `is not
None` check, for exactly this field, with a comment explaining why - but
that fix was never carried over to this second call site, which `grep`
for `recommended_deadline` confirms has stood unchanged since this class
was first written.

Confirmed live:

```
recommended_deadline = 0.0
budget_available = 10.0
approved = False  (real cost should be $0.00, well under $10 budget)
```

A `DecisionResult` built exactly the way `AgentDecisionEngine.decide()`
builds every real "execute" result - `recommended_deadline` set verbatim
from `context.estimated_hours`, which is legitimately `0.0` for a
trivial task, not a placeholder - requiring approval only because its
`required_approval_level` exceeds the agent's `skill_level` (not because
of size or complexity), was rejected against a $10 budget nowhere near
enough for the fabricated $500 mock cost the falsy check substituted,
but far more than the real $0 the task should have been priced at.

### 🔧 Fix

**`agent_decisions.py`**: `OrganizationDecisionMaker.approve_decision()`
now reads `decision.recommended_deadline is not None` instead of the
bare truthy check, mirroring `budgets.BudgetManager.approve_decision()`'s
own fix (checkpoint 100) byte-for-byte in intent: only a genuinely-absent
estimate (`None` - every `delegate`/`escalate` `DecisionResult` the
engine returns leaves the field at its dataclass default) falls back to
the $500 mock cost; a real `0.0` now prices at the real $0.

### Honest scope note: this class has no production caller today

`grep -rln "OrganizationDecisionMaker"` outside tests turns up only
`agent_decisions.py` itself - `task_executor_v2.py`'s real budget check
goes through `budgets.BudgetManager.approve_decision()`, not this class.
This has been a standing "Next Steps" item since checkpoint 42 (whether
to wire this bridge into the real CEO-escalation path or retire it is a
policy question, left to the owner, unchanged by this session). Fixing
the bug here doesn't change any live behavior today - but the bug was
real, demonstrable, and in the exact signature-bug family this project
tracks; leaving it sitting under a class the backlog keeps flagging as
"maybe wire this up" would just mean rediscovering the same fabricated-
cost mistake whenever that policy question is finally resolved. The new
test (`tests/test_org_decision_zero_hour_approval.py`) exercises the
class directly, the same way `tests/test_agent_decisions.py`'s existing
demo already does, so the bridge is validated on its own terms regardless
of whether anything calls it yet.

### Behavior change: no production path affected, per the scope note above

No ordinary task's behavior changes - the fixed method has zero real
callers today, confirmed by the same grep.

### 🧪 Validated

- `python3 -m py_compile agent_decisions.py tests/test_org_decision_zero_hour_approval.py`
  - clean.
- New test file run twice back-to-back - idempotent, all three cases
  pass both times (0-hour decision clears a $10 budget; a `None`
  estimate still falls back to the $500 mock and is refused at $10/
  approved at $500; a normal 2.0h estimate prices and gates at exactly
  $200 either side of that line).
- Full suite: `for f in tests/test_*.py; do python3 "$f"; done` - 107/107
  pass, including the pre-existing `tests/test_budgets.py`/
  `tests/test_budget_zero_hour_approval.py` (the sibling fix's own tests,
  unaffected) and `tests/test_agent_decisions.py` (this class's existing
  demo, still prints and completes normally).
- Restored `data/agent_states.json`/`data/performance_metrics.json` and
  removed the generated `data/budgets.json`/`data/workflows.json`/
  `data/test_*.json` afterward, per CLAUDE.md.

### 🔬 Research (Slice 3 re-check: agent frameworks — org/budget/capacity modeling)

Per checkpoint 123's rotation (verified against the full six-slice date
table), slice 3 was least-recently-checked (2026-12-05). Re-checked both
of that entry's candidates directly rather than trusting search
summaries: **SynthOrg** is still archived, still BUSL-1.1, still
pre-alpha, still 11 stars - unchanged. **OfficeTown** stays unverified
(`arxiv.org` still unreachable from this session's network). One new
candidate, **OrgForge**, turned up and was ruled out as a different kind
of tool (synthetic corporate-document/dataset generation, not an
org/budget/capacity decision engine). **No code or dependency change.**
Full detail and sources in `RESEARCH_LOG.md`'s 2026-12-11 entry; rotation
pointer now slice 5 (observability, last checked 2026-12-06).

### 📝 Next Steps

- **Closed this session**: `agent_decisions.py`'s
  `OrganizationDecisionMaker.approve_decision()` now treats a real
  `0.0`-hour `recommended_deadline` the same way its sibling in
  `budgets.py` has since checkpoint 100 - priced at the real cost, not
  the $500 mock fallback reserved for a genuinely-absent estimate.
- **Unchanged, still open** (per the scope note above): whether
  `OrganizationDecisionMaker` should be wired into a real CEO-level
  escalation path, or removed as dead code, is a product decision for
  the owner - not resolved by fixing the bug inside it.
- Next session's research slice should be slice 5 (observability, last
  checked 2026-12-06), per the verified rotation above.
- All standing policy-question items from checkpoints 42-123's Next
  Steps (token-cost rate, placeholder department heads,
  `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch,
  `customer_satisfaction`, `EventBus.subscribe()` zero subscribers,
  `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/
  `max_retries`, `AgentProfile.capabilities`, `core.py`'s
  `agent_registry`/`skill_registry`, `departments.py`'s
  `create_department()`/`list_departments()`, the weekly-hours
  accumulator, `main_v2.run_agent()`'s injection point,
  `rollover_forfeiture_threshold`'s hardcoded default, the three
  workflow templates' `design_lead`/`ceo`/`tech_lead` `approval_role`
  identity-scheme fork, `DecisionResult.decision`'s dead `"reject"`
  branch, `web_server.py`'s `_task_summary()` list/detail split
  (intentional, unchanged), `rank_candidate()`'s `workload_factor`
  ranking-quality note, `departments.py`'s `get_staff_count()`/
  `get_staff_range()`/`get_monthly_budget()` hardcoded-fallback-for-
  unknown-department note, the negation-handling residual limits,
  `strategy.py`'s `apply_reallocations()` lock-bypass (still no live
  concurrent caller), checkpoint 109's resurfaced `can_execute()`
  `skill_level < 4` skill-gap-bypass policy question, the `llm_provider.py`
  mock-provider's never-filters-`list_tasks`-by-`status` design question,
  and whether `OrganizationDecisionMaker` (above) should be wired up or
  retired - unchanged, still open. The skill_level gate remains the most
  actionable owner decision pending.

### Files Modified
- `agent_decisions.py` - `OrganizationDecisionMaker.approve_decision()`'s
  truthy-zero fix.
- `tests/test_org_decision_zero_hour_approval.py` - new, 3 tests.
- `RESEARCH_LOG.md` - Slice 3 re-check entry.
- `DAILY_PROGRESS.md` - this entry.

---

## 🔎 CHECKPOINT 123: A REJECTED WORKFLOW STEP COULD BE "APPROVED" A SECOND TIME WITH NO REWORK, AND A LEGITIMATE REDO LEFT THE INSTANCE STUCK "PAUSED" FOREVER

### Housekeeping: checkpoint 122's commit existed on `origin/main` but local `main` hadn't fast-forwarded to it

Session started with local `HEAD` detached at `b428d93` ([CHECKPOINT-122]),
one commit ahead of local `main` (`bee949f`). This is the same drift
shape checkpoint 121's own session opened with (its commit had been
pushed, but local `main` hadn't caught up) - fast-forwarded `main` to
`b428d93` and pushed; `git fetch` confirmed `origin/main` already had
the commit, so nothing was actually at risk of being lost, just locally
mis-pointed. Re-ran checkpoint 122's own test
(`tests/test_web_boolean_field_coercion.py`, twice back-to-back) before
building on top of it - still green.

### 🔎 Proven live before touching anything

With checkpoint 122's boolean-coercion family closed and the disclosure-
gap family (117-121) already confirmed closed, looked for a fresh defect
in the same "fabricated confidence" spirit in `workflows.py`'s
`approve_step()`/`complete_step()` - the two methods that decide whether
a step counts as genuinely done, and the site of this project's own
signature bug pattern more than any other (checkpoints 27/28/34 and
`test_workflow_approval_gate_blocks_completion.py`'s whole existence).

Found two bugs, tightly coupled, in a scenario none of the 20+ existing
workflow tests exercised: **what happens after a step gets rejected.**

**Bug A - a rejected step could be "approved" again with the work never
redone.** `approve_step()` checked the approver's identity and role but
never checked the step's own current status. Confirmed live: reject
`bug_fix`'s `verify` step (`StepStatus.REJECTED`, its $500 reservation
released back to engineering's budget via `cancel_reservation()`), then
call `approve_step(..., approved=True)` a second time with zero rework in
between -

```
reject   -> True, 'Step verify rejected by tech_lead'
re-approve (no redo) -> True, 'Step verify approved by tech_lead'
verify status now: approved
verify result (same as the rejected one, never redone):
    {'status': 'completed', 'summary': 'Verification: Verify fix works', ...}
engineering spent: $0.00  (the $500 was never actually recharged -
    confirm_reservation() on a reference cancel_reservation() had already
    popped is a silent no-op, so the step's real cost evaporated too)
```

A clean "approved by tech_lead" response, for a step whose rejected
output was reused verbatim and whose approval-gated cost was never
actually billed. Same shape as checkpoints 27/28 (steps/budgets recorded
done when nothing was done), via a third entry point: `approve_step()`
itself, rather than `complete_step()`/`execute_step()`.

**Bug B - even a *legitimate* redo-then-reapprove left the instance
stuck reporting "paused" forever.** `approve_step()`'s rejection branch
sets `instance.status = WorkflowStatus.PAUSED`, but nothing ever reset it
back - `complete_step()` already resets `ESCALATED` to `IN_PROGRESS` on
any real step completion (per its own existing comment, closing the
identical gap for that path), but had never been extended to `PAUSED`.
Confirmed live: reject `verify`, redo its work for real
(`execute_step()` - the only recovery path, since `retry_blocked_step()`
only handles a budget-`BLOCKED` step, not a rejected one), re-approve it,
then drive `deploy` to completion too - every single step genuinely
`COMPLETED`/`APPROVED`, and the instance still reported `status: "paused"`
forever, because `get_next_step()` refuses to run for a non-`IN_PROGRESS`
instance (its own first line) and `check_complete()` is gated on
`IN_PROGRESS` too - the exact same "same bug, different entry point"
shape `complete_step()`'s own comment already named for the `ESCALATED`
path, just never closed for this one.

### 🔧 Fix

**`workflows.py`**:
- `approve_step()`: added a guard requiring
  `instance.step_status[step_id] == StepStatus.AWAITING_APPROVAL` before
  recording any decision, returning `(False, reason naming the current
  status)` otherwise. `AWAITING_APPROVAL` is the one state that means
  "real work just finished, a decision is pending" -
  `test_workflow_approval_gate_blocks_completion.py`'s own docstring
  already documents it as the required precondition
  ("Only approve_step() can move an AWAITING_APPROVAL step to APPROVED
  (or REJECTED)"); this just makes the method enforce what was already
  documented. A rejected step must go through `execute_step()` again
  (which is **not** a no-op on `REJECTED` - only
  `COMPLETED`/`APPROVED`/`AWAITING_APPROVAL` short-circuit it) before a
  new decision can be recorded on it. This also blocks re-deciding an
  already-`APPROVED` step for free, the same gap in the opposite
  direction.
- `complete_step()`: extended the existing
  `if instance.status == ESCALATED: instance.status = IN_PROGRESS` reset
  to also cover `PAUSED`, with the reasoning spelled out at the site
  (mirrors the `ESCALATED` fix exactly - any step completing for real,
  on either stuck path, is proof the instance isn't stuck any more).

### Behavior change: yes, named here per CLAUDE.md

Before this fix, `approve_step()` (and so `main_v2.py`'s `workflow
approve` and `/api/workflow/approve`) would record a decision on *any*
step that merely `requires_approval=True`, regardless of whether its work
had ever been done, redone, or already decided - a caller could approve
or reject the same step repeatedly, and an approval after a rejection
reused the stale, rejected result and silently skipped the real budget
charge. After this fix, a decision can only be recorded while the step is
`AWAITING_APPROVAL`; any other call now returns `(False, "... is '<status>',
not awaiting approval ...")` (surfaced as the existing 400 error shape at
both the CLI and `/api/workflow/approve`, which already turns a `False`
result from `main_v2.workflow_approve()` into a printed reason). The only
callers in this repo (`main_v2.py`'s CLI, `static/dashboard.html` via
`web_server.py`) only ever call this once per genuine `AWAITING_APPROVAL`
state and are unaffected. Separately, a workflow that resumes after a
rejection (redo + re-approve) now correctly returns to `IN_PROGRESS` and
can reach `COMPLETED` - previously it could not, regardless of this
other fix.

### 🧪 Validation

New `tests/test_workflow_rejected_step_requires_redo.py`, 5 tests, run
twice back-to-back: (1) the headline case - re-approving a rejected step
without redo is refused, status/result/budget all unchanged; (2) the same
guard blocks a second *rejection* on an already-rejected step; (3) an
already-`APPROVED` step can't be re-decided either without new work; (4)
reject -> redo -> re-approve reaches `COMPLETED` through the **normal**
`get_next_step()` path (not a direct-call bypass), proving `PAUSED` no
longer sticks; (5) sanity - the ordinary first-time approval flow is
unaffected. Confirmed the headline test catches the regression: `git
stash`'d `workflows.py` and re-ran - failed immediately
(`re-approve without redo -> ok=True`, the live repro above), `git stash
pop` restored the fix.

Five pre-existing test files called `approve_step()` directly on a step
that was only `IN_PROGRESS` (synthetic test templates that never called
`complete_step()`/`execute_step()` before approving) -
`test_workflow_approval_role.py`, `test_workflow_budget.py`,
`test_workflow_idempotent_advance.py`, `test_workflow_persistence.py`,
`test_workflow_retry.py`. Each now calls `complete_step()` (or, for the
helper in `test_workflow_approval_role.py`, gets it folded into the
shared fixture) before approving, matching the precondition the real
CLI/dashboard flow has always satisfied via `execute_step()` - the
assertions these tests actually exist to pin (approver identity/role
enforcement, budget reserve/commit/release, idempotent `get_next_step()`,
cross-process persistence, blocked-step retry) are unchanged.

`python3 -m py_compile` clean on `workflows.py` and every touched/new
test file. `import main_v2, agent_decisions, agent_state,
task_executor_v2, workflows, web_server, budgets, departments,
performance, core, strategy, tools, llm_provider, visualization` clean.
Full `tests/test_*.py` suite (106 files including the new one) run twice
back-to-back from a clean `data/` state - all green both times. Restored
`data/agent_states.json`/`data/performance_metrics.json` and removed the
generated `data/budgets.json`/`data/workflows.json`/`data/test_*.json`
afterward, per CLAUDE.md.

### 🔬 Research (Slice 2: MCP spec changes)

Per checkpoint 122's rotation (verified against the full six-slice date
table, not just the forward pointer), slice 2 was least-recently-checked
(2026-12-04). Re-checked: still nothing newer than the 2026-07-28
specification revision; next two targeted for 2027-03-30/09-28. One
narrow new item (a 2026-11-09 draft-only CIMD reference bump, -00 to -03)
doesn't change anything released. **No code or dependency change.**
Standing answer unchanged: an MCP server front-end for this system
remains cheap, high-value, not-yet-built, and still nobody's asked for
it. Full detail and sources in `RESEARCH_LOG.md`'s 2026-12-10 entry;
rotation pointer now slice 3.

### 📝 Next Steps

- **Closed this session**: `workflows.py`'s `approve_step()` now refuses
  to record a decision on any step that isn't genuinely
  `AWAITING_APPROVAL` (closing the free-re-approval-after-rejection gap),
  and `complete_step()` now resets a `PAUSED` instance back to
  `IN_PROGRESS` on real progress, the same way it already did for
  `ESCALATED` - a rejected step's redo-then-reapprove cycle now reaches
  `COMPLETED` through the normal path instead of sticking forever.
- A related question this session did **not** chase, left for the owner
  per CLAUDE.md's "leave policy questions to the owner": there is still
  no CLI/dashboard affordance that specifically labels a step "rejected -
  redo its work to resubmit" versus just letting a human re-run `workflow
  complete <id> <step>` and notice `AWAITING_APPROVAL` reappear. The
  mechanism is now correct end-to-end; whether it deserves its own UX
  (a `workflow redo` verb, say) is a product decision, not a bug.
- Next session's research slice should be slice 3 (agent frameworks -
  org/budget/capacity modeling, last checked 2026-12-05), per the
  verified rotation above.
- All standing policy-question items from checkpoints 42-122's Next
  Steps (token-cost rate, placeholder department heads,
  `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch,
  `customer_satisfaction`, `EventBus.subscribe()` zero subscribers,
  `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/
  `max_retries`, `AgentProfile.capabilities`, `core.py`'s
  `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`,
  `departments.py`'s `create_department()`/`list_departments()`, the
  weekly-hours accumulator, `main_v2.run_agent()`'s injection point,
  `rollover_forfeiture_threshold`'s hardcoded default, the three
  workflow templates' `design_lead`/`ceo`/`tech_lead` `approval_role`
  identity-scheme fork, `DecisionResult.decision`'s dead `"reject"`
  branch, `web_server.py`'s `_task_summary()` list/detail split
  (intentional, unchanged), `rank_candidate()`'s `workload_factor`
  ranking-quality note, `departments.py`'s `get_staff_count()`/
  `get_staff_range()`/`get_monthly_budget()` hardcoded-fallback-for-
  unknown-department note, the negation-handling residual limits,
  `strategy.py`'s `apply_reallocations()` lock-bypass (still no live
  concurrent caller), checkpoint 109's resurfaced `can_execute()`
  `skill_level < 4` skill-gap-bypass policy question, and the
  `llm_provider.py` mock-provider's never-filters-`list_tasks`-by-
  `status` design question - unchanged, still open. The skill_level gate
  remains the most actionable owner decision pending.

### Files Modified
- `workflows.py` - `approve_step()`'s new `AWAITING_APPROVAL` guard;
  `complete_step()`'s `PAUSED`-reset extension.
- `tests/test_workflow_rejected_step_requires_redo.py` - new, 5 tests.
- `tests/test_workflow_approval_role.py`,
  `tests/test_workflow_budget.py`,
  `tests/test_workflow_idempotent_advance.py`,
  `tests/test_workflow_persistence.py`,
  `tests/test_workflow_retry.py` - updated to call `complete_step()`
  before `approve_step()`, matching the now-enforced precondition.
- `RESEARCH_LOG.md` - Slice 2 re-check entry.
- `DAILY_PROGRESS.md` - this entry.

---

# Daily Progress Report - December 9, 2026

## 🔎 CHECKPOINT 122: `/api/workflow/approve`'S `approved` FIELD TURNED A REJECTION SENT AS THE STRING `"false"` INTO A SILENT APPROVAL

### Audit first: checked whether checkpoint 121's disclosure-gap family had a sixth site, per its own Next Steps

Checkpoint 121 left one explicit thing to check before assuming the
"hallucinated/typo'd categorical filter returns the same silent empty
result as a real, genuinely-empty value" bug family (checkpoints
117-121) was fully closed: a grep pass for `== department`, `==
status`, `.get(status)` and similar plain-equality categorical filters
across every non-test `.py` file. Ran that pass (also widened to
`== role`, `== skill`, `== agent_id`, `== category`). Every hit traced
back to one of: already fixed (`main_v2.py:187`'s `list --status`,
checkpoint 119; `tools.py:324`'s `list_tasks`, checkpoint 118), safe
because the input is always a real department pulled from
`DepartmentManager.get_departments()`'s own canonical loop rather than
free-form caller input (`main_v2.show_status()`,
`web_server.build_status_payload()`, `budgets.py`'s
`CapacityManager.snapshot()`/`recommend_actions()` call sites), or a
documented mechanism that requires a real registered agent either way
(`workflows.py`'s `_approver_qualifies()`). `tools.py`'s `delegate_to`
tool already validates `department not in valid_departments` and
raises before ever reaching the delegation dispatcher, so a
model-hallucinated department there gets an immediately correctable
error, not a silent no-op. **The family is confirmed closed** - no
sixth site exists today. Spent further effort checking that the
several "standing policy question" items parked in old Next Steps
lists (`departments.py`'s `get_staff_count()`/`get_staff_range()`/
`get_monthly_budget()` hardcoded fallbacks, `strategy.py`'s
`apply_reallocations()` lock-bypass, `core.py`'s dead
`agent_registry`/`skill_registry`) were each still exactly what they
were last recorded as - true in each case, so none of them were today's
finding either.

### 🔎 Proven live before touching anything

With the known bug family closed, searched for a fresh defect in the
same "fabricated confidence" spirit this project's past checkpoints
have found (27/28/34 et al.) in code not yet named by any existing
checkpoint or Next Steps item. Found it in `web_server.py`: three
handlers read a yes/no JSON request field with
`bool(body.get(key, default))` -
`_handle_workflow_approve`'s `approved` (default `True`),
`_handle_process`'s `sequential` (default `False`), and
`_handle_agent_run`'s `full_output` (default `False`). Python's
`bool()` on any non-empty **string** - including the string `"false"`
- is `True`. A caller that sends the JSON string `"false"` instead of
the JSON boolean `false` (plausible from a hand-built payload,
stringified HTML form data, or a script/agent constructing JSON from
text rather than a native JSON encoder) gets silently treated as
`"true"`.

For `approved` this lands squarely on the project's signature bug
pattern, just via a type-trust gap instead of a status-field gap: a
**rejection** sent as `"false"` **actually approves** the step, and the
response reports a clean success. Confirmed live via the real
`DashboardRequestHandler` running on an ephemeral port inside an
isolated temp directory, with a real `tech_lead` agent registered (the
`bug_fix` template's `verify` step names its `approval_role` by exact
agent_id, the same identity scheme `test_web_server.py`'s own approval
test already uses) and a real workflow instance driven to a step
genuinely `awaiting_approval`:

```
POST /api/workflow/approve  body: {..., "approved": "false"}
-> HTTP 200
-> step_statuses["verify"] == "approved"
-> log: "✓ Step verify approved by tech_lead"
```

Sending a rejection approved the step and said so with a checkmark.
`sequential`/`full_output` carry the identical defect, lower stakes
(they only pick parallel-vs-serial task processing and
summary-vs-full-trace agent-run output, neither gates anything
authorization-shaped) - fixed together with one shared helper rather
than three separate patches, since it's the same root cause everywhere
it appears. No existing `_parse_bool`/`strtobool`-style helper existed
anywhere in the repo (`web_server.py`, `main_v2.py`, `tools.py`) to
have simply failed to be called - this was a genuine gap, not a missed
call to something already fixed.

### 🔧 Fix

**`web_server.py`**: added `_parse_bool(value, field_name)`, which
requires `value` already be a real Python `bool` (what a genuine JSON
`true`/`false` decodes to) and raises `ValueError` naming the bad value
for anything else - including the strings `"false"`/`"true"`, the
integers `0`/`1`, or an explicit `null`. A **missing** key is
unaffected: each handler still passes its own `True`/`False` default
into the same function, and a real Python bool passed straight through
satisfies the check trivially, so a caller that omits the field keeps
exactly the behavior it had before. All three call sites now call
`_parse_bool()` and turn a `ValueError` into the same
`{"error": ...}`/400 response shape every other input-validation
failure in this file already uses (see `estimated_hours`,
`max_iterations`) - no new response shape, no new error-handling
convention.

### Behavior change: yes, named here per CLAUDE.md

Before this fix, `POST /api/workflow/approve`, `/api/process`, and
`/api/agent-run` accepted **any** JSON value for `approved`/
`sequential`/`full_output` and silently coerced it with Python's
`bool()` - a non-boolean value other than an empty string, `0`, `0.0`,
`[]`, `{}`, or `null` was treated as `true` regardless of its actual
content. After this fix, those three fields accept **only** a real
JSON boolean (`true`/`false`) or omission; any other value (a string,
a number, an object, an array, explicit `null`) now gets a 400 with a
message naming the field and the bad value, instead of being silently
coerced. The only caller in this repo, `static/dashboard.html`, has
always sent real JS booleans (serialized to real JSON booleans) for
all three fields and is unaffected. A caller that was relying on
sending a non-boolean value and getting it coerced one particular way
needs updating to send a real boolean - that is exactly the
previously-silent miscoercion this fix closes, so there is no
backward-compatible way to keep both behaviors.

### 🧪 Validation

New `tests/test_web_boolean_field_coercion.py`, 4 tests, run twice
back-to-back (no hidden cross-run state): (1) the headline case -
`{"approved": "false"}` on a step genuinely awaiting approval now
returns 400 naming `approved`, and the step is still
`awaiting_approval` afterward (confirmed via `GET /api/workflows`,
not just the absence of an error) rather than silently flipped; (2) a
real Python/JSON `False` still rejects, a real `True` still approves,
and an **omitted** `approved` key still falls back to the documented
default (`True`) - proving the stricter check doesn't break any
legitimate caller; (3) `/api/process`'s `sequential` rejects the
string `"false"` the same way, while a real bool or an omitted key
both still return 200; (4) `/api/agent-run`'s `full_output` rejects
the string `"false"` the same way. Confirmed the test catches the
regression: `git stash`'d the `web_server.py` change and re-ran the
test file directly - failed immediately and deterministically
(`approved="false"` returned HTTP 200 with
`step_statuses["verify"] == "approved"` and
`"✓ Step verify approved by tech_lead"` in the log, exactly the live
repro above); `git stash pop` restored the fix.

`python3 -m py_compile` clean on `web_server.py` and the new test file.
`import main_v2, agent_decisions, agent_state, task_executor_v2,
workflows, web_server, budgets, departments, performance, core,
strategy, tools, llm_provider, visualization` clean. Full
`tests/test_*.py` suite (105 files including the new one) run twice
back-to-back from a clean `data/` state - all green both times.
Restored `data/agent_states.json`/`data/performance_metrics.json` and
removed the generated `data/budgets.json`/`data/workflows.json`
afterward, per CLAUDE.md.

### 🔬 Research (Slice 4: Temporal / durable execution)

Per checkpoint 121's corrected rotation, slice 4 was the
least-recently-checked slice (last full check 2026-11-30). Re-checked
it: found two real Temporal items the 2026-11-30 entry's sources
missed (Temporal named to the inaugural 2026 AI 100 list, 2026-11-12;
Temporal Cloud reaching Public Preview on Azure, 2026-11-17/18) -
neither changes this project's answer, since the slice's own trigger
condition ("relevant only if Postgres is ever on the table," per
`DAILY_ROUTINE_PROMPT.md`) still doesn't hold and CLAUDE.md's
zero-dependency constraint is unaffected regardless of what a durable-
execution vendor ships. **No code or dependency change.** Full detail,
sources, and the corrected rotation pointer (now slice 2) in
`RESEARCH_LOG.md`'s 2026-12-09 entry.

### 📝 Next Steps

- **Closed this session**: `web_server.py`'s `/api/workflow/approve`
  (`approved`), `/api/process` (`sequential`), and `/api/agent-run`
  (`full_output`) no longer coerce an arbitrary JSON value with Python's
  `bool()` - each now requires a real boolean or omission, via a new
  shared `_parse_bool()` helper, and rejects anything else with a 400
  naming the bad value.
- **Confirmed closed this session**: the checkpoint 117-121 disclosure-
  gap bug family (hallucinated/typo'd categorical filter returning the
  same silent empty result as a real-but-empty value) has no sixth
  call site anywhere in the non-test codebase - checked via a grep
  pass across every plausible categorical-equality shape
  (`department`/`status`/`role`/`skill`/`agent_id`/`category`), not
  just the shape checkpoints 117-121 happened to hit. A future session
  should not re-open this search without a new, specific lead.
- Next session's research slice should be slice 2 (MCP spec changes),
  per the corrected rotation above - not slice 5, which would be the
  oldest only if slice 4's 2026-11-30 check and slice 6's 2026-12-08
  check are ignored.
- All standing policy-question items from checkpoints 42-121's Next
  Steps (token-cost rate, placeholder department heads,
  `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch,
  `customer_satisfaction`, `EventBus.subscribe()` zero subscribers,
  `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/
  `max_retries`, `AgentProfile.capabilities`, `core.py`'s
  `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`,
  `departments.py`'s `create_department()`/`list_departments()`, the
  weekly-hours accumulator, `main_v2.run_agent()`'s injection point,
  `rollover_forfeiture_threshold`'s hardcoded default, the three
  workflow templates' `design_lead`/`ceo`/`tech_lead` `approval_role`
  identity-scheme fork, `DecisionResult.decision`'s dead `"reject"`
  branch, `web_server.py`'s `_task_summary()` list/detail split
  (intentional, unchanged), `rank_candidate()`'s `workload_factor`
  ranking-quality note, `departments.py`'s `get_staff_count()`/
  `get_staff_range()`/`get_monthly_budget()` hardcoded-fallback-for-
  unknown-department note, the negation-handling residual limits,
  `strategy.py`'s `apply_reallocations()` lock-bypass (still no live
  concurrent caller), checkpoint 109's resurfaced `can_execute()`
  `skill_level < 4` skill-gap-bypass policy question, and the
  `llm_provider.py` mock-provider's never-filters-`list_tasks`-by-
  `status` design question raised by checkpoint 118) - unchanged,
  still open. The skill_level gate remains the most actionable owner
  decision pending.

### Files Modified
- `web_server.py` - added `_parse_bool()`; `_handle_workflow_approve`/
  `_handle_process`/`_handle_agent_run` now use it instead of
  `bool(body.get(...))` and return 400 on a non-boolean value.
- `tests/test_web_boolean_field_coercion.py` - new, 4 tests.
- `RESEARCH_LOG.md` - Slice 4 re-check entry, with the corrected
  rotation pointer.
- `DAILY_PROGRESS.md` - this entry.

---

# Daily Progress Report - December 8, 2026

## 🔎 CHECKPOINT 121: `/api/budget-rollovers`/`/api/budget-expenses` HAD THE SAME DISCLOSURE GAP AS THE CLI, ONE LAYER FURTHER OUT

### Housekeeping: checkpoint 120's commit existed but `main` and `origin/main` had drifted apart locally

Session started with local `HEAD` detached at `c31a787` ([CHECKPOINT-120]),
fully validated per its own commit message, while local `main` was still
at `5874a94` (checkpoint 119) - the same "prior session's work never
fast-forwarded onto `main`" shape checkpoint 119's own session found and
fixed for checkpoint 118. Confirmed `c31a787` was a clean fast-forward of
local `main` (`git log HEAD..main` empty, `git log main..HEAD` showed only
`c31a787`) before acting: re-ran its test
(`tests/test_cli_budget_unknown_department_note.py`) and `py_compile`,
both clean, then ran the full 103-file suite twice back-to-back (clean
both times) before touching `main` at all. `git checkout main && git
merge --ff-only c31a787` found `origin/main` **already** at `c31a787` -
unlike checkpoint 119's case, nothing was actually unpushed this time;
only the local `main` branch pointer (and the repo's seed-file diffs from
whatever ran last) were stale. No data loss, nothing to re-push. Restored
`data/agent_states.json`/`data/performance_metrics.json` to match (they
were already clean) per CLAUDE.md before starting new work.

### 🔎 Proven live before touching anything

Checkpoint 120's own Next Steps named this exact spot as a deliberate,
not-yet-fixed gap: `web_server.py`'s `build_budget_rollovers_payload()`/
`build_budget_expenses_payload()` call straight into the same
`BudgetManager.rollover_history()`/`recent_expenses()` methods the CLI
fix wraps, filtering `department` by the identical plain string equality
with no validation - but surfaced over `/api/budget-rollovers`/
`/api/budget-expenses` as a bare JSON array, one layer further from the
CLI than checkpoints 117-120's chain had reached yet.

Confirmed live via the real `DashboardRequestHandler` running on an
ephemeral port inside an isolated temp directory, with nothing recorded
for any department:

```
GET /api/budget-rollovers?department=engineering    -> {"rollovers": []}  # real, genuinely empty
GET /api/budget-rollovers?department=Engineering     -> {"rollovers": []}  # typo (capital E)
GET /api/budget-rollovers?department=marketing_ops   -> {"rollovers": []}  # hallucinated department
```

All three came back byte-for-byte the same shape - identical for
`/api/budget-expenses` with the same three inputs. Unlike every call
site checkpoints 117-120 closed, the response was a bare array with
*nowhere* to put a disclosure: changing that is the reason this was left
for "a session of its own" rather than folded into checkpoint 120's
one-line CLI addition.

### 🔧 Fix

**`web_server.py`**: both `build_budget_rollovers_payload()` and
`build_budget_expenses_payload()` now return a dict
(`{"rollovers": [...]}` / `{"expenses": [...]}`) instead of a bare list,
adding a `"note"` key - same message text and condition
(`department not in DepartmentManager.get_departments()`) as checkpoint
120's CLI fix, minus the leading "Note: " formatting that only made
sense for a terminal - whenever a department was supplied and isn't
real. The list itself, and its ordering, are unchanged either way; an
unrecognized department still filters to zero matches, never falls back
to showing everything.

**`static/dashboard.html`**: `loadBudgetRollovers()`/`loadBudgetExpenses()`
updated to read `data.rollovers`/`data.expenses` from the new object
shape instead of treating the response itself as the array, and to
render `data.note` (in the same muted style every other secondary line
on the page uses) when present. The dashboard never passes
`?department=` itself today, so `note` is never populated through the
UI as it stands - this only matters to a direct API caller - but the
panel-visibility and rendering logic now handles it correctly end to
end rather than silently dropping it if a department filter is ever
wired up here later.

### Behavior change: yes, named here per CLAUDE.md

`GET /api/budget-rollovers` and `GET /api/budget-expenses` now return
an object instead of a bare array - any external caller treating the
response as a plain list (e.g. calling `.length` or iterating it
directly) needs updating to read `.rollovers`/`.expenses`. The only
in-repo caller, `static/dashboard.html`, was updated in the same
commit. The actual rollover/expense data inside is byte-for-byte
unchanged; this is a response-shape change plus an additive `note`
field, not a data change.

### 🧪 Validation

New `tests/test_web_budget_unknown_department_note.py`, 4 tests (mirrors
`test_cli_budget_unknown_department_note.py`'s structure, against the
real HTTP server instead of the CLI): (1) four typo'd/hallucinated
departments each get the note on both routes, naming the bad value and
every real department, with the list itself still `[]`; (2) a real,
genuinely-empty department (`"design"`) gets no note on either route;
(3) a real department (`"engineering"`) with a real recorded expense
*and* a real forced rollover (same backdating technique
`test_budgets.py`/checkpoint 120's test use) still reads cleanly with no
note; (4) no `?department=` query param at all is unaffected. Confirmed
the test catches the regression: `git stash`'d the `web_server.py`
change and re-ran the file directly - failed immediately and
deterministically (`AssertionError: no disclosure for unrecognized
department 'Engineering'`); `git stash pop` restored the fix.

Also updated the two existing `test_web_server.py` tests this response-
shape change would otherwise have broken (tests 19/20 for rollovers,
35/36 for expenses): both used department names (`"legal"`,
`"legal_ledger"`) chosen only to isolate their own fixtures from the
rest of the shared `budget_manager` singleton, so - being unrecognized
by `DepartmentManager` - they now correctly get the same disclosure
note too; asserted that explicitly rather than treating it as
incidental. The org-wide (`?department=` absent) calls in both tests
assert `"note" not in body`, pinning that the fix is additive-only.
Tests 20/36 (frontend wiring) gained assertions that the JS unwraps
`data.rollovers`/`data.expenses`/`data.note` from the new shape.

`python3 -m py_compile` clean on `web_server.py` and both test files.
`import main_v2, agent_decisions, agent_state, task_executor_v2,
workflows, web_server, budgets, departments, performance, core,
strategy, tools, llm_provider, visualization` clean. Full
`tests/test_*.py` suite (104 files including the new one) run twice
back-to-back from a clean `data/` state - all green both times.
Restored `data/agent_states.json`/`data/performance_metrics.json` and
removed every generated `data/budgets.json`/`data/workflows.json` after
every run, per CLAUDE.md.

### 🔬 Research (Slice 6: security advisories touching `http.server`)

Checkpoint 120's entry claimed slice 2 was next in rotation; checked
that against the full six-slice date table in `RESEARCH_LOG.md` rather
than trusting it, and it was wrong - slice 6 (last full check
2026-11-29) is a day older than slice 4 (2026-11-30) and five days
older than slice 2 (2026-12-04). The rotation's forward-looking pointer
silently dropped slice 6 starting with the 2026-11-30 entry, which
updated it by comparing only the slices it happened to name. Picked the
genuinely oldest slice instead. **Found one new CVE since 2026-11-29**
(CVE-2026-15806, `urllib.request.HTTPPasswordMgr` leaking credentials
across URL schemes) - confirmed not applicable: grepped the whole
non-test codebase for `import urllib`, `HTTPPasswordMgr`,
`import webbrowser`, and every decompression module; zero matches -
`web_server.py` only ever acts as an HTTP *server*, nothing here makes
an outbound request at all. 2026-11-29's original findings
(`http.client`/`http.cookies`/`wsgiref` CVEs) re-confirmed still
inapplicable for the same reason as before. **No code or dependency
change.** Full detail, sources, and the corrected rotation pointer (now
slice 4) in `RESEARCH_LOG.md`'s 2026-12-08 entry.

### 📝 Next Steps

- **Closed this session**: `web_server.py`'s `/api/budget-rollovers` and
  `/api/budget-expenses` routes gave a typo'd or hallucinated
  `?department=` the same unlabeled empty array as a real, genuinely-
  empty department - the fifth call site of the checkpoint 117-120 bug
  family, and the last one named in any open Next Steps list. Closed by
  changing the response shape to an object carrying the same disclosure
  note, with the dashboard JS updated to match.
- No new deliberately-skipped spot was found this session for this bug
  family. A future session auditing a module not yet covered by
  checkpoints 117-121 (the pattern: a categorical filter checked by
  plain string/dict-key equality with no validation against the real
  known values) may still turn up a sixth site - worth a quick grep
  pass (`== department`, `== status`, `.get(status)` etc.) before
  assuming the family is fully closed.
- Next session's research slice should be slice 4 (durable execution),
  per the corrected rotation above - not slice 2, which checkpoint 120
  had wrongly named.
- All standing policy-question items from checkpoints 42-120's Next
  Steps (token-cost rate, placeholder department heads,
  `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch,
  `customer_satisfaction`, `EventBus.subscribe()` zero subscribers,
  `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/
  `max_retries`, `AgentProfile.capabilities`, `core.py`'s
  `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`,
  `departments.py`'s `create_department()`/`list_departments()`, the
  weekly-hours accumulator, `main_v2.run_agent()`'s injection point,
  `rollover_forfeiture_threshold`'s hardcoded default, the three
  workflow templates' `design_lead`/`ceo`/`tech_lead` `approval_role`
  identity-scheme fork, `DecisionResult.decision`'s dead `"reject"`
  branch, `web_server.py`'s `_task_summary()` list/detail split
  (intentional, unchanged), `rank_candidate()`'s `workload_factor`
  ranking-quality note, `departments.py`'s `get_staff_count()`/
  `get_staff_range()` band-mismatch note, the negation-handling residual
  limits, `strategy.py`'s `apply_reallocations()` lock-bypass (still no
  live concurrent caller), checkpoint 109's resurfaced `can_execute()`
  `skill_level < 4` skill-gap-bypass policy question, and the
  `llm_provider.py` mock-provider `_mock_pick_status()` question raised
  by checkpoint 118) - unchanged, still open. The skill_level gate
  remains the most actionable owner decision pending.

### Files Modified
- `web_server.py` - `build_budget_rollovers_payload()`/
  `build_budget_expenses_payload()` return `{"rollovers"/"expenses": [...],
  "note"?: ...}` instead of a bare list.
- `static/dashboard.html` - `loadBudgetRollovers()`/`loadBudgetExpenses()`
  updated to unwrap the new response shape and render the note.
- `tests/test_web_budget_unknown_department_note.py` - new, 4 tests.
- `tests/test_web_server.py` - tests 19/20/35/36 updated for the new
  response shape and disclosure note.
- `RESEARCH_LOG.md` - Slice 6 re-check entry, with the corrected
  rotation pointer.
- `DAILY_PROGRESS.md` - this entry.

---

# Daily Progress Report - December 7, 2026

## 🔎 CHECKPOINT 120: `budget history`/`budget expenses` HAD THE SAME DISCLOSURE GAP AS `list --status`, ONE MORE CLI SURFACE OVER

Session opened on `main` in sync with `origin/main` at `5874a94`
(checkpoint 119). Ran the full suite before starting new work - all 103
files green. Restored `data/agent_states.json`/`data/performance_metrics.json`
and removed the generated `data/budgets.json`/`data/workflows.json`
afterward, per CLAUDE.md.

### 🔎 Proven live before touching anything

Checkpoints 117-119 closed this exact disclosure gap three times now -
`get_department_capacity()` (tools.py, checkpoint 117),
`list_tasks()`'s agent-facing tool (tools.py, checkpoint 118), and its
CLI counterpart, `list --status` (main_v2.py, checkpoint 119). None of
their Next Steps named a fourth spot, so this session searched for the
same bug shape elsewhere: a filter on a categorical field (department,
status, ...) using plain string equality with no validation against the
real known values.

Found it in two more CLI functions `main_v2.py` has had since checkpoints
77/83: `budget_history(department)` and `budget_expenses(department)`,
both calling straight into `BudgetManager.rollover_history()`/
`recent_expenses()` (`budgets.py`), which filter with
`r.department == department` / `e.department == department` - no
validation against `DepartmentManager.get_departments()` (the same
canonical list `list_departments` already exposes) anywhere in the path.

Confirmed live, `main_v2.main()` run against a crafted `sys.argv` inside
an isolated temp directory with nothing recorded for any department:

```
budget history engineering     -> "No budget rollovers recorded yet for 'engineering'."  # real, genuinely empty
budget history Engineering     -> "No budget rollovers recorded yet for 'Engineering'."   # typo (capital E)
budget history marketing_ops   -> "No budget rollovers recorded yet for 'marketing_ops'." # hallucinated department
```

All three print byte-for-byte the same line modulo the department name
itself - confirmed identically for `budget expenses`. Also checked, by
direct `BudgetManager` calls with no mocking, that this isn't a CLI-only
artifact: `rollover_history()`/`recent_expenses()` themselves return the
exact same empty list for a real-but-empty, a typo'd, and a hallucinated
department - the gap is in `budgets.py`, the CLI just has no way to know
better.

Checked whether an agent-facing tool wraps either method the way
checkpoint 118 fixed `tools.py`'s `list_tasks` - it doesn't; `tools.py`
has no tool over `rollover_history()`/`recent_expenses()` at all, so
there is no third call site to fix here. Also checked the two web
routes that call the same methods (`web_server.py`'s
`/api/budget-rollovers`/`/api/budget-expenses`, via
`build_budget_rollovers_payload()`/`build_budget_expenses_payload()`) -
they have the identical gap, but return a bare JSON array with no field
to carry a note on when the list comes back empty. Fixing that would
mean changing the response shape from a bare list to an object (e.g.
`{"rollovers": [...], "note": ...}`), which the dashboard's
`loadBudgetRollovers()`/`loadBudgetExpenses()` would need updating for
too - a second, separable increment, not folded into this one (see Next
Steps). The dashboard JS itself never passes `?department=` today, so
this gap isn't reachable through the UI as it stands, only through a
direct API call or `curl`.

### 🔧 Fix

**`main_v2.py`**: both `budget_history()` and `budget_expenses()` now
check `department not in DepartmentManager.get_departments()` (already
imported; no new import needed) and print a
`"Note: '<department>' is not a recognized department name - expected
one of ..."` line before the result whenever a department was supplied
and isn't a real one - the exact message shape checkpoint 119 already
established for `--status`. The filter behavior itself is unchanged: an
unrecognized department still filters to zero matches (no silent
fallback to showing everything), and a recognized department - whether
it has real data or is genuinely empty - prints nothing extra.

### Behavior change: yes, named here per CLAUDE.md

`python main_v2.py budget history <dept>` and `budget expenses <dept>`
now sometimes print an extra `Note:` line they never did before. Every
other line of output (the rollover/expense table, the "nothing yet"
message, exit behavior) is byte-for-byte unchanged in every case -
additive disclosure only, exactly like checkpoints 118/119.

### 🧪 Validation

New `tests/test_cli_budget_unknown_department_note.py`, 4 tests, built
on the same `IsolatedCwd`/`_run_cli` harness checkpoint 119's test file
established: (1) four typo'd/hallucinated departments (`"Engineering"`,
`"enginering"`, `"marketing_ops"`, `"Sales"`) each get the note on both
`budget history` and `budget expenses`, naming the bad value and every
real department; (2) a real department (`"design"`) gets no note on
either command - checked as "no `Note:` present" rather than "output is
literally empty", since `budget_manager` is the real process-global
singleton loaded once at import time from whatever `data/budgets.json`
already exists at the repo root, which CLAUDE.md documents the suite run
as dirtying; running this file alone, `design` is genuinely empty, but
running it inside the full suite an earlier file's own fixture had
already legitimately spent against `design` first - either way is a
correctly-recognized department, so either way is a valid "no note"
regression guard, which is the only invariant this test actually needs;
(3) a real department (`"engineering"`) with real recorded expenses
*and* a real forced rollover (backdating `period_start`, the same
technique `tests/test_budgets.py`'s own rollover tests use) still prints
cleanly with no note; (4) calling either command with no department
argument at all is unaffected - checked the same way as (2), since by
the time this test runs in the back-to-back double loop, test (3) has
already put real data on the shared singleton.

Confirmed the test catches the regression: `git stash`'d the `main_v2.py`
change and re-ran the new file directly - failed immediately and
deterministically (`AssertionError: no disclosure for unrecognized
department 'Engineering'`). `git stash pop` restored the fix.
`python3 -m py_compile` clean on `main_v2.py` and the new test file;
`import main_v2, agent_decisions, agent_state, task_executor_v2,
workflows, web_server, budgets, departments, performance, core,
strategy, tools, llm_provider, visualization` clean. Full
`tests/test_*.py` suite (104 files including the new one) run twice
back-to-back from a clean `data/` state - all green both times. Restored
`data/agent_states.json`/`data/performance_metrics.json` and removed
every generated `data/budgets.json`/`data/workflows.json` after every
run, per CLAUDE.md.

### 🔬 Research (Slice 1: model/provider landscape)

Slice 1 (2026-11-27) was the least-recently-checked full slice per that
entry's own closing note. Re-verified rather than rotating further,
since the only still-open item in the whole rotation lives here (the
OpenAI side). **Anthropic side re-confirmed unchanged**: `claude-sonnet-5`/
`claude-opus-5` both still Active against the primary deprecations page,
same retirement dates as 2026-11-27. **OpenAI side still unverified,
still blocked** - `developers.openai.com` still fails DNS resolution
from this environment, the same failure recorded on 2026-11-27 and
2026-09-11. **No action needed, no code or dependency change** - full
detail in `RESEARCH_LOG.md`'s 2026-12-07 entry. Slice 2 (2026-12-04) is
now the least-recently-checked full slice for the next session.

### 📝 Next Steps

- **Closed this session**: `main_v2.py`'s `budget_history()` and
  `budget_expenses()` gave a typo'd or hallucinated `department` the
  same unlabeled empty result as a real department with genuinely
  nothing recorded - the fourth call site of the checkpoint 117/118/119
  bug family, now closed with the same `Note:` disclosure.
- **New, deliberately not touched this session**: `web_server.py`'s
  `/api/budget-rollovers` and `/api/budget-expenses` routes
  (`build_budget_rollovers_payload()`/`build_budget_expenses_payload()`)
  have the identical gap one layer further out - a typo'd `?department=`
  query param gets the same empty `[]` as a real, empty department.
  Unlike every prior fix in this family, the response is a bare JSON
  array with no field to carry a note when it's empty, so closing this
  means changing the shape to an object (`{"rollovers": [...], "note":
  ...}` or similar) and updating `static/dashboard.html`'s
  `loadBudgetRollovers()`/`loadBudgetExpenses()` (and their tests) to
  match - a real but separable increment, not a one-line addition like
  today's. Not currently reachable through the dashboard UI itself,
  since neither `loadBudgetRollovers()` nor `loadBudgetExpenses()`
  passes a `department` filter today - only a direct API caller or
  `curl` can hit it. Left for a session of its own.
- All standing policy-question items from checkpoints 42-119's Next
  Steps (token-cost rate, placeholder department heads,
  `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch,
  `customer_satisfaction`, `EventBus.subscribe()` zero subscribers,
  `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/
  `max_retries`, `AgentProfile.capabilities`, `core.py`'s
  `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`,
  `departments.py`'s `create_department()`/`list_departments()`, the
  weekly-hours accumulator, `main_v2.run_agent()`'s injection point,
  `rollover_forfeiture_threshold`'s hardcoded default, the three
  workflow templates' `design_lead`/`ceo`/`tech_lead` `approval_role`
  identity-scheme fork, `DecisionResult.decision`'s dead `"reject"`
  branch, `web_server.py`'s `_task_summary()` list/detail split
  (intentional, unchanged), `rank_candidate()`'s `workload_factor`
  ranking-quality note, `departments.py`'s `get_staff_count()`/
  `get_staff_range()` band-mismatch note, the negation-handling residual
  limits, `strategy.py`'s `apply_reallocations()` lock-bypass (still no
  live concurrent caller), checkpoint 109's resurfaced `can_execute()`
  `skill_level < 4` skill-gap-bypass policy question, and the
  `llm_provider.py` mock-provider `_mock_pick_status()` question raised
  by checkpoint 118) - unchanged, still open. The skill_level gate
  remains the most actionable owner decision pending.

### Files Modified
- `main_v2.py` - `budget_history()`/`budget_expenses()` print an
  unrecognized-department `Note:` line.
- `tests/test_cli_budget_unknown_department_note.py` - new, 4 tests.
- `RESEARCH_LOG.md` - Slice 1 re-check entry.
- `DAILY_PROGRESS.md` - this entry.

---

# Daily Progress Report - December 6, 2026

## 🔎 CHECKPOINT 119: `main_v2.py`'S CLI `list --status` HAD THE IDENTICAL DISCLOSURE GAP CHECKPOINT 118 CLOSED FOR THE AGENT-FACING TOOL, ONE FUNCTION OVER

### Housekeeping: yesterday's checkpoint 118 commit existed but was never on `main` or pushed

Session started with `HEAD` detached at `cb411f4` ([CHECKPOINT-118]),
fully validated (tests green, seed files restored per its own commit
message) but with local `main` and `origin/main` both still at `e703aae`
(checkpoint 117) - the prior session's work was never fast-forwarded
onto `main` or pushed. Confirmed `cb411f4` was a clean fast-forward of
`main` (`git log HEAD..main` empty) before acting: re-ran its own test
(`tests/test_list_tasks_unknown_status_note.py`) and `py_compile`, both
clean, then `git checkout main && git merge --ff-only cb411f4 && git
push origin main`. `origin/main` now correctly carries checkpoint 118.
Recording this so it isn't mistaken for data loss or a skipped
checkpoint by a future session reading `git log`.

### 🔎 Proven live before touching anything

Checkpoint 118's own Next Steps named this exact spot as a deliberate,
not-yet-fixed gap, explicitly scoped to "its own session": `main_v2.py`'s
CLI-level `list_tasks(status=None)` (the `python main_v2.py list
--status <x>` command, distinct from the agent-facing `list_tasks` tool
checkpoint 118 fixed in `tools.py`) has the identical unvalidated
`t["status"] == status` filter, with no disclosure of any kind.

Confirmed live via `main_v2.main()` run against a crafted `sys.argv`
inside an isolated temp directory (never touching the real repo's
`data/`), with one real `queued` task submitted and nothing escalated:

```
list --status escalated  -> "No tasks found."   # real status, genuinely empty
list --status Queued     -> "No tasks found."   # typo (capital Q)
list --status archived   -> "No tasks found."   # hallucinated status
```

All three printed byte-for-byte the same line. A human at a terminal
can in principle re-read their own typed command, unlike a model
reasoning over a JSON payload - but "No tasks found." carries no hint
that anything was mistyped at all, so the practical gap is the same
shape checkpoint 118 closed one function over, just a worse-off reader
on the other end of a plainer message.

### 🔧 Fix

**`main_v2.py`**: imports `tools.py`'s `KNOWN_TASK_STATUSES` (the
constant checkpoint 118 introduced - not a second, divergent
redefinition) and, in `list_tasks()`, prints a `"Note: '<status>' is not
a recognized task status - expected one of ..."` line immediately before
`"No tasks found."` whenever the requested `status` isn't one of the
four real values. Mirrors `tools.py`'s own fix exactly: the filter
behavior is unchanged (an unrecognized status still filters, so a
genuine typo doesn't silently show everything), and a recognized status
with zero real matches - `escalated` in the proof above - still prints
nothing extra. No change to `show_task()`, `show_status()`, or any other
CLI command; scoped to this one function.

### Behavior change: yes, named here per CLAUDE.md

`python main_v2.py list --status <x>` now sometimes prints an extra
`Note:` line it never did before. Every other line of output (the task
table, `"No tasks found."` itself, exit behavior) is byte-for-byte
unchanged in every case - additive disclosure only, exactly like
checkpoint 118.

### 🧪 Validation

New `tests/test_cli_list_unknown_status_note.py`, 4 tests, built on the
`IsolatedCwd`/`_run_cli` harness `tests/test_cli_flag_parsing.py` already
established for driving `main_v2.main()` against a crafted `sys.argv` in
a throwaway temp directory: (1) four typo'd/hallucinated statuses
(`"Queued"`, `"qeued"`, `"archived"`, `"In_Progress"`) each get the note,
name the bad value, and name every `KNOWN_TASK_STATUSES` value, while
still printing `"No tasks found."`; (2) a real status (`"escalated"`)
with genuinely zero matches prints exactly `"No tasks found.\n"` and
nothing else - regression guard against the fix contaminating a clean
empty reading; (3) a real status with a real match (`"queued"`) lists
cleanly with no note; (4) calling `list` with no `--status` at all is
byte-for-byte unaffected.

Confirmed the test catches the regression: `git stash`'d the `main_v2.py`
change and re-ran the new file directly - failed immediately and
deterministically (`AssertionError: no disclosure for unrecognized
status 'Queued'`). `git stash pop` restored the fix; reran clean twice
back-to-back. `python3 -m py_compile` clean on `main_v2.py` and the new
test file; `import main_v2, agent_decisions, agent_state,
task_executor_v2, workflows, web_server, budgets, departments,
performance, core, strategy, tools, llm_provider, visualization` clean.
Full `tests/test_*.py` suite (103 files including the new one) run
twice back-to-back - all green both times. Restored
`data/agent_states.json`/`data/performance_metrics.json` and removed
every generated `data/budgets.json`/`data/workflows.json` after every
run, per CLAUDE.md.

### 🔬 Research (Slice 5: observability platform choice)

Checkpoint 118's Next Steps named slice 4 as the next-due slot, but
re-deriving the rotation from each slice's own last-*full*-check date
shows slice 5 (observability) is actually stalest - still the
2026-09-11 baseline, since 2026-11-28 only re-checked one sub-piece
(OTel semconv stability) without re-surveying the platform question
itself. Found that **Langfuse was acquired by ClickHouse**, announced
2026-01-16: core features stay MIT per both companies' own
announcements, Langfuse Cloud keeps running standalone - the baseline's
verdict (self-host Langfuse once there's real work to observe; this
project emits no telemetry today) is unchanged. One discrepancy left
open rather than guessed at: secondary pricing pages disagree on
whether self-hosted SSO/RBAC still ship free post-acquisition;
`langfuse.com` doesn't resolve from this session's network, so the
primary docs couldn't settle it directly. **No action needed, no
dependency change** - full detail in `RESEARCH_LOG.md`'s 2026-12-06
entry. Slice 1 (2026-11-27) is now the least-recently-checked full
slice for the next session.

### 📝 Next Steps

- **Closed this session**: `main_v2.py`'s CLI `list_tasks()` gave a
  typo'd or hallucinated `--status` filter the same unlabeled "No tasks
  found." as a real status with genuinely nothing in it - checkpoint
  118's own named gap. Now prints a `Note:` line naming the bad value
  and the real ones, sharing `tools.py`'s `KNOWN_TASK_STATUSES` rather
  than redefining it.
- **New, deliberately not touched this session**: checkpoint 118's own
  open question about whether `llm_provider.py`'s mock tool-calling
  layer deserves a `_mock_pick_status()` (so `status` can be driven
  through `agent-run`'s natural-language CLI, the way
  `_mock_pick_department()` does for budget/capacity tools) is still
  unresolved - this session's fix is CLI-argument-driven (`--status`),
  not mock-provider-driven, so it doesn't bear on that question either
  way. Left for its own session, as checkpoint 118 already asked.
- **Policy correction for future sessions**: the research-rotation
  "least-recently-checked" slot named in a checkpoint's Next Steps
  should be re-derived from each slice's own last-*full*-check date
  before being trusted, not copied forward - this session found
  checkpoint 118's claim (slice 4 next) didn't hold up against slice
  5's actual 2026-09-11 baseline-only history. Not a defect in any code
  path, just a documentation-process note worth stating explicitly so
  it isn't silently relitigated again.
- All standing policy-question items from checkpoints 42-118's Next
  Steps (token-cost rate, placeholder department heads,
  `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch,
  `customer_satisfaction`, `EventBus.subscribe()` zero subscribers,
  `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/
  `max_retries`, `AgentProfile.capabilities`, `core.py`'s
  `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`,
  `departments.py`'s `create_department()`/`list_departments()`, the
  weekly-hours accumulator, `main_v2.run_agent()`'s injection point,
  `rollover_forfeiture_threshold`'s hardcoded default, the three
  workflow templates' `design_lead`/`ceo`/`tech_lead` `approval_role`
  identity-scheme fork, `DecisionResult.decision`'s dead `"reject"`
  branch, `web_server.py`'s `_task_summary()` list/detail split
  (intentional, unchanged), `rank_candidate()`'s `workload_factor`
  ranking-quality note, `departments.py`'s `get_staff_count()`/
  `get_staff_range()` band-mismatch note, the negation-handling residual
  limits, `strategy.py`'s `apply_reallocations()` lock-bypass (still no
  live concurrent caller), checkpoint 109's resurfaced `can_execute()`
  `skill_level < 4` skill-gap-bypass policy question, and the
  `llm_provider.py` mock-provider `_mock_pick_status()` question raised
  above) - unchanged, still open. The skill_level gate remains the most
  actionable owner decision pending.

### Files Modified
- `main_v2.py` - imports `KNOWN_TASK_STATUSES` from `tools`;
  `list_tasks()` prints an unrecognized-status `Note:` line.
- `tests/test_cli_list_unknown_status_note.py` - new, 4 tests.
- `RESEARCH_LOG.md` - Slice 5 re-check entry.
- `DAILY_PROGRESS.md` - this entry.

---

# Daily Progress Report - December 5, 2026

## 🔎 CHECKPOINT 118: `list_tasks()`'S STATUS FILTER COULDN'T TELL A MODEL "THAT STATUS ISN'T REAL" FROM "THAT STATUS IS REAL AND JUST EMPTY RIGHT NOW"

Session opened on `main` already in sync with `origin/main` at `e703aae`
(checkpoint 117). Ran the full 106-file suite before starting new work -
all green. Restored the two seed files afterward.

### 🔎 Proven live before touching anything

Checkpoint 117's own Next Steps named this exact spot as a deliberate,
unfixed defect left for a session of its own: `tools.py`'s `list_tasks()`
filters on `status` with plain string equality and no validation against
the values its own description names, "the same shape of bug [checkpoint
117] just fixed for capacity, one function over."

Confirmed live, direct `ToolRegistry.execute()` calls against an isolated
tasks fixture, no mocking:

```
list_tasks({"status": "escalated"})  -> {"total_matching": 0, "showing": 0, "tasks": []}   # real status, genuinely empty
list_tasks({"status": "Queued"})     -> {"total_matching": 0, "showing": 0, "tasks": []}   # typo (capital Q)
list_tasks({"status": "archived"})   -> {"total_matching": 0, "showing": 0, "tasks": []}   # hallucinated status
```

All three are byte-for-byte identical. A model that asks for `"Queued"`
and gets zero results has no way to tell it mistyped the filter from
correctly learning there is nothing queued - exactly the fabricated-
confidence shape checkpoint 117 closed for `get_department_capacity()`.

While proving this, found a second, related defect in the same function:
the tool's own description and parameter schema named only three of the
four real status values `main_v2.py` ever writes into `tasks.json`
(`"queued"`, `"completed"`, `"escalated"`) - `"failed"`, written by
`_task_status_for_result()` when a task's execution thread raises, was
never mentioned. It worked correctly as a filter
(`list_tasks({"status": "failed"})` returned real matches) but a model
reading the tool description had no way to know to ask for it - confirmed
live alongside the three cases above.

### 🔧 Fix

**`tools.py`**: added a module-level `KNOWN_TASK_STATUSES = ("queued",
"completed", "escalated", "failed")` tuple, used in three places so the
description and the validation can't drift apart again: (1) the
`list_tasks` tool's `description` and its `status` parameter's
`description`, which now name all four real values instead of three; (2)
`list_tasks()`'s handler, which still filters on an unrecognized status
(so a genuine typo doesn't silently fall back to showing everything) but
now appends a `"note"` naming the bad value and the recognized ones when
`status` isn't in the known set. A recognized status with zero matches
gets no note - that case is real and needs no disclosure, same as
`get_department_capacity`'s fix only firing on the ambiguous zero-agent
case, not every zero. The existing truncation note and the new
unknown-status note can both fire into the same `"note"` field (joined,
space-separated) rather than one silently overwriting the other, though
in practice they're mutually exclusive today - an unrecognized status
always filters to zero matches, which can never also be a truncated set.

No change to any other tool in this file, to `CapacityManager`, or to how
`main_v2.py`/`task_executor_v2.py` write `status` - this is scoped to the
one handler and its own description/schema.

### Behavior change: yes, named here per CLAUDE.md

`list_tasks`'s JSON payload now sometimes carries a `"note"` it never did
before, and its tool description now advertises `"failed"` as a filter
value it always silently accepted but never told a model about. Every
other field (`total_matching`, `showing`, each listed task's contents) is
byte-for-byte unchanged in every case - additive disclosure, not a value
change.

### 🧪 Validation

New `tests/test_list_tasks_unknown_status_note.py`, 4 tests: (1) four
typo'd/hallucinated statuses (`"Queued"`, `"qeued"`, `"archived"`,
`"In_Progress"`) against a fixture with real tasks all get the note,
name the bad value, and name every known status; (2) a real status
(`"escalated"`) with genuinely zero matches gets no spurious note -
regression guard against the fix contaminating a clean empty reading;
(3) all four `KNOWN_TASK_STATUSES` values, including `"failed"`, match
real fixture tasks cleanly with no note - pins that the fix didn't
accidentally start flagging a real status; (4) calling with no `status`
argument at all is byte-for-byte unaffected.

Confirmed the test catches the regression: `git stash`'d `tools.py` back
to the pre-fix version and re-ran the new file directly - failed
immediately and deterministically (`ImportError: cannot import name
'KNOWN_TASK_STATUSES' from 'tools'`, since the whole mechanism doesn't
exist pre-fix). `git stash pop` restored the fix; ran the file again,
twice back-to-back, both green with identical output. Ran the full
`tests/test_*.py` suite (107 files including the new one) twice
back-to-back - all green both times. `python3 -m py_compile` clean on
`tools.py` and the new test file; `import main_v2, agent_decisions,
agent_state, task_executor_v2, workflows, web_server, budgets,
departments, performance, core, strategy, tools, llm_provider,
visualization` clean.

Tried to exercise this live through `main_v2.py agent-run`'s real CLI the
way checkpoint 117 did, and hit a genuine, pre-existing limitation worth
naming honestly rather than papering over: `llm_provider.py`'s
`_mock_tool_response()` (the only provider this container can actually
run) always calls `list_tasks` with `args = {}` - it has no equivalent of
`_mock_pick_department()` to extract a status word from the prompt text,
so no natural-language CLI prompt can drive the `status` argument at all
through the mock provider. This is not a defect introduced or masked by
this fix (the mock provider has never passed a status filter to
`list_tasks`, filtered or not), so it is out of scope here, but it means
end-to-end validation for this specific change stopped at the
`ToolRegistry`/ `build_readonly_registry()` level - the exact function
object `main_v2.py` and `task_executor_v2.py` construct and call in
production, just not driven through the mock LLM's text-sniffing layer.
Restored `data/agent_states.json`/`data/performance_metrics.json` and
removed every generated `data/budgets.json`/`data/workflows.json` (plus
this session's `data/test_listnote_*.json`) after every run, per
CLAUDE.md.

### 🔬 Research (Slice 3: agent frameworks - org/budget/capacity modeling, least-recently-checked)

Last dedicated check was 2026-10-14 ("nothing changed"). This pass found
two real candidates for the first time in this slice's history -
**SynthOrg** (`github.com/Aureliolo/synthorg`: departments, hierarchy,
per-run budgets with hard cost ceilings) and **OfficeTown** (arXiv
2610.23194: a generated org with 12 professionals across 7 departments
and a staffing target/cap) - but neither is adoptable. SynthOrg carries
three independent disqualifiers checked directly against the repo: it is
licensed **BUSL-1.1** (a source-available license this log's own rules
flag as dressed-up-as-open-source), was **archived by its owner on
2026-09-03** (read-only, dead), and its own README calls it **pre-alpha,
not yet fully working** - any one of the three would be enough alone.
OfficeTown couldn't be checked past its abstract: `arxiv.org` doesn't
resolve from this session's network, so no evidence of a public code
release was found in what *is* reachable, and per this log's own
confidence-note convention it's recorded as an unverified candidate to
revisit, not promoted to a finding. **No action needed, no dependency
change** - full detail in `RESEARCH_LOG.md`'s 2026-12-05 entry. Slice 4
(durable execution/persistence, last checked 2026-11-30) is now the
least-recently-checked rotation slot.

### 📝 Next Steps

- **Closed this session**: `tools.py`'s `list_tasks()` gave a typo'd or
  hallucinated `status` filter the exact same zero-matches payload as a
  real status with genuinely nothing in it, with no disclosure - the
  checkpoint-117 Next Steps item named explicitly. Now emits a `"note"`
  on any unrecognized status, and its description/schema finally name
  `"failed"` as a valid filter value alongside the three it already
  named.
- **New, deliberately not touched this session**: `main_v2.py`'s own
  CLI-level `list_tasks(status=None)` (the `agent-run`-adjacent `list`
  command, distinct from the agent-facing tool this checkpoint fixed)
  has the identical unvalidated `t["status"] == status` filter with no
  disclosure at all - a human typing a typo'd status at the CLI just
  sees "No tasks found." with no hint why. Lower priority than the
  agent-facing tool (a human at a terminal can re-read their own typo;
  a model reasoning over a tool result cannot), but the same shape of
  gap, one more function over again. Left for its own session.
- **New, deliberately not touched this session**: `llm_provider.py`'s
  mock tool-calling layer has no mechanism to extract a `status` value
  from prompt text for `list_tasks`, unlike `_mock_pick_department()`
  for the budget/capacity tools - discovered while trying to validate
  this fix end-to-end through `agent-run`. Means this specific filter
  path can never be demonstrated through the CLI with the mock
  provider, only through direct `ToolRegistry`/unit-level calls. Not a
  correctness bug (the real filter logic is unaffected and was
  validated directly), but worth a deliberate decision: is a
  `_mock_pick_status()` worth adding for future checkpoints that touch
  this tool, or is unit-level validation sufficient given this is a
  mock provider only ever used for offline-testable determinism, not a
  production code path at all?
- All standing policy-question items from checkpoints 42-117's Next
  Steps (token-cost rate, placeholder department heads,
  `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch,
  `customer_satisfaction`, `EventBus.subscribe()` zero subscribers,
  `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/
  `max_retries`, `AgentProfile.capabilities`, `core.py`'s
  `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`,
  `departments.py`'s `create_department()`/`list_departments()`, the
  weekly-hours accumulator, `main_v2.run_agent()`'s injection point,
  `rollover_forfeiture_threshold`'s hardcoded default, the three
  workflow templates' `design_lead`/`ceo`/`tech_lead` `approval_role`
  identity-scheme fork, `DecisionResult.decision`'s dead `"reject"`
  branch, `web_server.py`'s `_task_summary()` list/detail split
  (intentional, unchanged), `rank_candidate()`'s `workload_factor`
  ranking-quality note, `departments.py`'s `get_staff_count()`/
  `get_staff_range()` band-mismatch note, the negation-handling residual
  limits, `strategy.py`'s `apply_reallocations()` lock-bypass (still no
  live concurrent caller), and checkpoint 109's resurfaced `can_execute()`
  `skill_level < 4` skill-gap-bypass policy question) - unchanged, still
  open. The skill_level gate remains the most actionable owner decision
  pending.

### Files Modified
- `tools.py` - `KNOWN_TASK_STATUSES` constant; `list_tasks()`
  unrecognized-status disclosure; `list_tasks` tool description/schema
  now name `"failed"`.
- `tests/test_list_tasks_unknown_status_note.py` - new, 4 tests.
- `RESEARCH_LOG.md` - Slice 3 re-check entry.
- `DAILY_PROGRESS.md` - this entry.

---

# Daily Progress Report - December 4, 2026

## 🔎 CHECKPOINT 117: `get_department_capacity()` HAD NO WAY TO TELL A MODEL "THIS DEPARTMENT DOESN'T EXIST" FROM "THIS DEPARTMENT EXISTS AND IS SIMPLY IDLE"

Session opened on `main` already in sync with `origin/main` at `e66ae54`
(checkpoint 116). Ran the full 104-file suite before starting new work -
all green. Restored the two seed files afterward.

### 🔎 Proven live before touching anything

Audited `tools.py` end to end - the agent-facing read-only tool layer,
under-covered relative to its size and security sensitivity (29 prior
`DAILY_PROGRESS.md` mentions for 376 lines, one of the lowest coverage
ratios in the codebase) - looking specifically for the asymmetry that
`build_delegation_tool()`'s own docstring already names as the thing to
avoid: a model getting a silent, plausible-looking wrong answer instead
of an immediately correctable error.

Found it one function over. `delegate_to` validates its `department`
argument against `DepartmentManager.get_departments()` and raises a
named `"Unknown department"` error for a typo or a hallucinated name -
exactly the guard its own docstring says exists "so a model gets an
immediately correctable error rather than a silent ... much later."
`get_department_budget` and `get_department_capacity`, the two read-only
lookup tools right next to it in the same file, have no such guard.

Confirmed live, direct `ToolRegistry.execute()` calls, no mocking:

```
registry.execute("get_department_capacity", {"department": "enginering"})
-> ok=True {"department": "enginering", "agent_count": 0, "total_capacity": 0,
            "current_workload": 0, "slack": 0, "utilization_pct": 0.0}
registry.execute("get_department_capacity", {"department": "Engineering"})
-> ok=True {same all-zero shape}
registry.execute("get_department_capacity", {"department": "nonexistent_dept"})
-> ok=True {same all-zero shape}
```

Every one of those returns `ok=True` and a fully-populated, confident
JSON payload - indistinguishable from the shape a real, legitimately
idle department would return. `get_department_budget` already has an
honesty mechanism for the analogous situation: when `budgets.get_budget()`
returns `None`, the tool reports `"allocated": null` plus a `"note"` -
`"No budget has been allocated for this department yet."` -
`get_department_capacity` had no equivalent field under any condition;
it is the only handler in `tools.py` that never emits a `"note"` at all
(`get_department_budget` has one, `list_tasks` has two - absent file,
truncation).

Checked whether validating against `DepartmentManager.get_departments()`
the same way `delegate_to` does would be the right fix, and confirmed it
would not: `build_readonly_registry()` takes injected `budgets`/`capacity`
managers precisely so tests can use isolated, synthetic department
namespaces (`tests/test_tools.py`'s own `"qa_tools_eng"`, not a real
`config.json` department) without touching `data/*.json` - unlike
`delegate_to`, which always targets a real agent and therefore must be
constrained to real department names. Validating the read-only lookups
against the global department list would reject that entire
dependency-injection pattern across the test suite for no real safety
gain, since these two tools never route to a live agent - they only
report state.

### 🔧 Fix

**`tools.py`'s `get_department_capacity()`**: when `CapacitySnapshot.
agent_count == 0`, the payload now carries a `"note"` saying no agents
are registered under that name and pointing at `list_departments` -
honest rather than silent, the same style `get_department_budget` and
`list_tasks` already use elsewhere in this file. The note fires on *any*
zero-agent reading, real department or not - the data model genuinely
cannot distinguish the two cases (`CapacityManager.snapshot()` just sums
over agents whose `profile.department` matches the string), so the tool
does not pretend to a certainty it doesn't have. No change to
`CapacitySnapshot`, `CapacityManager`, or any numeric field this or any
other caller reads - `task_executor_v2.py`'s `_effective_staff_count()`
and every other direct `CapacitySnapshot` consumer are untouched; this is
scoped to the one dict this one tool handler builds.

No change to `get_department_budget` - its existing `"note"` already
covers the analogous case honestly, as confirmed in validation below.

### Behavior change: yes, named here per CLAUDE.md

`get_department_capacity`'s JSON payload now sometimes carries an extra
`"note"` key it never did before. Every existing numeric field
(`agent_count`, `total_capacity`, `current_workload`, `slack`,
`utilization_pct`) is byte-for-byte unchanged in every case - this is an
additive disclosure, not a value change, and only appears when
`agent_count == 0`.

### 🧪 Validation

New `tests/test_capacity_tool_unknown_department_note.py`, 4 tests: (1)
three hallucinated/typo'd department names against a registry with one
real, staffed department all get the note; (2) the real staffed
department's reading has no spurious note (regression guard against the
fix contaminating a clean reading); (3) a real-but-currently-unstaffed
department also gets the note, pinning that this is honest disclosure
of genuine ambiguity, not an error code for "known bad input"; (4)
`get_department_budget` is unaffected by this change.

Confirmed the test catches the regression: `git stash`'d `tools.py`
back to the pre-fix version and re-ran the new file directly - failed
immediately and deterministically (`AssertionError: no disclosure for
hallucinated department 'Qa_Tools_Eng'`). `git stash pop` restored the
fix; ran the file again, twice back-to-back, both green with identical
output. Ran the full `tests/test_*.py` suite (105 files including the
new one) twice back-to-back - all green both times.
`python3 -m py_compile` clean on `tools.py` and the new test file;
`import main_v2, agent_decisions, agent_state, task_executor_v2,
workflows, web_server, budgets, departments, performance, core, strategy,
tools, llm_provider, visualization` clean. Exercised the real pipeline
end to end, not just the unit-level tool registry: `main_v2.py agent-run
"How much free capacity does the Enginering department have right now?"`
in an isolated temp directory (`config.json` copied in, `PYTHONPATH` set,
fresh unstaffed registry) - the mock provider's tool call to
`get_department_capacity` returned the new note live through the real
CLI output. Restored `data/agent_states.json`/`data/performance_metrics.json`
and removed every generated `data/budgets.json`/`data/workflows.json`
(plus this session's `data/test_capnote_*.json`/`data/test_tools_*.json`)
after every run, per CLAUDE.md.

### 🔬 Research (Slice 2: MCP spec changes - least-recently-checked, re-confirmed)

Last dedicated check was 2026-09-18 ("nothing changed" against the
2026-07-28 spec). Re-checked today: **still nothing newer.** 2026-07-28
remains the current specification - the official changelog and
secondary coverage (The Register, WorkOS, the Agentic AI Foundation) all
agree no newer revision or release candidate exists as of late November
2026, with the next revisions targeted for March and September 2027.
Confirms the same shape already on record (protocol-level sessions
removed, version/capability info moved into per-request `_meta`,
Ping/`logging/setLevel`/SSE resumability removed, Roots/Sampling/Logging/
Dynamic Client Registration deprecated under a 12-month compat window,
CIMD as the standard auth registration path) - no new information beyond
reconfirming the date. **No action needed** - exposing this system as an
MCP server over stdio remains the same cheap, not-yet-built, not-blocked
candidate the baseline sweep identified. This was the least-recently-
checked slice in the rotation (2026-09-18, vs. slice 4 at 2026-11-30,
slice 6 at 2026-11-29, slice 1 at 2026-11-27); slice 3 (agent frameworks,
2026-10-14) is now the oldest unchecked slot for the next session.

Sources: [modelcontextprotocol.io/specification/2026-07-28/changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog), [blog.modelcontextprotocol.io/posts/2026-07-28](https://blog.modelcontextprotocol.io/posts/2026-07-28/), [theregister.com - MCP gets an enterprise makeover](https://theregister.com/ai-and-ml/2026/07/29/mcp-gets-an-enterprise-makeover/5280027)

### 📝 Next Steps

- **Closed this session**: `tools.py`'s `get_department_capacity()` gave
  a hallucinated or typo'd department name the exact same confident,
  fully-populated zero-reading as a real idle department, with no
  disclosure at all - the one tool in this file with no honesty
  mechanism for that ambiguity. Now emits a `"note"` whenever
  `agent_count == 0`, matching `get_department_budget`'s existing style.
- Slice 3 (agent frameworks - org/budget/capacity modeling, last checked
  2026-10-14) is now the least-recently-checked research rotation slot.
- All standing policy-question items from checkpoints 42-116's Next
  Steps (token-cost rate, placeholder department heads,
  `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch,
  `customer_satisfaction`, `EventBus.subscribe()` zero subscribers,
  `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/
  `max_retries`, `AgentProfile.capabilities`, `core.py`'s
  `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`,
  `departments.py`'s `create_department()`/`list_departments()`, the
  weekly-hours accumulator, `main_v2.run_agent()`'s injection point,
  `rollover_forfeiture_threshold`'s hardcoded default, the three
  workflow templates' `design_lead`/`ceo`/`tech_lead` `approval_role`
  identity-scheme fork, `DecisionResult.decision`'s dead `"reject"`
  branch, `web_server.py`'s `_task_summary()` list/detail split
  (intentional, unchanged), `rank_candidate()`'s `workload_factor`
  ranking-quality note, `departments.py`'s `get_staff_count()`/
  `get_staff_range()` band-mismatch note, the negation-handling residual
  limits, `strategy.py`'s `apply_reallocations()` lock-bypass (still no
  live concurrent caller), and checkpoint 109's resurfaced `can_execute()`
  `skill_level < 4` skill-gap-bypass policy question) - unchanged, still
  open. The skill_level gate remains the most actionable owner decision
  pending.
- **New, related, deliberately not fixed this session**: `tools.py`'s
  `list_tasks()` accepts a free-text `status` filter with no validation
  against the three values its own description names (`queued`,
  `completed`, `escalated`) - a typo'd status silently returns zero
  matches with no disclosure, the same shape of bug this checkpoint just
  fixed for capacity, one function over. Left for a session of its own
  rather than folded in here under time pressure; unlike capacity's fix,
  it needs a decision on whether an unrecognized status should be an
  error (`list_tasks` has never raised before) or a `"note"` the way this
  checkpoint's fix does - a judgment call worth making deliberately, not
  inside this one's diff.

---

# Daily Progress Report - December 3, 2026

## 📉 CHECKPOINT 116: CHECKPOINT 94'S "COULD BE NICER, NOT PROVABLY WRONG" VERDICT ON `get_quality_trend()` DIDN'T HOLD AT THE ONE POINT IT NEVER TRIED

Session opened on `main` already in sync with `origin/main` at `ff48c49`
(checkpoint 115) - no detached-HEAD reconciliation needed this time. Ran
the full 103-file suite before starting new work - all green. Restored
the two seed files the run dirtied afterward.

### 🔎 Proven live before touching anything

Spent a long first pass ruling out several candidates before finding one
that actually held up - recorded honestly rather than skipped:

- `strategy.py`'s `StrategicPlanner.apply_reallocations()` mutates
  `DepartmentBudget.allocated` directly (`from_budget.allocated -=
  amount` / `to_budget.allocated += amount`), bypassing `BudgetManager`'s
  `_lock` entirely - the one place in the repo outside `budgets.py`
  itself that touches `.allocated` without it. Structurally identical to
  the checkpoints 113/114 bug family, but unlike those, it has no live
  concurrent caller today: it's only reachable from `main_v2.py`'s
  single-threaded `strategy --apply` CLI command, never from
  `execute_parallel()`'s `ThreadPoolExecutor` or `web_server.py`'s
  threaded routes (which only call the read-only `propose_reallocations()`
  via `/api/strategy`). Per CLAUDE.md's "prove the defect before fixing
  it," left alone - a latent risk if a future caller ever runs it
  concurrently with budget mutations, not a demonstrated one today.
- Re-examined the long-standing "three workflow templates' unapprovable
  `design_lead`/`ceo`/`tech_lead` `approval_role`s" Next Steps item,
  since `design_lead` doesn't match `task_executor_v2.py`'s real
  `f"{department}_head"` agent-id convention (the design department's
  real head is `design_head`). Checked `DAILY_PROGRESS.md` before
  touching anything: checkpoint ~42's own history (search `design_lead`)
  shows this is a known, deliberate fork between two identity schemes -
  the old seed-data identities (`design_lead`/`eng_lead`/`ceo`, still
  what `data/agent_states.json`'s tracked seed and the approval system
  were built against) and the newer `config.json` `{department}_head`
  identities `task_executor_v2.py` actually constructs at runtime - and
  was explicitly left as an owner policy question ("should these special
  roles get a real construction path, or should approval route through
  real department heads?"), not a bug to settle inside a refactor. Not
  touched here either.

A background research fork then surveyed `agent_decisions.py`,
`performance.py`, `departments.py`'s remaining functions, `web_server.py`'s
payload builders, and `llm_provider.py` for a fresh, non-policy defect.
It surfaced `performance.py`'s `AgentMetrics.get_quality_trend()` with an
important caveat attached: checkpoint 94's own research fork had already
examined this exact function and ruled it "dampens the trend signal in a
narrow band, but no constructed case flipped its direction vs. the true
signal - 'could be nicer,' not provably wrong" - left alone.

Checked whether that verdict actually covered the case the new fork built.
It didn't. `get_quality_trend(window=5)`'s pre-fix code: `older =
self.quality_scores[-window*2:-window] if len(...) >= window*2 else
self.quality_scores[:window]`. Checkpoint 94's fork evidently tested the
`window < total < window*2` band, where `recent` (`scores[-window:]`) and
the fallback `older` (`scores[:window]`) *partially* overlap - the
dampening they described and correctly judged non-provable. Nobody had
constructed the exact boundary, `total == window`. At that one count,
`scores[:window]` and `scores[-window:]` aren't overlapping - they're
*identical*, the entire history on both sides. `recent_avg == older_avg`
by construction, every time, regardless of what those `window` scores
actually are. That's not damping, it's total signal elimination, and it
lands exactly on the one count where this method stops returning
`"insufficient_data"` and starts being trusted by
`get_recommendations()`'s `quality_decline` check (wired in since an
earlier checkpoint - confirmed still the only caller via
`grep -rn "get_quality_trend"`).

Confirmed live, direct import, no mocking:

```
quality_scores = [5.0, 4.0, 3.0, 2.0, 1.0]   # as unambiguous a decline as five numbers can be
get_quality_trend() -> (0.0, 'stable')
```

A textbook monotonic 5->1 decline read "stable." End to end through the
real consumer: `PerformanceAnalytics.get_recommendations()` on an agent
with exactly these five scores returns zero `quality_decline`
recommendations - the exact gap checkpoint 94 was specifically checking
for ("no constructed case flipped direction") and didn't find, because it
never built this count.

### 🔧 Fix

**`performance.py` `AgentMetrics.get_quality_trend()`**: the
"insufficient data" cutoff is now `len(self.quality_scores) < window + 1`,
not `< window` - you need at least one score *before* the recent window
to have any older reference point to compare against at all; at exactly
`window` scores there is no "before" yet. And whenever there's less than
a full second window of history (`window < total < window*2`), `older`
now draws only from `self.quality_scores[:-window]` (strictly everything
before `recent`) instead of `self.quality_scores[:window]` - so the two
windows can never overlap at *any* count, not just not-identically-overlap
at the one boundary this session's repro targeted. The `total >= window*2`
branch (full, disjoint double window) is byte-for-byte unchanged - the
existing 10-score regression fixture in
`tests/test_quality_trend_recommendation.py` still reads the identical
`-1.76 "declining"` it always has.

No change to `_compute_metrics()`, `update()`, any other
`AgentMetrics`/`DepartmentMetrics`/`SystemMetrics` field, or any other
`get_recommendations()` check (`training_needed`, `over_capacity`,
`budget_risk`, etc.) - this is a one-method fix, scoped to the single
boundary condition that was wrong.

### Behavior change: yes, named here per CLAUDE.md

An agent with exactly `window` (5) recorded tasks now reads
`"insufficient_data"` instead of a guaranteed-false `"stable"` - one task
later than before. This delays `quality_decline`'s first possible firing
by exactly one task per agent; it does not change anything about agents
with 6+ or fewer-than-5 recorded tasks, and does not change what
`avg_quality`/`success_rate`/any other metric reports.

### 🧪 Validation

New `tests/test_quality_trend_window_boundary.py`, 6 tests: (1) exactly
`window` monotonic-decline scores now read `insufficient_data`, not the
old guaranteed-false `stable`; (2)/(3) `window + 1` scores correctly read
`declining`/`improving` once a real older reference point exists; (4)
fewer than `window` scores still read `insufficient_data` (unchanged);
(5) the existing 10-score (`window*2`) fixture is byte-identical to
before (`-1.76 declining`); (6) the real consumer,
`get_recommendations()`, stays silent at exactly `window` tasks and fires
`quality_decline` once a 6th real task confirms the decline.

Confirmed the fix actually catches the regression: `git stash`'d
`performance.py` back to the pre-fix version and re-ran the new test file
directly - test 1 failed immediately and deterministically
(`AssertionError` on `direction == "insufficient_data"`, got `"stable"`).
`git stash pop` restored the fix; ran the full file again, twice
back-to-back, both green with identical output. Ran the full
`tests/test_*.py` suite (104 files including the new one) twice
back-to-back - all green both times. `python3 -m py_compile` clean on
`performance.py` and the new test file;
`import main_v2, agent_decisions, agent_state, task_executor_v2,
workflows, web_server, budgets, departments, performance, core, strategy,
tools, llm_provider, visualization` clean. Exercised the real
`PerformanceAnalytics` end-to-end in an isolated temp directory (not just
the unit-level `AgentMetrics`): recorded 5 declining real tasks for
`engineering_head` through `record_task()`, confirmed `generate_report()`
and `get_recommendations()` both stay silent at exactly 5, then recorded
a 6th and confirmed `quality_decline` fires with the real report text.
Restored `data/agent_states.json`/`data/performance_metrics.json` and
removed every generated `data/budgets.json`/`data/workflows.json` after
every run, per CLAUDE.md.

### 📝 Next Steps

- **Closed this session**: `performance.py`'s `AgentMetrics.
  get_quality_trend()` guaranteed-`"stable"` reading at exactly `window`
  total scores - a narrower, previously-untested instance of the
  overlapping-window family checkpoint 94 had already looked at and
  (correctly, for the band it tested) ruled non-provable. Fixed so the
  recent/older windows never overlap at any count.
- **Recorded, not fixed, two candidates checked this session**:
  `strategy.py`'s `StrategicPlanner.apply_reallocations()` bypasses
  `BudgetManager`'s lock when mutating `.allocated` directly - a real
  structural anomaly with no live concurrent caller today (see above); a
  future session should re-check this the moment `apply_reallocations()`/
  `rebalance()` ever gains a caller reachable from `execute_parallel()`'s
  worker threads or a web route, the same way checkpoint 113 proved the
  save()-race family live. And the `design_lead`/`ceo`/`tech_lead`
  approval-role identity fork (old seed-data ids vs. new
  `{department}_head` ids) - confirmed still exactly the policy question
  checkpoint 42/101's own history already named, not reopened.
- All other standing policy-question items from checkpoints 42-115's Next
  Steps (token-cost rate, placeholder department heads,
  `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch,
  `customer_satisfaction`, `EventBus.subscribe()` zero subscribers,
  `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/
  `max_retries`, `AgentProfile.capabilities`, `core.py`'s
  `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`,
  `departments.py`'s `create_department()`/`list_departments()`, the
  weekly-hours accumulator, `main_v2.run_agent()`'s injection point,
  `rollover_forfeiture_threshold`'s hardcoded default, the three
  workflow templates' `design_lead`/`ceo`/`tech_lead` `approval_role`
  identity-scheme fork (re-confirmed above, still open),
  `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s
  `_task_summary()` list/detail split (intentional, unchanged),
  `rank_candidate()`'s `workload_factor` ranking-quality note,
  `departments.py`'s `get_staff_count()`/`get_staff_range()`
  band-mismatch note, the negation-handling residual limits, and
  checkpoint 109's resurfaced `can_execute()` `skill_level < 4`
  skill-gap-bypass policy question) - unchanged, still open. The
  skill_level gate remains the most actionable owner decision pending.

---

# Daily Progress Report - December 2, 2026

## 🐛 CHECKPOINT 115: CHECKPOINT 114'S FLAGGED INSTANCE_ID COLLISION - FIXED, THE MORE SEVERE BUG LEFT STANDING YESTERDAY

Session opened detached from `refs/heads/main`, one commit ahead of the
locally-cached `main` ref (same recurring container quirk checkpoints
107-114 each hit). `git fetch origin main` confirmed `origin/main` was
already at `HEAD`'s commit (`b5bdce0`, checkpoint 114) - nothing lost or
unpushed, just a stale local ref. Fast-forwarded `main` to it and moved
on. Ran the full 98-file suite before starting new work - all green.
Restored the two seed files the run dirtied afterward.

### 🔎 Proven live before touching anything

Picked up the one concrete, actionable item checkpoint 114 left open:
`WorkflowTemplate.create_instance()`'s instance_id scheme,
`f"{workflow_id}_{int(time.time())}_{id(input_data) % 10000}"`, collides
on nearly every call in a tight loop because `int(time.time())` barely
advances and CPython's allocator reuses the same address for same-sized,
short-lived dict objects, making `id(input_data) % 10000` repeat too.

Reproduced it myself before changing anything, independent of checkpoint
114's own numbers: 2,000 consecutive single-threaded
`template.create_instance({"n": i})` calls on one template produced
**1,933 colliding ids out of 2,000** (96.65%), only 67 distinct ids total.
Zero concurrency involved - this is a correctness bug in the id scheme
itself, not a race. Each collision means
`WorkflowEngine.instances[instance.instance_id] = instance` (in
`create_instance()`) silently overwrites a different, unrelated
`WorkflowInstance` - the started/in-progress one that happened to land on
the same id a moment earlier - with no exception, no error field, and
nothing in `workflow status` to say it happened. This is the project's
own signature failure mode (work silently recorded as something it isn't)
applied to workflow instances specifically.

### 🔧 Fix

Replaced the id scheme in `WorkflowTemplate.create_instance()`
(`workflows.py`) with `f"{self.workflow_id}_{uuid.uuid4().hex}"`. Kept the
`workflow_id` prefix (nothing in the codebase parses an instance_id to
recover it, but it's what every log line, CLI message, and the dashboard
show, so dropping it would be a readability regression for no reason);
replaced the collision-prone timestamp+`id()` suffix with a full
`uuid.uuid4().hex` (32 hex chars, 122 bits of randomness) instead of a
truncated version or a per-template monotonic counter - a counter reset
to 0 on every fresh process (templates are never persisted, per
`WorkflowEngine`'s own docstring) could still collide with an
already-on-disk id loaded from a prior process run at the same wall-clock
second; `uuid4` has no such cross-process edge case to reason about.
`time` import removed from `workflows.py` - nothing else in the file used
it.

No behavior change to anything that reads an instance_id as an opaque
string (every CLI command, `web_server.py`'s routes, and
`_budget_reference()`'s `f"wf:{instance_id}:{step_id}"` all just pass it
through) - the only user-visible difference is the id's own format, e.g.
`bug_fix_1701...4521` (timestamp_shortint) becomes
`bug_fix_a0bdb65f3e244385bf9099f728d24453` (uuid hex). Flagged here per
CLAUDE.md's "say when behavior changes" rule even though no decision
logic changes: anything that stored or displayed an old-format id for
comparison (none found in this codebase) would need updating.

### 🧪 Validation

New `tests/test_workflow_instance_id_uniqueness.py`, 2 tests: (1) the
exact tight-loop shape that proved the bug live - 2,000 single-threaded
`create_instance()` calls on one template, asserting zero collisions; (2)
500 instances created back-to-back through the real
`WorkflowEngine.create_instance()` path, asserting all 500 remain in
`self.instances` with their own distinct `input_data` intact (the actual
failure mode a collision causes, one level up from the raw id check).

Confirmed the test actually catches the regression: temporarily reverted
`workflows.py` to the old id scheme (`git stash`) and re-ran the new test
file - test 1 failed immediately and deterministically with "1932/2000
calls produced a colliding instance_id" (no flakiness caveat needed here,
unlike the save()-race tests - this bug reproduces on every single run,
with no threading involved). `git stash pop` restored the fix; both tests
then passed twice back-to-back. Full `tests/test_*.py` suite (99 files
including the new one) run twice back-to-back - all green both times.
`python3 -m py_compile` clean on `workflows.py`, `main_v2.py`,
`web_server.py`, and `task_executor_v2.py`. Exercised the real CLI
end-to-end in two isolated temp dirs (`workflow start` against the
`bug_fix` template with the mock provider, then `workflow status` on the
returned instance id) - instance ids now come back in the new
`{workflow_id}_{uuid_hex}` format, `workflow status` shows the instance
correctly persisted and retrievable by that id. Restored
`data/agent_states.json`/`data/performance_metrics.json` and removed
every generated `data/budgets.json`/`data/workflows.json` after every run,
per CLAUDE.md.

### Behavior change: id format only (see Fix section) - no decision-logic change

Every instance_id is now a `{workflow_id}_{uuid4_hex}` string instead of
`{workflow_id}_{unix_timestamp}_{id_mod_10000}`. Nothing in this codebase
parses or compares instance_id formats, so this has no behavioral effect
beyond the string's own shape in logs/CLI/dashboard output.

### 📝 Next Steps

- **Closed this session**: `WorkflowTemplate.create_instance()`'s
  instance_id collision bug, flagged by checkpoint 114 - confirmed live
  independently (96.65% collision rate over 2,000 calls) and fixed with
  `uuid.uuid4()`.
- All standing policy-question items from checkpoints 42-114's Next Steps
  (token-cost rate, placeholder department heads, `must_approve_over_100k`,
  `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`,
  `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/
  `timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.
  capabilities`, `core.py`'s `agent_registry`/`skill_registry`,
  `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/
  `list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s
  injection point, `rollover_forfeiture_threshold`'s hardcoded default, the
  three workflow templates' unapprovable `design_lead`/`ceo`/`tech_lead`
  `approval_role`s, `DecisionResult.decision`'s dead `"reject"` branch,
  `web_server.py`'s `_task_summary()` list/detail split, `rank_candidate()`'s
  `workload_factor` ranking-quality note, `departments.py`'s
  `get_staff_count()`/`get_staff_range()` band-mismatch note, the
  negation-handling residual limits, `task_executor_v2.py:570`'s dead
  `quality_score = 0.0` initializer, and checkpoint 109's resurfaced
  `can_execute()` `skill_level < 4` skill-gap-bypass policy question) -
  unchanged, still open. The skill_level gate remains the most actionable
  owner decision pending.

---

# Daily Progress Report - December 1, 2026

## 🐛 CHECKPOINT 114: CHECKPOINT 113'S FLAGGED "LIKELY SIBLING" CONFIRMED LIVE - WORKFLOWENGINE.SAVE() RACES THE SAME WAY, PLUS A SEPARATE, MORE SEVERE INSTANCE_ID COLLISION BUG FOUND WHILE PROVING IT

Session opened on `main` already in sync with `origin/main` at `0902ef8`
(checkpoint 113 plus its research entry) - no detached-HEAD reconciliation
needed this time. Ran the full 97-file suite before starting new work -
all green. Restored the two seed files the run dirtied afterward.

### 🔎 Proven live before touching anything

Picked up the one concrete, actionable item checkpoint 113 left open:
"`workflows.py`'s `WorkflowManager` has the identical unguarded `save()`
shape ... not proven live this session ... A future session's 'prove it
live' starting point: find or build a concurrent caller of
`WorkflowManager`'s mutating methods and repeat this session's repro shape
against it."

First checked whether a concurrent caller already exists in production.
It's subtler than a flat yes/no: `web_server.py`'s `ThreadingHTTPServer`
runs one thread per request and every workflow-mutating route
(`/api/workflow/start|next|complete|approve|retry`) does call into the
single global `workflow_engine` - but every one of those routes is wrapped
in `_run_capturing_stdout()`, which holds a module-level `_write_lock`
across the call. So two mutating requests can never race each other
through the web layer. What that lock does **not** cover: the read-only
routes (`/api/workflows`, and the per-instance status every mutating
handler itself re-fetches *after* releasing `_write_lock`) call
`workflow_engine.get_status()`/`list_instances()` directly, with no lock
at all - a browser's dashboard auto-refresh (`/api/workflows`, which calls
`list_instances()`'s `sorted(self.instances.values(), ...)`) running
concurrently with any write is a real, reachable race the existing
`_write_lock` does nothing for.

Built a direct repro to confirm the underlying class-level defect rather
than relying on that read/write analysis alone (`WorkflowEngine` has no
lock of its own, so it's also unsafe for any caller that doesn't happen to
replicate `web_server.py`'s incidental locking - a future second web
layer, a background worker, direct script/test use): a `WorkflowEngine`
pre-loaded with 50 instances each padded with a 2KB blob (to make each
`save()`'s `json.dump()` slow enough to widen the interleaving window),
then 300 threads each calling `create_instance()` concurrently. Reproduced
**both** of checkpoint 113's failure shapes on this class too, across a
handful of runs:
- `RuntimeError: dictionary changed size during iteration` - `save()`'s
  `for instance_id, instance in self.instances.items()` crashing outright
  because another thread's `create_instance()` inserted into the same
  dict mid-iteration.
- `json.decoder.JSONDecodeError: Extra data` - two threads' `open(path,
  'w')`/`json.dump()` calls interleaving their writes into one corrupt
  file, the identical mechanism checkpoint 113 found in `budgets.py`.

This resolves checkpoint 113's open question: the race **is** reachable,
just not through the exact department-thread-pool shape that made the
other three provable - any concurrent caller of `WorkflowEngine`'s
mutating methods hits it, and the web layer's own unlocked read routes are
one such caller already shipping today.

**Separate finding, not the thing being fixed this session:** while
building the repro above, single-threaded (no concurrency at all) sanity
checks on `create_instance()`'s instance-id generation turned up a second,
unrelated, and considerably more severe defect. `WorkflowTemplate.
create_instance()` generates its id as
`f"{self.workflow_id}_{int(time.time())}_{id(input_data) % 10000}"`. In a
tight loop, `int(time.time())` barely changes and CPython's allocator
reliably reuses the same memory address for same-sized, short-lived dict
objects - so `id(input_data) % 10000` collides constantly, not rarely.
Confirmed live: 2,000 consecutive single-threaded `create_instance({"n":
i})` calls on one template produced **1,932 colliding ids out of 2,000**
(96.6%). A colliding id means `self.instances[instance.instance_id] =
instance` silently overwrites a different, unrelated workflow instance -
real data loss with zero concurrency involved. This is the project's own
signature failure mode (work recorded as something it isn't - here,
"started" wiping out a different, already-in-progress instance under its
own id) and is strictly worse than the race this checkpoint actually
fixes, since it doesn't need threads to happen. **Deliberately not fixed
here** - per CLAUDE.md, a defect found while validating a different,
already-scoped fix gets flagged with full repro evidence for its own
session, not folded into this one's diff and test plan. See Next Steps.

### 🔧 Fix

Added a `threading.RLock()` to `WorkflowEngine`, exactly matching
checkpoint 113's pattern in `budgets.py`/`agent_state.py`/`performance.py`:
every method that mutates `self.instances`/`self.templates` and/or calls
`save()` now holds it for its full body - `save()` itself,
`register_template()`, `create_instance()`, `start_instance()`,
`complete_step()`, `execute_step()`, `approve_step()`,
`retry_blocked_step()`, `get_next_step()`, and `check_complete()`. The
read-only aggregate methods that would otherwise iterate or index into
`self.instances` while a concurrent writer mutates it -
`get_instance()`, `list_instances()`, `get_status()` - are locked too,
closing the exact unprotected-read gap the `web_server.py` analysis above
identified. RLock, not Lock, because `complete_step()` and `approve_step()`
each call `self.check_complete()` - itself locked - while still holding
the lock themselves; `get_next_step()`/`start_instance()` similarly call
`self.save()` from inside their own lock. `load()` stays unlocked, matching
the other three classes: it only ever runs once, synchronously, inside
`__init__()`, before any instance is shared with another thread.

No behavior change to what any operation computes or returns - every
method's inputs, outputs, and business logic are byte-for-byte the same;
only the ordering/atomicity of concurrent access changed, from
"unsynchronized, provably corrupting" to "serialized, provably correct."
Flagged here anyway per CLAUDE.md's "say when behavior changes" rule, same
as checkpoint 113: a workflow-heavy concurrent workload now has its
`save()` calls fully serialized instead of (unsafely) racing, which is
immaterial at this project's real usage scale (a handful of workflow
instances) and would only start to matter at a scale nothing here
approaches today.

### 🧪 Validation

New `tests/test_workflow_concurrent_save_race.py`, 2 tests: (1) 400
threads each calling the real, lock-guarded `start_instance()` on its own
distinct, manually-unique-keyed, 6KB-padded instance at once, asserting
the resulting `data/workflows.json` parses and shows every instance
actually started on disk, matching the in-memory count exactly; (2) 150
pre-started instances, 150 threads each calling `complete_step()` on its
own instance while 10 reader threads hammer `list_instances()`/
`get_status()` concurrently, asserting no exception from either side and
that every completion actually landed on disk. Instance ids are assigned
manually in the test (not through `create_instance()`'s own generator) so
a failure here can only mean the save()-race fix regressed, not the
separate id-collision bug noted above - the test's own docstring says so
explicitly, so a future reader doesn't mistake one bug's evidence for the
other's.

Confirmed the test actually catches the regression: `git stash` (reverting
to pre-fix `workflows.py`) made test 1 fail with the exact corrupted-JSON
symptom (`Extra data: line 4752 column 2`) in 3 of 4 runs - a race
condition's own inherent flakiness, same caveat checkpoint 113's sibling
test carries, and why the padding/thread counts here are sized to make it
fail reliably in practice rather than guaranteed on every single run.
`git stash pop` restored the fix; both tests then passed twice back-to-back
with zero failures and no leftover `data/test_wcsr_*.json`. Full
`tests/test_*.py` suite (98 files including the new one) run twice
back-to-back - all green both times. `python3 -m py_compile` clean on
`workflows.py`, `main_v2.py`, `web_server.py`, `task_executor_v2.py`, and
the new test file. Exercised the real CLI end-to-end in an isolated temp
dir (`workflow start` -> `next` -> `complete` against the `bug_fix`
template with the mock provider) - runs cleanly through the now-locked
engine, `workflow status` shows the completed step with its real
quality/cost. Restored `data/agent_states.json`/`data/performance_metrics.
json` and removed every generated `data/budgets.json`/`data/workflows.json`
after every run, per CLAUDE.md.

### Behavior change: no (concurrency/integrity fix only), named here per CLAUDE.md anyway

Same as checkpoint 113: every method's computed result is unchanged; only
concurrent-access ordering changed, from "unsynchronized, provably
corrupting" to "serialized, provably correct."

### 📝 Next Steps

- **Closed this session**: the last standing "likely sibling" from
  checkpoint 113 - `WorkflowEngine`'s unguarded `save()` - confirmed live
  and fixed with the same RLock pattern as the other three managers.
- **New, not fixed - more severe than what this session fixed, and needs
  its own session**: `WorkflowTemplate.create_instance()`'s instance-id
  scheme (`f"{workflow_id}_{int(time.time())}_{id(input_data) % 10000}"`)
  collides on ~96.6% of calls in a tight loop (2,000/2,000 single-threaded
  calls -> 1,932 collisions, zero concurrency involved) because
  `int(time.time())` is coarse and `id(input_data) % 10000` repeats
  whenever CPython's allocator reuses the same address for same-sized,
  short-lived dicts - which it does, routinely. A colliding id silently
  overwrites a different, unrelated `WorkflowInstance` in `self.instances`,
  losing its state outright - no exception, no error field, nothing in
  `workflow status` to say it happened. Likely low-impact in today's
  actual usage (one `workflow start` CLI invocation at a time, seconds
  apart) but proven live and real; a monotonic counter or `uuid.uuid4()`
  would close it. Not attempted this session - found as a side effect of
  validating a different, already-scoped fix, and CLAUDE.md's "prove the
  defect, then one complete increment" doesn't license folding a second,
  unrelated defect into this one's diff and test plan. Starting point for
  next session: replace the id scheme, then write a regression test that
  asserts N instances created in a tight loop (no sleep) all keep distinct
  ids and none silently overwrites another in `self.instances`.
- All standing policy-question items from checkpoints 42-113's Next Steps
  (token-cost rate, placeholder department heads, `must_approve_over_100k`,
  `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`,
  `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/
  `timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.
  capabilities`, `core.py`'s `agent_registry`/`skill_registry`,
  `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/
  `list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s
  injection point, `rollover_forfeiture_threshold`'s hardcoded default, the
  three workflow templates' unapprovable `design_lead`/`ceo`/`tech_lead`
  `approval_role`s, `DecisionResult.decision`'s dead `"reject"` branch,
  `web_server.py`'s `_task_summary()` list/detail split, `rank_candidate()`'s
  `workload_factor` ranking-quality note, `departments.py`'s
  `get_staff_count()`/`get_staff_range()` band-mismatch note, the
  negation-handling residual limits, `task_executor_v2.py:570`'s dead
  `quality_score = 0.0` initializer, and checkpoint 109's resurfaced
  `can_execute()` `skill_level < 4` skill-gap-bypass policy question) -
  unchanged, still open. The skill_level gate remains the most actionable
  owner decision pending.

---

# Daily Progress Report - November 30, 2026

## 🐛 CHECKPOINT 113: THE "CROSS-DEPARTMENT FILE-WRITE RACE" - NAMED AND LEFT UNPROVEN FOR 12+ CHECKPOINTS - CORRUPTS DATA/*.JSON UNDER REAL CONCURRENT LOAD

Session opened detached from `refs/heads/main` again, six commits ahead of
the locally-cached `main` ref (same recurring container quirk checkpoints
107-112 each hit - a prior session's `git checkout -B main origin/main`
reconciliation apparently doesn't persist across containers). `git fetch
origin main` confirmed `origin/main` was already at `HEAD`'s commit
(`a6e6828`, checkpoint 112) - nothing lost or unpushed. Re-pointed `main` at
`origin/main` and moved on. Ran the full 95-file suite before starting new
work - all green. Restored the two seed files the run dirtied afterward.

### 🔎 Proven live before touching anything

Picked the oldest, most-repeated unproven item in the standing backlog: "the
cross-department file-write race (never proven live)," carried unchanged in
every checkpoint's Next Steps since it was first named (~checkpoint 100-ish,
alongside the `test_concurrent_first_creation.py` flake). Tried the flake
first - stress-ran `test_many_brand_new_departments_created_concurrently_
stay_correct()` 30 times (150 total runs) with GC disabled and heavy padding;
zero failures. That item's underlying race (`get_agent_for_department()`
first-creation) was already fixed by the double-checked-locking patch its
own test file documents - nothing left to chase there today.

The file-write race was different. `BudgetManager.save()`, `AgentRegistry.
save()`, and `PerformanceAnalytics.save()` - the three JSON-persisted
managers `TaskExecutor.execute_parallel()` shares across every
department-head worker thread - each do a plain "read shared in-memory
state -> `open(path, 'w')` -> `json.dump()`" with **no synchronization at
all**. `AgentRegistry` has a lock, but it only guards `register()`'s
check-then-act; `task_executor_v2.py` calls `agent_state_registry.save()`
directly on two other paths (lines 636 and 832, the delegation hand-off and
normal completion paths) with no lock held. `BudgetManager` and
`PerformanceAnalytics` have never had a lock of any kind.

Confirmed live with a direct repro: 200 brand-new departments, each
pre-loaded with 20,000 padding `ExpenseRecord`s (to make each `save()`'s
`json.dump()` slow enough to widen the interleaving window), then 400
threads each committing one real $1.00 expense via `request_expense()`
round-robin across the 200 departments. Reproduced both failure shapes
across a handful of runs:
- **Outright corruption**: `json.decoder.JSONDecodeError: Extra data: line
  185198 column 2` - `data/budgets.json` literally failed to parse back.
  Two threads' `open(path, 'w')` calls (each truncating the same inode,
  each tracking its own independent write offset) had their `write()`
  syscalls genuinely interleave - Python's GIL is released during real
  blocking I/O, which is exactly the window this needs.
- **Silent lost spend, no corruption**: valid JSON, but on-disk total
  `spent` across all departments was `395.0` against a real in-memory total
  of `400.0`, while the on-disk `expense_log` length matched the in-memory
  length exactly (`20400` both). An earlier, less-complete `save()`
  snapshot's write finished landing on disk *after* a later, more-complete
  one finished - last-call-order on the Python side doesn't guarantee
  last-landed-on-disk order once two threads' writes can overlap. A process
  restart after this would silently reload a department as having spent
  less than it actually did - a real budget-enforcement integrity bug, not
  just a crash risk.

This is the exact shape of bug this project's own `AgentRegistry.register()`
lock and `get_agent_for_department()`'s double-checked lock were already
written to prevent (see their comments) - just unguarded at the two other
managers that share the identical "one shared instance, one unsynchronized
full-file-rewrite `save()`, called from parallel department-head threads"
shape. Separately stress-tested whether the simpler in-memory `budget.spent
+= amount` read-modify-write could itself lose an update under the GIL (the
other plausible mechanism): 5 trials of 1,000 same-department concurrent
requests each, GC disabled - zero losses. The provable, reproducible defect
is specifically the unsynchronized `save()` call, not the `+=` itself.

### 🔧 Fix

Added a `threading.RLock()` to all three classes (`BudgetManager`,
`AgentRegistry`, `PerformanceAnalytics`) and put every method that mutates
shared state and/or calls `save()` under it - not just `save()` itself, so
the read-modify-write-then-persist sequences (`request_expense()`,
`reserve_funds()`, `confirm_reservation()`, `cancel_reservation()`,
`allocate()`, `get_budget()`/`_roll_if_due()`'s period-rollover path,
`record_task()`) are also atomic with respect to each other, not just their
file writes. `RLock`, not `Lock`, because `register()` already holds its
lock across an internal `self.save()` call, and `get_budget()`/
`request_expense()` nest the same way here - reentrant locking lets the
outer method hold the lock across its own internal calls without
deadlocking. The read-only aggregate methods that trigger a possible
rollover-and-save as a side effect (`organization_summary()`,
`over_budget_departments()`, `rollover_history()`) are locked too, for the
same reason. `AgentRegistry`'s existing `_register_lock` was renamed `_lock`
and reused for `save()` itself, so the two call sites in
`task_executor_v2.py` that call `save()` directly (outside `register()`) are
now covered without any change needed there.

No behavior change to what any operation computes or returns - every
method's inputs, outputs, and business logic are byte-for-byte the same;
only the ordering/atomicity of concurrent access changed. The cost is
real, flagged here per CLAUDE.md rather than left silent: `save()` calls
across threads are now fully serialized instead of (unsafely) overlapping,
so a save-heavy workload with a very large `expense_log`/`agent_metrics`
will see concurrent completions queue up behind each other's full-file
rewrite instead of racing. For this project's real data sizes (a handful of
departments and tasks) this is immaterial; it would only start to matter if
`expense_log` or `agent_metrics` grew into the tens of thousands of entries
under heavy concurrent load, at which point a real append-only log or a
per-department shard would be the next step - not attempted here, since
nothing in this project's actual usage approaches that scale today.

### 🧪 Validation

New `tests/test_concurrent_save_file_race.py`, 3 tests (one per manager):
many threads committing real state concurrently against a padded
in-memory structure (to keep each `save()` slow enough to exercise real
contention at a size that still finishes in seconds, rather than
re-running the multi-minute repro above), asserting the resulting
`data/*.json` parses and its totals exactly match the real in-memory
totals - not merely "didn't crash." Confirmed the test actually catches the
regression: `git stash` (reverting to pre-fix code) made the first test fail
immediately with a real mismatch (`disk_total=178.0` vs. `mem_total=180.0`,
the same lost-update shape as the hand-run repro); `git stash pop` restored
the fix and all three pass again. Ran the new file twice back-to-back
(idempotent, no leftover `data/test_cbsfr_*.json`). Full `tests/test_*.py`
suite (96 files including the new one) run twice back-to-back - all green
both times. `python3 -m py_compile` clean on `budgets.py`, `agent_state.py`,
`performance.py`, and the new test file. Exercised the real CLI end-to-end
in an isolated temp dir (`submit` + `process` against the mock provider) -
runs cleanly through the now-locked managers. Restored
`data/agent_states.json`/`data/performance_metrics.json` and removed every
generated `data/budgets.json`/`data/workflows.json` after every run, per
CLAUDE.md.

### Behavior change: no (concurrency/integrity fix only), named here per CLAUDE.md anyway

Every method's computed result is unchanged; only concurrent-access
ordering changed, from "unsynchronized, provably corrupting" to
"serialized, provably correct." Flagged under this heading anyway because
it changes the *reliability* of what gets persisted under load, which is
exactly the kind of thing CLAUDE.md's "say when behavior changes" rule
exists to surface even when the happy-path numbers are identical.

### 📝 Next Steps

- **Closed this session**: the cross-department file-write race - the last
  of the three residual limits named together since roughly checkpoint 100
  (`test_concurrent_first_creation.py` threading flake - re-stress-tested
  this session, confirmed already fixed, not reopened; cross-department
  file-write race - fixed above; gemini/groq/nvidia single-shot path - fixed
  at checkpoint 112).
- **Not fixed, flagged as a likely sibling**: `workflows.py`'s
  `WorkflowManager` has the identical unguarded `save()` shape (no lock at
  all, called from `create_instance()`, `complete_step()`, `execute_step()`,
  `approve_step()`, `retry_blocked_step()`, `get_next_step()`,
  `check_complete()` - at least nine call sites). Not proven live this
  session (workflow execution in this codebase is not driven by the same
  parallel-department-thread pool `TaskExecutor.execute_parallel()` uses, so
  the concurrent-access shape that made the other three provable here may or
  may not be reachable the same way) - per CLAUDE.md, flagged rather than
  fixed on suspicion alone. A future session's "prove it live" starting
  point: find or build a concurrent caller of `WorkflowManager`'s mutating
  methods and repeat this session's repro shape against it.
- **Noted, not pursued**: the in-memory `budget.spent += amount`
  read-modify-write race under the GIL remains theoretically possible (CPython
  does not guarantee atomicity across the LOAD/ADD/STORE sequence of an
  attribute `+=`) but was stress-tested (5 x 1,000 concurrent same-department
  requests, GC disabled) with zero reproductions, and is now additionally
  covered by the same lock this checkpoint added around `request_expense()`'s
  whole body anyway - mentioned for completeness, not a residual gap.
- All standing policy-question items from checkpoints 42-112's Next Steps
  (token-cost rate, placeholder department heads, `must_approve_over_100k`,
  `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`,
  `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/
  `timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.
  capabilities`, `core.py`'s `agent_registry`/`skill_registry`,
  `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/
  `list_departments()` (including `static/dashboard.html`'s unescaped
  `d.name` sites, latent but unreachable until `create_department()` gets a
  real caller), the weekly-hours accumulator, `main_v2.run_agent()`'s
  injection point, `rollover_forfeiture_threshold`'s hardcoded default, the
  three workflow templates' unapprovable `design_lead`/`ceo`/`tech_lead`
  `approval_role`s, `DecisionResult.decision`'s dead `"reject"` branch,
  `web_server.py`'s `_task_summary()` list/detail split, `rank_candidate()`'s
  `workload_factor` ranking-quality note, `departments.py`'s
  `get_staff_count()`/`get_staff_range()` band-mismatch note, the
  negation-handling residual limits, `task_executor_v2.py:570`'s dead
  `quality_score = 0.0` initializer, and checkpoint 109's resurfaced
  `can_execute()` `skill_level < 4` skill-gap-bypass policy question) -
  unchanged, still open. The skill_level gate remains the most actionable
  owner decision pending.

---



Session opened detached from `refs/heads/main`, six commits ahead of local
`main` (`c152555`) at `810b461` (checkpoint 111's commit, plus its separately
committed research entry) - `git fetch origin main` showed `origin/main` was
already at `810b461` too, so this was the same recurring shape checkpoints
107-111 each hit (a prior session ending in detached HEAD without
fast-forwarding the branch pointer), not lost or unpushed work. Re-pointed
`main` at `origin/main` (`git checkout -B main origin/main`) and moved on.
Ran the full 94-file suite before starting new work - all green. Restored
the two seed files the run dirtied afterward.

### 🔎 Research pass

Picked rotation slice 6 (security advisories) over slices 4/5 - full
reasoning and findings in `RESEARCH_LOG.md`'s new top entry. Short version:
real, dated 2026 CPython CVEs exist in the `http.server`/`http.client`/
`wsgiref` family (header/CRLF injection), but `web_server.py`'s own
`send_header()` calls never pass a request-derived value - confirmed by
reading every call site - so none of the three CVEs found have a reachable
entry point here. No code change; findings recorded so the next slice-6
check starts from here instead of re-walking the same advisories.

### 🐛 Proven live before touching anything

Checked this checkpoint's build candidate against the standing backlog's
most concrete item: `DAILY_ROUTINE_PROMPT.md`'s own step 3A ("scoped to
today's task... check how it is actually done") plus the residual limit
named in prior checkpoints' Next Steps - "the gemini/groq/nvidia single-shot
path's empty-string passthrough" - never actually chased until now.

Read `task_executor_v2.py`'s `_run_locked()` end to end. The tool-calling
branch (reached when `self.llm.supports_tools()` is true - mock/anthropic/
openai) was already fixed to handle `run.final_content` being legitimately
empty on a real completed run: `if run.final_content: ... elif
run.completed(): analysis = "(none: ...)" ... else: ...` (see that block's
own comment). A few lines below it, the non-tool-calling branch (gemini/
groq/nvidia - reached when `supports_tools()` is false) still had:

```python
result = self.llm.generate(prompt, task_type=self.department)
analysis = result.get("content", analysis)   # the bug
...
quality_score = 4.0                           # hardcoded regardless
```

`result.get("content", analysis)` looks like a safe fallback to the mock
placeholder analysis set earlier in the method, but every real `generate()`
return - mock included - always carries a `"content"` key, so that default
can never actually fire; it is dead code. A provider that returns
successfully (no exception - safety filtering, an empty completion body,
anything that isn't an outright API failure) with `content: ""` silently
became `analysis = ""` verbatim, with `quality_score` hardcoded to `4.0` two
lines later regardless of whether any real content existed.

Confirmed live with a duck-typed stand-in provider (`supports_tools()` ->
`False`, `generate()` -> `{"content": "", "provider": "gemini", ...}`, no
exception raised - the same pattern `tests/test_llm_exception_escalates.py`
already uses to exercise this method without real API keys/packages, which
this environment has neither of):

```
PRE-FIX:  status=completed  approved=True   quality_score=4.0  analysis=''
POST-FIX: status=escalated  approved=False  quality_score=1.0
          analysis='Escalated, not executed: the provider returned no
                    content for this call. Partial output: (none: the
                    provider returned no content for this call)'
```

A blank, unreviewable answer was being reported as the agent's best
possible output and approved - the exact signature bug this project has
closed four times before (checkpoints 27, 28, 34, 36: unfinished work
recorded as done), now found in the one remaining branch of this method
that hadn't been checked for it.

### 🔧 Fix

`task_executor_v2.py`'s non-tool-calling branch now checks `result.get
("content")` for real presence/non-emptiness, mirroring the tool-calling
branch's own already-fixed pattern: non-empty content -> `analysis =
content`, `quality_score = 4.0` (unchanged happy path). Empty/`None` content
-> an honest `"(none: the provider returned no content for this call)"`
message and `incomplete_reason` set, which routes through the method's
existing escalation path (same `if incomplete_reason:` branch checkpoints
27/28/34/36 all rely on) - `status="escalated"`, `approved=False`,
`quality_score=1.0`. Tokens/provider/budget bookkeeping (lines just below,
already unconditional) is untouched: the attempt still really consumed
tokens and staff time and is still charged for both, same "attempt really
happened" accounting the exception branch above it already uses.

### 🧪 Validation

New `tests/test_single_shot_empty_content_escalates.py`, 3 tests: (1) empty-
string content escalates, with `quality_score < 3.0`, the mock placeholder
text never appearing, `error_rate == 1.0`, workload released, and the labor
budget still charged for the real attempt; (2) a provider returning no
`"content"` key at all (so `.get("content")` is `None`) escalates the same
way - covers both ways a provider can produce "nothing" rather than assuming
only the empty-string shape; (3) a regression guard confirming real,
non-empty content still completes exactly as before (`status="completed"`,
`quality_score=4.0`, the real text, `error_rate == 0.0`). Ran the file twice
back-to-back - byte-identical output both runs (state reset explicitly in
`_agent()`, same pattern as `test_llm_exception_escalates.py`). Full
`tests/test_*.py` suite (95 files) - all green. `python3 -m py_compile
task_executor_v2.py` clean. Exercised the real CLI end-to-end in an isolated
temp dir (`submit` + `process` against the mock provider, which is tool-
capable and so takes the already-correct branch) to confirm the ordinary
path still runs cleanly through the real pipeline; the changed branch itself
is only reachable with a non-tool-capable provider (gemini/groq/nvidia),
none of which are installed in this environment, so the duck-typed-provider
unit tests above are the only way to exercise it here - same constraint
`test_llm_exception_escalates.py` already documented and worked around.
Restored `data/agent_states.json`/`data/performance_metrics.json` and
removed every generated `data/budgets.json`/`data/workflows.json`/
`data/test_*.json` after every run, per `CLAUDE.md`.

### Behavior change: yes, named here per CLAUDE.md

Scoped to the three providers that don't support tool-calling (gemini,
groq, nvidia) - currently unreachable in this environment (no API keys, no
`requests`/`google.generativeai` installed) but live code that will run the
moment any of those are configured. A real call to one of those providers
that returns successfully but with empty/no content now reports
`status="escalated"`, `approved=False`, `quality_score=1.0` instead of
`status="completed"`, `approved=True`, `quality_score=4.0`. Budget/workload/
metrics bookkeeping is unchanged; only the status/approval/quality/analysis
fields differ, and only on the empty-content case - a provider that returns
real content is unaffected.

### 📝 Next Steps

- All standing policy-question items (token-cost rate, placeholder
  department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s
  task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero
  subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/
  `retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s
  `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`,
  `departments.py`'s `create_department()`/`list_departments()`, the
  weekly-hours accumulator, `main_v2.run_agent()`'s injection point,
  `rollover_forfeiture_threshold`'s hardcoded default, the three workflow
  templates' unapprovable `design_lead`/`ceo`/`tech_lead` `approval_role`s,
  `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s
  `_task_summary()` list/detail split, `rank_candidate()`'s
  `workload_factor` ranking-quality note, `departments.py`'s
  `get_staff_count()`/`get_staff_range()` band-mismatch note, the
  negation-handling residual limits, the
  `tests/test_concurrent_first_creation.py` threading flake, the
  cross-department file-write race, checkpoint 107's
  multi-department-tie-breaking observation, `task_executor_v2.py:570`'s
  dead `quality_score = 0.0` initializer, and checkpoint 109's resurfaced
  `can_execute()` `skill_level < 4` skill-gap-bypass policy question) -
  unchanged, still open. The skill_level gate remains the most actionable
  owner decision pending.
- **Closed this session**: the gemini/groq/nvidia single-shot path's
  empty-string/no-content passthrough - see above. This was the last of the
  three residual limits named together in past checkpoints' Next Steps
  (`gemini/groq/nvidia single-shot path's empty-string passthrough`); the
  other two (threading flake, cross-department file-write race) remain open.
- `static/dashboard.html` got a dedicated, full top-to-bottom read this
  session (not just a fork pass among several modules) looking for the same
  bug families checkpoints 109-111 found there. One inconsistency surfaced -
  `dept-grid`'s two `d.name` sites (the department card heading and the
  `<select>` options) render unescaped, while every other dynamic field in
  this file is escaped, including the file's own stated "every dynamic
  field gets escaped" rule (see the `expense_breakdown` comment). **Not
  fixed**: confirmed via `departments.py`/`web_server.py` that
  `get_departments()` only ever reads department names from `config.json`,
  and `create_department()` has no caller anywhere in this codebase (it's
  the standing dead-code question already in Next Steps) - there is no
  reachable path today for user- or task-supplied text to reach `d.name`,
  so this is a latent inconsistency, not a demonstrable live defect, per
  CLAUDE.md's "do not fix what you have not demonstrated." Worth revisiting
  if `create_department()` is ever wired to a reachable caller - at that
  point `d.name` must be escaped before it is, not after.
- No new non-policy, self-contained gap beyond the items above was spotted
  and deliberately left this session.

---

# Daily Progress Report - November 28, 2026

## 🐛 CHECKPOINT 111: THE DASHBOARD'S OWN TOKENS-USED/QUALITY-SCORE LINES HAD THE SAME TRUTHY-ZERO BUG CHECKPOINTS 104/106 ALREADY FIXED AT TWO OTHER SITES, UNSWEPT TO THE BROWSER

Session opened on local `main` already in sync with `origin/main` at checkpoint 110's `08c938c` - `git fetch origin main` confirmed no divergence before touching anything (local had drifted into a detached-HEAD state from a prior session that never fast-forwarded the branch pointer; re-pointed `main` at `origin/main` and moved on, same recurring shape checkpoints 107-110 each hit). Ran the full 93-file suite before starting new work - all green. Restored the two seed files the run dirtied afterward.

### 🔎 Research pass (ecosystem slice, run in parallel with the defect hunt below)

Picked the two explicit "Open watch items" named in the 2026-09-11 baseline sweep - promptfoo's license post-acquisition, and OTel GenAI semconv reaching 1.0 - rather than re-surveying slices 4-6 (durable execution/observability/security advisories) wholesale; those two are concrete, dated flags meant to be revisited, and slice 1 was already re-checked yesterday (checkpoint 110's research pass). Findings (full detail in RESEARCH_LOG.md's new top entry, committed separately this session since it was ready well before the build task below): **promptfoo** - OpenAI's March 2026 acquisition comes with an explicit commitment (from both companies) to keep the project open source; watch item closed, no license risk materialized. **OTel GenAI semconv** - still "Development" status on every `gen_ai.*` attribute/span/metric/event as of the newest sources found, no 1.0 timeline; nothing changed, watch item stays open. Noted for tomorrow: slices 4-6 are now the least-recently-checked rotation slots, having had no dedicated re-check since the baseline.

### 🔎 Defect hunt

A background research fork surveyed every module (the standard list, `static/dashboard.html`'s JS included) against the full backlog of already-known/already-fixed items, explicitly excluding everything already named in checkpoints 42-110's Next Steps and the two dashboard.html color-polarity fixes (109, 110), looking for an unexamined sibling of this repo's established bug families - especially the "truthy check on a number that can legitimately be a real zero" family (checkpoints 100, 104, 105, 106).

It found one: `static/dashboard.html`'s own `renderTaskDetail()` (the task detail panel, lines ~462-471 pre-fix) and `loadWorkflows()`'s per-step line builder (lines ~716-720 pre-fix) guard `tokens_used`/`quality_score` with `if (result.tokens_used)` / `if (result.quality_score)` - a truthy check, not a presence check. Checkpoint 104 fixed this exact bug in `web_server._task_summary()`; checkpoint 106 fixed the identical pair of guards in `main_v2.py`'s `show_task()`/`workflow_status()`, explicitly calling out that it was sweeping checkpoint 104's fix to two more sites reading the same result-dict shape. Neither of those checkpoints touched `dashboard.html`, which reads that exact same shape straight off `/api/tasks/<id>` and `/api/workflows` in the browser - the backend fix means the JSON payload has always carried the real `tokens_used: 0` correctly since checkpoint 104/106; it was the dashboard's own rendering JS that never got the memo.

### 🔎 Proven live before touching anything

Verified independently, not just taken on the fork's word. Confirmed by grep that `DepartmentHeadAgent` has exactly one production construction site (`task_executor_v2.py:965`, inside `TaskExecutor`), and both of `TaskExecutor`'s own construction sites (`main_v2.py`'s `process_tasks()`/`run_agent()`) always pass a real `LLMProvider()` instance - so `self.llm` is never falsy in production, and the dead `quality_score = 0.0` initializer at `task_executor_v2.py:570` never survives to a real result. Ran the real executor through the exact exploding-provider repro checkpoint 106 used:

```
status        : escalated
tokens_used    : 0        (present, genuinely computed - the except-branch
                            never advances tokens_used past its 0 initializer)
token_cost     : 0.0      (present)
quality_score  : 2.0      (present, nonzero - never 0 on any reachable path)
```

Extracted the real `renderTaskDetail()`/`loadWorkflows()` source from `dashboard.html` and ran it under `node` against that real result, same method checkpoints 109/110 used:

```
PRE-FIX:  extra = ['<dt>Quality Score</dt><dd>2</dd>']
          (Tokens Used line - cost and any [NOT CHARGED] note included -
           missing entirely, despite tokens_used=0 being present and real)
POST-FIX: extra = ['<dt>Tokens Used</dt><dd>0 ($0.00000)</dd>',
                    '<dt>Quality Score</dt><dd>2</dd>']
```

Same confirmed for the workflow step-line site: pre-fix a step result shaped `{summary, tokens_used: 0, token_cost: 0.0, quality_score: 2.0}` rendered only `"... (quality 2)"`, silently dropping the `($0.00000)` cost half.

### 🔧 Fix

**`static/dashboard.html`**: both guards, at both sites, switched from truthy checks to presence checks (`"tokens_used" in result`, `"quality_score" in result`), matching the exact pattern already shipped at `main_v2.py`'s two sites. A comment at the task-detail site records the bug, the precedent (checkpoints 104/106), and an honest caveat: `tokens_used` is the half of this fix proven live; `quality_score`'s guard is switched for consistency with that precedent even though no reachable path leaves it at a falsy 0 today (confirmed above). No backend file changed - `/api/tasks/<id>` and `/api/workflows` already serve the correct real-zero JSON since checkpoints 104/106; this was purely the browser's own rendering logic.

### 🧪 Validation

New `tests/test_dashboard_token_cost_presence.py`, 5 tests: (1)/(2) structural/regex pins on the real source confirming both sites use presence checks, with explicit regression guards against the original truthy forms reappearing; (3)/(4) a pure-Python mirror of each fixed block, proving a never-attempted task still shows neither line while a real-$0-but-attempted task now shows both (the never-vs-real distinction checkpoints 104/106 each pinned the same way); (5) drives the real `DepartmentHeadAgent` through the exploding-provider path (no hand-built dict) to confirm the live shape matches what (3) assumes, then feeds that real result through the mirror. Ran the new file twice back-to-back - byte-identical output both runs. Full `tests/test_*.py` suite (94 files) - all green. `python3 -m py_compile` clean on the new test file (the dashboard change is JS inside `.html`, validated via the live `node` repro above, not a `py_compile` target). Also started the real `web_server.py` against the repo's actual `data/` (GET-only - `/`, `/api/status`, `/api/tasks` - no mutation), loaded the dashboard in a headless Chromium (Playwright), and confirmed zero console/page errors on load. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json`/`data/test_*.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

Purely visual, scoped to two places: the task detail panel's "Tokens Used" row, and a workflow step's inline cost suffix. An attempted task/step whose real token cost was genuinely $0.00 (the provider-exception path) now shows "Tokens Used: 0 ($0.00000)" (and the `[NOT CHARGED: ...]` note, if applicable) instead of showing nothing at all for that row - making it visually indistinguishable, for the first time, from a task/step that was escalated before any attempt was made. No API payload, no backend computation, and no other dashboard field changes.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-110's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the three workflow templates' unapprovable `design_lead`/`ceo`/`tech_lead` `approval_role`s, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split, `rank_candidate()`'s `workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, the negation-handling residual limits, the `tests/test_concurrent_first_creation.py` threading flake, the cross-department file-write race, the gemini/groq/nvidia single-shot path's empty-string passthrough, checkpoint 107's multi-department-tie-breaking observation, and checkpoint 109's resurfaced `can_execute()` `skill_level < 4` skill-gap-bypass policy question) - unchanged, still open. The skill_level gate remains the most actionable owner decision pending.
- **New, named but not chased this session**: `task_executor_v2.py:570`'s `quality_score = 0.0` initializer is genuinely dead in production (confirmed above - `self.llm` is never falsy at either construction site) but would silently become live again if a future caller ever constructed `DepartmentHeadAgent`/`TaskExecutor` with `llm_provider=None` (both default to `None` in their signatures). Not fixed here since nothing live demonstrates it and it isn't this checkpoint's bug - worth a defensive test or an explicit guard if that constructor default is ever actually exercised for something other than a unit test.
- **Closed this session**: the dashboard's own truthy-vs-presence bug on `tokens_used`/`quality_score`, at both the task detail panel and the workflow step line - see above.
- `static/dashboard.html` has now had three consecutive checkpoints (109, 110, 111) all finding bugs unswept from a fix made elsewhere first. Still worth the dedicated full fresh sweep named in checkpoint 110's Next Steps - this session's fork covered it as one pass among several modules, not a line-by-line audit of the whole file in isolation.
- No new non-policy, self-contained gap beyond the items above was spotted and deliberately left this session.

---

# Daily Progress Report - November 27, 2026

## 🐛 CHECKPOINT 110: THE WORKFLOW PROGRESS BAR REUSED THE SAME "HIGH = BAD" COLOR SCALE CHECKPOINT 109 JUST FIXED FOR TRUST - AT A SITE THAT TURNED OUT TO NEED A THIRD POLARITY, NOT THE SAME FIX

Session opened with local `main` detached one commit behind `origin/main` (same reconciliation shape as checkpoints 107-109: local `main` was still at checkpoint 106's `c152555`, but checkpoints 107-109 were already on GitHub). `git fetch origin main` then `git checkout -B main origin/main` moved local `main` to `30874d2` with no divergence - confirmed via `git log --oneline origin/main..HEAD` returning nothing before touching anything. Ran the full 92-file suite before starting new work - all green. Restored the two seed files the run dirtied afterward.

### 🔎 Research pass

Two tracks, per `DAILY_ROUTINE_PROMPT.md`'s step 3: the rotating ecosystem-landscape slice (RESEARCH_LOG.md), and a defect hunt (a background research fork), run in parallel.

**Ecosystem slice (RESEARCH_LOG.md):** re-checked the 2026-09-11 "Slice 1: model/provider landscape" open risk rather than rotating to a never-checked slice - it was the only entry ever flagged as an actual risk (not "nothing changed"), and 2.5 months of daily checkpoints (97-109) had passed without anyone revisiting it. Result: the Anthropic half is now closed. `platform.claude.com/docs/en/about-claude/model-deprecations` - unreachable in no prior session's attempt, reachable this time - gives a dated, authoritative table showing both exact IDs `llm_provider.py` hardcodes, `claude-sonnet-5` and `claude-opus-5`, as **Active** with no retirement sooner than mid/late 2027. The OpenAI half stays open and still blocked (`developers.openai.com` and `help.openai.com` both `ENOTFOUND` from this environment); per the research log's own confidence rule, aggregator-summary disagreement was not upgraded to a verified finding. Full writeup, including why no code follows from either finding (the provider-call code paths are unreachable in this deployment regardless - `anthropic`/`openai`/`requests` are not installed, confirmed live), is in RESEARCH_LOG.md's new top entry.

**Defect hunt:** a background research fork surveyed every module (the standard list: `agent_decisions.py`, `agent_state.py`, `agent_loop.py`, `budgets.py`, `core.py`, `departments.py`, `performance.py`, `strategy.py`, `task_executor_v2.py`, `tools.py`, `visualization.py`, `web_server.py`, `workflows.py`, `main_v2.py`, `static/dashboard.html`) against checkpoints 1-109 and all standing policy notes, with the `llm_provider.py` call paths explicitly ruled out as unreachable territory. It converged on `static/dashboard.html`'s workflow-card "Progress" bar - a second `bar()`/`pctClass()` call site with the same backwards-polarity shape checkpoint 109 just fixed for `trust_score`, which checkpoint 109 itself had listed as one of the "four pre-existing callers" it assumed were correctly using the original "high = bad" scale, without checking that assumption.

### 🐛 Proven live before touching anything

Verified the fork's finding independently. `workflows.py`'s `WorkflowInstance.get_progress()` (line 128) is explicitly documented as "completion percentage (0-1)" - `completed / total` steps. `static/dashboard.html` line 715 called `bar("Progress", w.progress, ...)` with no 4th argument, so `pctClass`'s `highIsGood` was `undefined` → the same "high = bad" polarity budget/capacity/spend-share use. Traced the full chain confirming `w.progress` really is this value with no inversion anywhere in between: `get_progress()` → `get_status()`'s `"progress"` key (`workflows.py:710`) → `build_workflows_payload()`/`/api/workflows` (`web_server.py`) → `loadWorkflows()`'s `w.progress` (`dashboard.html`).

Extracted the real `pctClass()`/`bar()` source and ran it under `node` against the real function bodies, same method checkpoint 109 used:

```
progress=1.00 (workflow fully complete)  -> bar-fill class = "bad"
progress=0.95 (nearly done)              -> bar-fill class = "bad"
progress=0.50                            -> bar-fill class = "(none/neutral)"
progress=0.10 (just started)             -> bar-fill class = "(none/neutral)"
progress=0.00 (brand new)                -> bar-fill class = "(none/neutral)"
```

Confirmed the visible contradiction this produces: `static/dashboard.html`'s CSS gives `.badge.completed` the color `var(--good)` (green). A workflow that just finished shows its own status badge in green while its Progress bar, on the same card, renders in alarm red at the same moment - the dashboard disagreeing with itself about whether finishing is good.

**Checked the obvious fix before shipping it, and rejected it.** The mechanical move - add `highIsGood=true` to the call, identical to checkpoint 109's own fix - was tried live first:

```
progress=1.00 -> ""      (fixed - no longer alarms on completion)
progress=0.00 -> "bad"   (newly broken - a workflow that JUST STARTED now alarms)
```

Unlike `trust_score` (checkpoint 109: 0.5 is a genuine neutral midpoint default, and low trust genuinely reflects accumulated failure - both ends of the flipped scale are meaningful) or budget/capacity (approaching the limit is genuinely risky), workflow progress has no "risky end" at either extreme: 0% is simply early, not a problem, and `.badge.in_progress` is a neutral blue, not a warning - so a mechanical flip would have fixed the 95-100% false alarm by introducing a new one at 0-10%, not removed the bug.

Ruled out as already covered: every bug fixed in checkpoints 1-109, including checkpoint 109 itself (which touched `pctClass`/`bar` but explicitly treated "workflow progress" as one of the unchanged, presumptively-correct callers - a `DAILY_PROGRESS.md` grep for `"Progress"` bar discussion confirms no checkpoint ever examined this call site's color semantics before now). Not a policy/threshold question - there's no judgment call here, `get_progress()`'s own docstring settles which direction is "good," and the fix doesn't touch any threshold.

### 🔧 Fix

**`static/dashboard.html`**: `pctClass(pct, highIsGood)` gains a third mode. `highIsGood === null` short-circuits before the danger computation and returns `""` unconditionally - opting a caller out of the danger scale entirely, rather than flipping which end counts as danger. `bar()`'s signature and body are unchanged (it already threads `highIsGood` through to `pctClass` without inspecting it). Only the workflow card's Progress call site now passes `null` as its 4th argument; every other caller (budget, capacity, spend-by-category share - no 4th argument - and the collaboration panel's trust bar - `highIsGood=true`) is byte-for-byte unchanged. A comment at both the `pctClass` definition and the Progress call site records the bug, the rejected mechanical-flip fix, and why.

### 🧪 Validation

Re-ran the same `node` repro against the fixed source across the full 0-1 range (0.00/0.10/0.25/0.50/0.70/0.90/0.95/1.00): every value now renders `""` for Progress. Confirmed the collaboration panel's trust bar (`highIsGood=true`) and the three untouched utilization-style bars (no 4th argument) still produce their exact pre-this-checkpoint classes.

New file `tests/test_progress_bar_no_danger_coloring.py`, four tests, following the same source-pinning convention `test_trust_bar_color_polarity.py` established (this suite doesn't shell out to a JS engine, so assertions are structural/regex against the real file plus a pure-Python mirror of the pinned formula for boundary values):

1. `pctClass`'s `highIsGood === null` check comes *before* the danger computation (not an after-the-fact override) and returns `""` unconditionally.
2. The Progress call site passes exactly `null` - with explicit regression guards against regressing to either the original no-4th-argument bug or the rejected `true` fix.
3. The pure-Python mirror returns `""` for `highIsGood=None` across eight boundary values spanning 0.00-1.00, plus two named sanity checks: the original bug (`1.00, high_is_good=False` → `"bad"`) and the rejected fix's would-be regression (`0.00, high_is_good=True` → `"bad"`) are both still reproducible in the mirror, proving the test would have caught either mistake.
4. `trust_score` (checkpoint 109) and the utilization-style formula path are unaffected by the new `null` branch.

Also updated `tests/test_trust_bar_color_polarity.py::test_pre_existing_bar_callers_are_unchanged`: it previously pinned the Progress bar's *old* 3-argument call as one of the "unchanged" callers, which this checkpoint's fix necessarily changes. Dropped Progress from that list (budget/capacity/spend-share remain pinned there) and added a note pointing to this checkpoint for why, rather than silently deleting the historical context checkpoint 109 recorded.

Ran both new/changed test files individually (all green) and twice back-to-back for idempotency (byte-identical output both runs). Ran the full `tests/test_*.py` suite (93 files) - all green. `python3 -m py_compile` clean on both test files (the dashboard change is JS inside an `.html` file, not standalone Python, so it isn't a `py_compile` target - validated via the live `node` repro instead, same as checkpoint 109). `import` of all 15 source modules clean, unaffected since no `.py` source file changed. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json`/`data/test_*.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

Purely visual, scoped to the dashboard's workflow cards' Progress bar. A workflow's progress bar no longer takes the red/orange "danger" fill color at any completion level - it always renders in the neutral/informational color, regardless of how far along the workflow is. No backend computation, no API payload (`get_progress()`/`get_status()`/`/api/workflows` are all untouched), and no other bar's color changes.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-109's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the three workflow templates' unapprovable `design_lead`/`ceo`/`tech_lead` `approval_role`s, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split, `rank_candidate()`'s `workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, the negation-handling residual limits, the `tests/test_concurrent_first_creation.py` threading flake, the cross-department file-write race, the gemini/groq/nvidia single-shot path's empty-string passthrough, checkpoint 107's multi-department-tie-breaking observation, and checkpoint 109's resurfaced `can_execute()` `skill_level < 4` skill-gap-bypass policy question) - unchanged, still open. The skill_level gate remains the most actionable owner decision pending.
- **New standing risk, tracked rather than forgotten**: the 2026-09-11 research log's OpenAI model-list risk is still open (unverifiable from this environment - `developers.openai.com`/`help.openai.com` both unreachable) and its three build candidates (verify/update the model IDs, make the silent mock-fallback distinguishable in `generate()`'s return value, source model IDs from `config.json`) are still open - the Anthropic half of the original risk is now closed, see RESEARCH_LOG.md.
- **Closed this session**: `static/dashboard.html`'s workflow Progress bar coloring a just-finished workflow in alarm red next to its own green "completed" badge - fixed with a third `highIsGood` mode rather than the naive polarity flip, which was checked live and found to trade one false alarm for another (see above).
- `static/dashboard.html` has now had two consecutive checkpoints (109, 110) both in `pctClass`/`bar()` callers - worth a dedicated close pass over the rest of the file's JS (it still has no Python test coverage of its own logic, only of its wiring to real API fields) before assuming it's exhausted; today's session did not do a full fresh sweep of the whole file, only followed up on the specific bug family the fork flagged.
- No new non-policy, self-contained gap beyond the items above was spotted and deliberately left this session.

---

# Daily Progress Report - November 26, 2026

## 🐛 CHECKPOINT 109: THE COLLABORATION PANEL'S TRUST BAR REUSED A "HIGH = BAD" COLOR SCALE FOR A "HIGH = GOOD" METRIC

Session opened with local `main` detached one commit behind `origin/main` (local was still at checkpoint 106's `c152555`; checkpoints 107 and 108 existed as commits but the local branch pointer had never been fast-forwarded past them, and the local remote-tracking ref for `origin/main` was itself stale at `c152555` until `git fetch origin main` ran - the same shape prior sessions have hit, confirmed this time with an explicit fetch before touching anything). `git merge --ff-only origin/main` moved local `main` to `3c91865` with no divergence. Ran the full 91-file suite before starting new work - all green. Restored the two seed files the run dirtied.

### 🔎 Research pass

A background research fork spent its full budget surveying every non-dashboard module (`agent_decisions.py`, `agent_state.py`, `agent_loop.py`, `budgets.py`, `core.py`, `departments.py`, `llm_provider.py`, `main_v2.py`, `performance.py`, `strategy.py`, `task_executor_v2.py`, `tools.py`, `visualization.py`, `web_server.py`, `workflows.py`) for a fresh, non-policy correctness defect, with every bug fixed in checkpoints 1-108 and every standing policy item excluded. It came back with **no qualifying candidate** - five were investigated and individually rejected (already covered: `performance.py`'s overlapping-window dilution, checkpoint 94; not reachable: a `task_executor_v2._dispatch_delegation` path that can't actually occur given real caller behavior; not a bug: `BudgetManager.reserve_funds`/`confirm_reservation`'s check-then-act race, serialized by every real caller; a threshold/policy call: `requires_approval()`'s `> 16` boundary; a resurfaced-but-not-fixed observation: `can_execute()`'s `skill_level < 4` gate lets skill-level-4+ department heads bypass the skill-gap check entirely, flagged live once in this repo's history but never carried into the tracked Next Steps - recorded below as a policy question, not fixed here). It explicitly suggested extending the search into `static/dashboard.html`'s JS, which it had only partially audited and which has no Python test coverage of its own logic (only of its wiring to real API fields).

Followed that suggestion and read the full file. `function pctClass(pct)` (and `bar()`, which calls it) colors a bar red ("bad") at `pct >= 0.9` and orange ("warn") at `>= 0.7`, on the assumption baked into every one of its four existing callers (budget utilization, capacity utilization, spend-by-category share, workflow progress) that a *higher* pct is *worse*. The "Agent Trust & Collaboration" panel (added when `get_collaboration_summary()` shipped) passes `rel.trust_score` straight into the same `bar()` with no adjustment - but `agent_state.py`'s `RelationshipScore.trust_score` (0-1 scale, default 0.5) is the opposite polarity: `update_trust_with_agent()` moves it *toward* 1.0 on a real successful delegation and *toward* 0.0 on a real failed one, so higher is *better*, not worse.

### 🐛 Proven live before touching anything

Extracted `pctClass()`/`bar()` verbatim from `static/dashboard.html` and ran them under `node` (no mocking, the real function bodies) against representative `RelationshipScore`-shaped data:

```
trust_score=1.00  ->  bar-fill class = "bad"               (10 real, successful collaborations)
trust_score=0.50  ->  bar-fill class = "(none/default-blue)" (brand-new relationship, untouched default)
trust_score=0.05  ->  bar-fill class = "(none/default-blue)" (a real failed delegation drove trust nearly to zero)
```

Backwards in both directions: the single most-trusted relationship in the whole system renders identically to a department at 100% of its budget - the dashboard's most alarming visual state - while a relationship trust has nearly collapsed renders exactly like a healthy, under-70%-utilized budget bar. A viewer scanning the panel for a relationship that needs attention would be drawn to the wrong one and reassured by the other.

Ruled out as already covered: grepped `DAILY_PROGRESS.md` for `pctClass`/`trust_score`/`collaboration` - the checkpoint that added the panel (`$("#collaboration-list").innerHTML = collaboration.map(rel => bar(...))`) never discusses bar color semantics at all, only that the panel renders and escapes its fields; no later checkpoint touches it either. Not a rehash of any checkpoint 1-108 bug (all backend-logic bugs - naive substring/negation/dropped-value/stale-state shapes) or any listed policy question.

### 🔧 Fix

**`static/dashboard.html`**: `pctClass(pct, highIsGood)` and `bar(label, pct, right, highIsGood)` gain an optional 4th parameter. When truthy, the color-determining "danger" value is computed as `1 - pct` instead of `pct`, so the *low* end of the scale is what crosses the bad/warn thresholds - the bar's rendered width is untouched either way, only its color. Only the collaboration panel's call site (`rel.trust_score`) now passes `highIsGood = true`; the four pre-existing callers (budget, capacity, spend-by-category share, workflow progress) still call with exactly 3 arguments, so `highIsGood` is `undefined` there and their behavior is byte-for-byte unchanged. Re-ran the same node repro against the fixed source: `trust_score=1.00 -> "(none/neutral)"`, `trust_score=0.50 -> "(none/neutral)"`, `trust_score=0.05 -> "bad"`; confirmed the four unchanged callers still produce their pre-fix classes (`utilization_pct=0.95 -> "bad"`, `utilization_pct=0.10 -> "(none/neutral)"`).

### 🧪 Validation

New file `tests/test_trust_bar_color_polarity.py`, four tests. This repo's test suite doesn't shell out to a JS engine (that would add a non-stdlib runtime dependency to "zero third-party dependencies, standard library only, everywhere"), so - consistent with how every other `dashboard.html` checkpoint has validated frontend-only fixes - this pins the real page source via regex/substring assertions rather than executing it in the suite itself; the live node proof above was run separately, outside the shipped tests, to actually demonstrate the behavior change.

1. `pctClass`/`bar`'s exact new signatures and the `danger = highIsGood ? 1 - pct : pct` line are present in the real file.
2. The collaboration panel's call site passes a truthy `highIsGood` as its 4th argument.
3. Regression guard: the four pre-existing call sites (budget, capacity, spend-by-category share, workflow progress) are matched verbatim and still take exactly 3 arguments - confirming the fix didn't silently touch any of them.
4. A pure-Python mirror of the exact formula pinned in test 1 is exercised against the same boundary values the live node repro used (1.00/0.50/0.05/0.25 for trust, 0.95/0.10 for the unchanged utilization callers), proving the fix flips polarity only where intended.

Ran the new file individually (all four green) and twice back-to-back for idempotency (byte-identical output both runs). Ran the full `tests/test_*.py` suite (92 files including this new one) - all green. `python3 -m py_compile` clean on every tracked `.py` file including the new test; `import` of all 15 source modules clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json`/`data/test_*.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

Purely visual, scoped to the dashboard's "Agent Trust & Collaboration" panel: a relationship's trust bar now colors red/orange based on how *low* its trust is, not how high. No backend computation, no API payload, and no other panel's bar color changes - the fix is additive (`highIsGood` is `undefined`, i.e. falsy, for every pre-existing caller).

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-108's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the three workflow templates' unapprovable `design_lead`/`ceo`/`tech_lead` `approval_role`s, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split, `rank_candidate()`'s `workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, the negation-handling residual limits, the `tests/test_concurrent_first_creation.py` threading flake, the cross-department file-write race (never proven live), the gemini/groq/nvidia single-shot path's empty-string passthrough, and checkpoint 107's own multi-department-tie-breaking observation) - unchanged, still open.
- **Resurfaced this session, not fixed**: `agent_decisions.py`'s `can_execute()` only runs its skill-gap check when `agent.skill_level < 4` - every department head with skill level 4 or 5 (4 of this repo's 5 original heads) bypasses the check entirely regardless of actual expertise mismatch. This was flagged live once, in the checkpoint that introduced the skill-gap check itself, but never carried forward into later checkpoints' tracked Next Steps and had quietly dropped off the backlog. Whether this is deliberate ("senior agents are trusted to self-assess") or a gap is a design/policy call for the owner, not something to unilaterally change inside a refactor - added here so it isn't lost again.
- **Closed this session**: `static/dashboard.html`'s Agent Trust & Collaboration panel coloring a maximally-trusted relationship the same alarm red as a maxed-out budget, and a nearly-abandoned one with no warning at all - fixed (see above).
- No new non-policy, self-contained gap beyond the items above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-109 each did (today's research fork found none in the backend modules - today's bug came from following its own suggestion into `static/dashboard.html`, which may be worth another close pass given it has no execution-based test coverage), or get an owner decision on one of the policy questions above (the skill_level gate resurfaced this session is now the most actionable one).

---

# Daily Progress Report - November 25, 2026

## 🐛 CHECKPOINT 108: `infer_required_skills()` HAD NO NEGATION HANDLING, THE FOURTH SIBLING OF THE CHECKPOINT-98/102 BUG FAMILY

Session opened with local `main` detached at checkpoint 107's `206fa42` (one commit ahead of the local `main` ref, same `HEAD`-reconciliation shape prior sessions have hit). Fetched `origin/main` first this time before assuming anything was unpushed: checkpoint 107 was already on GitHub (`origin/main` was at `206fa42`, not stale `c152555` as the unfetched local remote-tracking ref suggested) - so nothing was actually lost, only the local `main` branch pointer needed fast-forwarding to match. Ran the full 90-file suite before starting new work - all green. Restored the two seed files and removed the generated budget/workflow files the run dirtied.

### 🔎 Research pass

A background research fork surveyed `core.py`, `strategy.py`, `agent_loop.py`, `agent_decisions.py`, `agent_state.py`, `tools.py`, `departments.py`, `budgets.py`, `web_server.py`, `performance.py`, `llm_provider.py`, `workflows.py`, `main_v2.py`, `task_executor_v2.py`, and `visualization.py` for a fresh, non-policy correctness defect, with every bug fixed in checkpoints 1-107 and every standing policy item excluded. It converged on `departments.py`'s `infer_required_skills()`.

### 🐛 Proven live before touching anything

`infer_required_skills()` - the function that supplies `required_skills` to `can_execute()`'s skill-gap check, the one real consumer wired up at checkpoint 93 - scanned `_SKILL_KEYWORD_PATTERN` with no negation handling at all. This is the identical bug shape checkpoints 98 and 102 already fixed at three sibling sites in this exact file (`estimate_hours()`/`estimate_complexity()`/`estimate_urgency()` at checkpoint 98, `route_task()` at checkpoint 102) - all four functions scan the same `desc_lower` for keyword hits with the same per-match loop shape, and this fourth one was never swept. Checkpoint 97's own `\b`-boundary fix at this exact site closed substring false positives ("build" inside "ui") but never addressed negation.

Confirmed live, direct import, no mocking:

```
DepartmentManager.infer_required_skills(
    "This is not a deployment issue - just a customer support ticket "
    "about a confusing error message"
)
-> ['deployment', 'customer_service']
```

"deployment" is a bare word-boundary hit inside the very clause denying it. Confirmed again through the real production pipeline, no mocking of `infer_required_skills`, `can_execute`, or `decide`: a `support_head` agent (expertise `customer_service`/`problem_solving`/`documentation`, skill level 3, isolated test data) handed that exact task via `decide_on_task()` returned `decision="escalate"`, `reasoning="Cannot execute (Missing expertise in: deployment) and no suitable delegates available. Escalating."` - a plain support ticket that explicitly disclaims being a deployment issue, blocked on a requirement the text never actually makes, with no other department even capable of picking it up.

Ruled out as already covered: every bug fixed in checkpoints 1-107, and every standing policy-question item from checkpoint 107's Next Steps. No existing test exercised negation inside `infer_required_skills()` specifically (`test_route_task_negation.py` and `test_negation_keyword_tiers.py` cover the other three sibling sites only).

### 🔧 Fix

**`departments.py`**: `infer_required_skills()`'s match loop now calls the existing `_is_negated()` helper (already defined above it in this file for `route_task()` and the three `estimate_*()` functions) and skips a match whose keyword is negated in its own clause, same `_NEGATION_WINDOW_WORDS`/clause-boundary scope as the three prior fixes. No change to word-boundary matching, the permissive-`[]`-on-no-match default, or `SKILL_KEYWORDS` itself. A comment at the site names the three prior same-family fixes and quotes the confirmed-live repro.

### 🧪 Validation

New file `tests/test_infer_required_skills_negation.py`, five tests, all driving real code with no mocking of the function under test:

1. The exact live false positive above plus two more SKILL_KEYWORDS cases (`budget_planning`, `ui_design`) now infer nothing when the keyword is negated with no other skill signal present.
2. Real, un-negated inference across four SKILL_KEYWORDS entries is unaffected, including descriptions that genuinely need the same skills case 1 negates.
3. Negation is clause-bounded: a cue in an earlier clause does not suppress a real keyword after a comma.
4. A description with every real match negated still infers `[]`, not a fabricated requirement.
5. The real pipeline test: `DepartmentHeadAgent.decide_on_task()` → `AgentDecisionEngine.decide()` → `can_execute()`, isolated agent/budget/capacity/metrics state, asserts `required_skills` no longer contains `"deployment"`, the decision is `"execute"` (not `"escalate"`), and the reasoning no longer cites the negated skill.

Ran the new file individually (all five green) and twice back-to-back for idempotency (byte-identical output both runs, no leftover `data/test_*.json`). Ran the full `tests/test_*.py` suite (91 files including this new one) - all green. `python3 -m py_compile` clean on `departments.py` and the new test file; `import` of all 15 source modules clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json`/`data/test_*.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

Any task description that negates a `SKILL_KEYWORDS` term ("not a deployment issue", "no budget planning needed", "isn't a UI problem", ...) no longer has that term counted toward `required_skills` for an agent whose `config.json` entry declares real `expertise_areas` (the built-in department heads). Concretely: such a task is no longer blocked by `can_execute()`'s skill-gap check on a requirement the text explicitly denies, so it is more likely to execute directly instead of escalating or needing an approval/delegation detour. A task that genuinely states a skill need (negated or not elsewhere in the same text) keeps inferring that skill exactly as before; a task naming no recognized skill vocabulary at all is unaffected (`infer_required_skills()` was and remains permissive, returning `[]` rather than guessing).

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-107's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker` (including its own separate falsy-zero `recommended_deadline * 100 if ... else 500` line, still deliberately unfixed since the class remains unwired/dead), `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the three workflow templates' unapprovable `design_lead`/`ceo`/`tech_lead` `approval_role`s, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split (intentional, unchanged), `rank_candidate()`'s `workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, the negation-handling residual limits (double negation, sarcasm, cross-clause negation - still explicitly out of scope for all four sites now), the `tests/test_concurrent_first_creation.py` threading flake (pre-existing, unrelated), the cross-department file-write race (never proven live), the gemini/groq/nvidia single-shot path's empty-string passthrough (never proven to fabricate anything), and checkpoint 107's own multi-department-tie-breaking observation in `_mock_pick_department()` (plausible-but-unproven, left for a future session or owner decision) - unchanged, still open.
- **Closed this session**: `departments.py`'s `infer_required_skills()` negation blindness, the fourth and last site of the checkpoints-98/102 naive-negation bug family in this file - fixed (see above). All four sibling keyword-scanning functions in `departments.py` (`route_task()`, `estimate_hours()`/`estimate_complexity()`/`estimate_urgency()`, `infer_required_skills()`) now share the same word-boundary-plus-negation handling.
- No new non-policy, self-contained gap beyond the items above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-108 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 24, 2026

## 🐛 CHECKPOINT 107: THE MOCK TOOL-CALLING PATH PICKED A DEPARTMENT BY PLAIN SUBSTRING, NOT A WORD-BOUNDED MATCH

Session opened cleanly this time - local `main` already matched `origin/main` at checkpoint 106's `c152555`, no detached-`HEAD` reconciliation needed. Ran the full 89-file suite before starting new work - all green. Restored the two seed files the run dirtied.

### 🔎 Research pass

A background research fork surveyed `agent_decisions.py`, `agent_state.py`, `task_executor_v2.py`, `budgets.py`, `performance.py`, `departments.py`, `core.py`, `strategy.py`, `tools.py`, `main_v2.py`, `web_server.py`, `visualization.py`, `llm_provider.py`, `workflows.py`, and `agent_loop.py` for a fresh, non-policy correctness defect, with every bug fixed in checkpoints 1-106 and every standing policy item excluded. It converged on `llm_provider.py`'s `_mock_pick_department()`.

### 🐛 Proven live before touching anything

`_mock_pick_department()` - called by `_mock_tool_response()`, which is the **only** tool-calling path this environment ever actually exercises, since no API key is configured anywhere and `LLMProvider.select_provider()` always falls back to `"mock"` - picked a department by plain substring containment: `if dept.lower() in text:`. This is the identical naive-substring bug shape checkpoints 38, 97, and 98 already fixed at three other sites (`departments.py`'s `route_task()`, `infer_required_skills()`, and `estimate_hours()`/`estimate_complexity()`/`estimate_urgency()` - "typo" matching inside "typography", "migration" inside "immigration") - just never swept to this fourth site. Two of this system's real department names from `config.json` are themselves substrings of common English words: "support" is a substring of "supported"/"unsupported"/"supportive", and "product" is a substring of "production"/"productive"/"reproduction".

Confirmed live via the real agent-run pipeline, no mocking of `_mock_pick_department()`, the tool registry, or `LLMProvider` itself:

```
main_v2.run_agent(
    "Is this decision well-supported? Should finance sign off on the "
    "budget to afford this?"
)
```

names "finance" explicitly and no other department, yet the agent's one tool call was `get_department_budget(department='support')` - looking up and displaying SUPPORT's $5,000 budget as the answer to a question about FINANCE affording something, purely because "supported" contains "support" as a substring and department iteration order (`config.json`'s dict order: engineering, design, support, research, sales, product, finance) checks "support" long before "finance" ever gets a chance. FINANCE's real $99,000 allocation was never looked up at all.

Ruled out as already covered: every bug fixed in checkpoints 1-106, and every standing policy-question item. No existing test exercises `_mock_pick_department()` or the mock provider's department-selection behavior at all.

### 🔧 Fix

**`llm_provider.py`**: added `import re`; changed `_mock_pick_department()`'s match from `if dept.lower() in text:` to `if re.search(r"\b" + re.escape(dept.lower()) + r"\b", text):` - a word-bounded match, matching the pattern checkpoints 38/97/98 already established at the three sibling sites in `departments.py`. A comment at the call site records the bug shape, names the three prior same-family fixes, and quotes the confirmed-live repro. No change to the fallback (`"engineering"` when no department name matches), department iteration order, or any other function.

### 🧪 Validation

New file `tests/test_mock_department_word_boundary.py`, two tests, both driving real classes with no mocking of the function under test:

1. `_mock_pick_department()` direct cases: three substring-collision texts (finance/"well-supported", research/"productive", design/"reproduce") each now resolve to the department genuinely named, not the substring hit; two regression guards confirm a literal, intended mention of "support" or "product" still resolves to that department; a no-department-named case still falls back to "engineering".
2. Full pipeline: a real `LLMProvider` → `run_agent_loop()` → `ToolRegistry` → `get_department_budget` chain, isolated budgets (`support`: $5,000, `finance`: $99,000), asserts the one tool call targets `department='finance'` and returns the real $99,000, with $5,000 nowhere in the result.

Ran the new file individually (both green) and twice back-to-back for idempotency (byte-identical output both runs). Ran the full `tests/test_*.py` suite (90 files including this new one) - all green. `python3 -m py_compile` clean on `llm_provider.py` and the new test file; `import` of all 15 source modules clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json`/`data/test_*.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

Any real agent-run question under the mock provider (i.e. every real task execution in this environment, since no live API key is configured) whose wording contains "supported"/"unsupported"/"supportive" or "production"/"productive"/"reproduction" without otherwise naming the "support" or "product" department will now have its simulated budget/capacity tool call target whichever department the text actually names (or fall back to "engineering" if none is named), instead of silently defaulting to "support"/"product" on the substring collision. No change to any question that genuinely names "support" or "product" literally, nor to any question naming no department at all - both keep their pre-fix behavior exactly.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-106's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker` (including its own separate falsy-zero `recommended_deadline * 100 if ... else 500` line, still deliberately unfixed since the class remains unwired/dead), `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the three workflow templates' unapprovable `design_lead`/`ceo`/`tech_lead` `approval_role`s, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split (intentional, unchanged), `rank_candidate()`'s `workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, the negation-handling residual limits, the `tests/test_concurrent_first_creation.py` threading flake (pre-existing, unrelated), the cross-department file-write race (never proven live), and the gemini/groq/nvidia single-shot path's empty-string passthrough (never proven to fabricate anything) - unchanged, still open.
- **Closed this session**: `llm_provider.py`'s `_mock_pick_department()` plain-substring department match, the fourth site of the checkpoints-38/97/98 naive-substring bug family, never swept here before - fixed (see above).
- **New, narrower, deliberately-not-chased-further observation**: `_mock_pick_department()`'s word-boundary fix still resolves ties by `config.json`'s fixed department iteration order (engineering, design, support, research, sales, product, finance) when a question names two or more departments by a real word-boundary match - e.g. a question naming both "support" and "finance" literally still picks "support" first, same as before this fix. This is a plausible-but-unproven further gap (no live repro attempted this session, and "first department named wins" vs. "last department named wins" vs. "most-mentioned department wins" is itself a policy question about intended mock behavior, not a clear defect) - left here for a future session or an owner decision rather than fixed speculatively.
- No new non-policy, self-contained gap beyond the item above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-107 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 23, 2026

## 🐛 CHECKPOINT 106: `show_task()` AND `workflow_status()` HAD THE SAME TRUTHY-ZERO BUG CHECKPOINT 104 FIXED AT ONE SITE AND LEFT AT TWO OTHERS

Session opened on a detached `HEAD` yet again - checkpoint 105's shape exactly (local `main` cached at checkpoint 100's commit, `HEAD` sitting on checkpoint 105's `c6579ba` with no branch pointing at it). A real `git fetch origin main` showed `origin/main` already at `c6579ba`, matching detached `HEAD` - checkpoint 105's push had succeeded; the stale ref was purely this container's unrefreshed local snapshot. Fast-forwarded (`git checkout main && git merge --ff-only origin/main`). Ran the full 88-file suite before starting new work - all green. Restored the two seed files and removed the two generated data files the run dirtied.

### 🔎 Research pass

Surveyed `agent_decisions.py`, `agent_state.py`, `task_executor_v2.py`, `budgets.py`, `performance.py`, `departments.py`, `core.py`, `strategy.py`, `tools.py`, `main_v2.py`, `web_server.py`, `visualization.py`, `llm_provider.py`, `workflows.py`, and `agent_loop.py` for a fresh, non-policy correctness defect, with every bug fixed in checkpoints 1-105 and every standing policy item excluded. Grepped every file for truthy-checked `.get()` calls, dict key mismatches, and status-mislabeling - this codebase's recurring bug family - and checked each hit against a real call path.

### 🐛 Proven live before touching anything

Checkpoint 104 fixed `web_server.py`'s `_task_summary()`: `if result.get("quality_score"):` / `if result.get("token_cost"):` treated a real, computed `0`/`0.0` exactly like a missing key, hiding an attempted-then-escalated task's real (zero) cost. That checkpoint's own fix comment named the correct contract - key *presence*, not truthiness - but the fix was applied only at that one function. `main_v2.py` has the identical shape at **two** more sites reading the exact same result-dict structure, both missed:

- `show_task()` (the `main_v2.py show <id>` CLI command): `if result.get('tokens_used'):` and `if result.get('quality_score'):`
- `workflow_status()` (the `main_v2.py workflow-status <id>` CLI command): `if result.get("quality_score"):` and `if result.get("tokens_used"):` on a workflow step's stored result

Both are reachable the same way checkpoint 104's repro was: `task_executor_v2.py`'s `DepartmentHeadAgent._run_locked()` `except Exception` branch leaves `tokens_used` at its `0` initializer and sets `quality_score = 2.0` - a real, present `tokens_used: 0` alongside a real, present, nonzero `quality_score`.

Confirmed live, full stack, no mocking of the functions under test:

```
# show_task(), via a real DepartmentHeadAgent + exploding provider:
status: escalated, tokens_used: 0 (present: True), quality_score: 2.0

`main_v2.py show <id>` printed (pre-fix):
  LLM Provider: mock
  Quality Score: 2.0          <- "Tokens Used:" line missing entirely

# workflow_status(), via a real WorkflowEngine.execute_step() + TaskExecutor:
step_result: tokens_used: 0 (present: True), quality_score: 2.0

`main_v2.py workflow-status <id>` printed (pre-fix):
  triage  in_progress
    Support team escalated task after 0.00s: ... (quality 2.0)   <- cost half of the line missing
```

A human running `show <id>` on an attempted-and-escalated task saw a quality score with no evidence the task was ever attempted in cost/token terms at all; the same gap showed up a step at a time in `workflow-status`. Same bug family as checkpoints 99 (`learned_preferences` key mismatch), 100 (`recommended_deadline or 5.0`), 103 (`run.final_content or analysis`), 104, and 105 (`available_agents()`'s mis-keyed affinity lookup) - a real zero/falsy value mistaken for "never computed," just two sites checkpoint 104's own sweep didn't reach.

Ruled out as already covered: every bug fixed in checkpoints 1-105, and every standing policy-question item. `tests/test_task_summary_zero_values.py` only exercises `web_server._task_summary()`, never these two CLI functions.

### 🔧 Fix

**`main_v2.py`**: both guards at each site changed from truthy checks to presence checks, matching checkpoint 104's established pattern exactly:
- `show_task()`: `if result.get('tokens_used'):` → `if 'tokens_used' in result:`; `if result.get('quality_score'):` → `if 'quality_score' in result:`
- `workflow_status()`: `if result.get("quality_score"):` → `if "quality_score" in result:`; `if result.get("tokens_used"):` → `if "tokens_used" in result:`

No other field in either function was touched. `workflow_status()`'s outer `if result and result.get("summary"):` guard was left as-is - `summary` is always a non-empty string whenever `TaskExecutor.execute()` produces the result (both the completed and escalated branches build a real sentence), so there was no evidence of a real-but-falsy `summary` to fix, unlike `tokens_used`/`quality_score`.

### 🧪 Validation

New file `tests/test_cli_zero_value_display.py`, three tests, each driving real classes end to end with no mocking of the CLI functions under test:

1. `show_task()`: a real `DepartmentHeadAgent` run through an exploding provider, fed through the real `main_v2.show_task()` (with `main_v2.TASKS_FILE` pointed at an isolated file) - asserts the printed output now contains `"Tokens Used: 0"` alongside `"Quality Score: 2.0"`.
2. `workflow_status()`: a real `WorkflowEngine.execute_step()` through a real `TaskExecutor` and the same exploding provider, fed through the real `main_v2.workflow_status()` (with `main_v2.workflow_engine` swapped to an isolated engine) - asserts the step detail line now contains both `"(quality 2.0)"` and `"$0.00000"`.
3. Regression guard: a genuinely never-attempted escalation (budget/capacity/decision-engine denial shape, no `tokens_used`/`quality_score` key at all) still shows neither field in `show_task()`'s output.

Ran the new file individually (all green) and twice back-to-back for idempotency (identical output both runs). Ran the full `tests/test_*.py` suite (89 files including this new one) - all green. `python3 -m py_compile` clean on `main_v2.py` and the new test file; `import main_v2` clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json`/`data/test_*.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

`main_v2.py show <id>` now prints a `Tokens Used:` line (showing `$0.00000`) for any task that was genuinely attempted and then escalated via an exception with zero tokens counted, where it previously printed nothing for that field. `main_v2.py workflow-status <id>` now appends the cost half of a step's detail line (`($0.00000)`) in the same real-zero case, where it previously showed only the quality annotation. No change to any task/step with a real nonzero `tokens_used`/`quality_score`, or to any task/step that was escalated *before* execution (no keys to begin with, still shows neither field) - those paths produce identical output to before.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-105's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker` (including its own separate falsy-zero `recommended_deadline * 100 if ... else 500` line, still deliberately unfixed since the class remains unwired/dead), `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the three workflow templates' unapprovable `design_lead`/`ceo`/`tech_lead` `approval_role`s, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split (intentional, unchanged), `rank_candidate()`'s `workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, the negation-handling residual limits, the `tests/test_concurrent_first_creation.py` threading flake (pre-existing, unrelated), the cross-department file-write race (never proven live), and the gemini/groq/nvidia single-shot path's empty-string passthrough (never proven to fabricate anything) - unchanged, still open.
- **Closed this session**: the truthy-vs-presence `tokens_used`/`quality_score` guards in `main_v2.py`'s `show_task()` and `workflow_status()`, the two sibling sites checkpoint 104's own fix didn't reach - fixed (see above).
- `workflow_status()`'s outer `if result and result.get("summary"):` guard and `main_v2.py`'s `result.get('used_tools')`/`result.get('delegation_declined')`/other boolean-flag checks were deliberately left alone - no evidence any of them is ever a real-but-falsy value rather than a genuine absent-vs-True/False distinction, unlike the two numeric fields fixed here. A future session should not re-open these without a live repro.
- No new non-policy, self-contained gap beyond the item above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-106 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 22, 2026

## 🐛 CHECKPOINT 105: `available_agents()`'S AFFINITY SORT NEVER READ A KEY THAT COULD EXIST

Session opened in a detached-`HEAD` state again (the same recurring container quirk named in checkpoints 53-104): local `HEAD` sat detached on checkpoint 104's commit (`730bbd6`) with the locally-cached `main` ref still pointing at checkpoint 100 (`797655b`). A real `git fetch origin main` showed `origin/main` already at `730bbd6`, matching detached `HEAD` exactly - checkpoint 104's push had, in fact, succeeded; the stale ref was purely this container's unrefreshed local `main` snapshot (the same shape checkpoint 103 hit, not checkpoint 104's "never reached origin at all" shape). Fast-forwarded (`git checkout main && git merge --ff-only origin/main`). Ran the full 87-file suite to confirm checkpoint 104 is intact before starting new work - all green. Restored the two seed files and removed the two generated data files the run dirtied.

### 🔎 Research pass

A background research fork surveyed `agent_decisions.py`, `agent_state.py`, `task_executor_v2.py`, `budgets.py`, `performance.py`, `departments.py`, `core.py`, `strategy.py`, `tools.py`, `main_v2.py`, `web_server.py`, `visualization.py`, `llm_provider.py`, `workflows.py`, and `agent_loop.py` for a fresh, non-policy correctness defect, with every standing policy item and every bug fixed in checkpoints 1-104 explicitly excluded. It was also pointed at one item already named as still-open in the standing Next Steps list - `agent_state.py`'s `available_agents(skill_required=...)` key-mismatch - to confirm whether it was real and live before counting it as this session's defect. It was.

### 🐛 Proven live before touching anything

`AgentRegistry.available_agents()`'s own comment states its contract: "Sort by affinity for task type (if known) and then by availability" - implemented as `sorted(available, key=lambda s: (-s.learned_preferences.get(skill_required, 0), s.current_workload))`. But `learned_preferences` is only ever written keyed by an agent's own *department* (`learn_preference(self.department, ...)` in `task_executor_v2.py`'s `_run_locked()`), never by a skill tag - and `skill_required` is a skill/expertise string like `"backend"`. The one real production caller, `agent_decisions.py`'s `find_best_delegate()`, calls `self.registry.available_agents(task_hours=context.estimated_hours)` with no `skill_required` at all, so the lookup key there is literally `None`. Either way - a skill tag that can never be a `learned_preferences` key, or `None`, which can't be a dict key either - the affinity term evaluates to the hardcoded default for every candidate, every time, silently degenerating "sort by affinity, then availability" into "sort by availability" alone.

Confirmed live, isolated `AgentRegistry`, two candidates differing only in `learned_preferences` and workload:

```
eng_a: learned_preferences={'engineering': 1.0} (max real affinity for own dept's work), workload=1
eng_b: learned_preferences={}                    (no preference),                        workload=0

available_agents(skill_required="backend") order (pre-fix): ['eng_b', 'eng_a']
available_agents() order, no skill_required - the real prod call (pre-fix): ['eng_b', 'eng_a']
```

`eng_b`, with zero stated affinity, sorted first purely on lower workload; `eng_a`'s real, maximal (1.0) affinity for exactly this kind of work never factored in, under either calling convention. Same key-mismatch shape checkpoint 99 already fixed in `agent_decisions.py`'s `rank_candidate()`/`decide()`'s `affinity_diff` (both now correctly read `candidate.profile.department`) - just never fixed at this sibling call site, even though it has sat on the standing Next Steps list as a named-but-unfixed item since at least checkpoint 42.

Checked the production blast radius honestly rather than overstating it: `find_best_delegate()` is `available_agents()`'s only real caller, and it only uses the returned list to build a filtered candidate *set* before re-ranking with `max(candidates, key=rank_candidate)` - `max()` doesn't depend on input order except to break an exact tie in `rank_candidate()`'s score, which is already a narrow case. So today's fix corrects a violated contract on a function whose own docstring makes an affinity-ordering promise it never kept, and removes a real-but-narrow tie-break risk in the one production caller - it is not, by itself, the kind of every-decision production impact checkpoint 104's bug was. Recorded honestly rather than inflated.

Ruled out as already covered: every item on the standing policy-question list, and every bug fixed in checkpoints 1-104. `tests/test_agent_decisions.py:158` and `tests/test_delegate_capacity_check.py:188-190` both call `available_agents(skill_required=...)` but neither asserts on resulting order, and neither test's candidate pool has two agents differing only in `learned_preferences`.

### 🔧 Fix

**`agent_state.py`**: `available_agents()`'s sort key changed from `s.learned_preferences.get(skill_required, 0)` to `s.learned_preferences.get(s.profile.department, 0)`, matching the pattern checkpoint 99 already established at the two sibling sites in `agent_decisions.py`. A comment at the call site records the key-mismatch shape and the confirmed-live repro, so a future reader doesn't have to re-derive why the lookup key changed. No change to the capacity filter (`skill_required in state.profile.expertise_areas`, unaffected - it was never the broken half of this function), `is_available()`, or any caller's signature.

### 🧪 Validation

New file `tests/test_available_agents_affinity_sort.py`, two tests:

1. Two candidates differing only in `learned_preferences` and workload: the one with real, maximal affinity for their own department now correctly outranks a zero-affinity peer with lower workload, under both `skill_required="backend"` and the real production no-`skill_required` call.
2. Regression guard: with no learned-preference data on either candidate, the sort still falls back to workload alone (the pre-fix behavior for the only case that ever had any real signal to go on).

Ran the new file individually (both green) and twice back-to-back for idempotency (identical output both runs). Ran the full `tests/test_*.py` suite (88 files including this new one) - all green. `python3 -m py_compile` clean on `agent_state.py` and the new test file; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance, core, strategy, tools, llm_provider, visualization, agent_loop` clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json`/`data/test_*.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

`find_best_delegate()`'s candidate pool is now built from a correctly-affinity-sorted list rather than a capacity-filtered-but-unordered one. Because `find_best_delegate()` re-ranks with `rank_candidate()`/`max()` regardless of input order, this changes `decide()`'s actual delegate choice only in the narrow case where two or more candidates tie exactly on `rank_candidate()`'s score - in that case the delegate chosen can now differ from before (Python's `max()` returns the first maximal element in iteration order, and that order has changed). No change to any case with a clear ranking winner, to `rank_candidate()`'s formula itself, or to any other caller.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-104's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker` (including its own separate falsy-zero `recommended_deadline * 100 if ... else 500` line, still deliberately unfixed since the class remains unwired/dead), `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the three workflow templates' unapprovable `design_lead`/`ceo`/`tech_lead` `approval_role`s, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split (the split itself is intentional and unchanged), `rank_candidate()`'s `workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, the negation-handling residual limits (double negation, clause-spanning negation, sarcasm, the fixed 4-word cue window), and the `tests/test_concurrent_first_creation.py` threading flake (pre-existing, unrelated) - unchanged, still open.
- **Closed this session**: `agent_state.py`'s `available_agents(skill_required=...)` key-mismatch, named as still-open since checkpoint 42, is fixed (see above) - removed from this list.
- Still open, noted by prior sessions and not chased again this one: the cross-department `BudgetManager.save()`/`AgentRegistry.save()`/`PerformanceAnalytics.save()` file-write race (never proven live across 20+ runs by two prior sessions - CPython's buffered-writer `close()` holds the GIL through the flush at this data size); the gemini/groq/nvidia single-shot path's `result.get("content", analysis)` silently passing through an empty string with no placeholder (never proven to fabricate anything, left as an owner policy question on consistency).
- A process gap, not a code gap: today's detached-`HEAD` incident (see the top of this entry) was the checkpoint-103 shape (stale local ref, already pushed - just needed a fast-forward), not the checkpoint-104 shape (never reached `origin` at all) - both have now recurred more than once. A future session should still make `git fetch origin main` plus a fast-forward (or reconciliation) its first step before trusting any locally-cached `main` ref, exactly as checkpoints 103 and 104 both already recommended.
- No new non-policy, self-contained gap beyond the items above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-105 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 21, 2026

## 🐛 CHECKPOINT 104: `_task_summary()` DROPPED A REAL, GENUINELY-COMPUTED $0.00 TOKEN COST AS IF THE TASK HAD NEVER BEEN ATTEMPTED

Session opened with local `main` three commits **behind** the real repo state: a prior session had done checkpoints 101-103 entirely on a detached `HEAD` and never fast-forwarded (or pushed) the `main` ref itself, leaving `b4510a3`/`c32c98e`/`91ea044` reachable only from that detached `HEAD` - not from any branch, locally or on `origin`. Confirmed the three commits were real, complete work (not left mid-stream): `git show --stat` on each, full 86-file suite green at `HEAD`. Reset local `main` to `HEAD` (`git checkout -B main 91ea044`) and pushed - `origin/main` now correctly carries all three. Restored the two seed files the suite run dirtied before continuing. (Noting this as its own reconciliation shape, distinct from checkpoints 53-103's recurring "stale local ref, already pushed, just needs a fast-forward" - this time the commits had never reached `origin` at all. A future session should `git push origin main` explicitly as part of its own open/close ritual, not only when it happens to still be attached to the branch.)

### 🔎 Research pass

A background research fork surveyed `agent_decisions.py`, `agent_state.py`, `task_executor_v2.py`, `budgets.py`, `performance.py`, `departments.py`, `core.py`, `strategy.py`, `tools.py`, `main_v2.py`, `web_server.py`, `visualization.py`, `llm_provider.py`, `workflows.py`, and `agent_loop.py` for a fresh, non-policy correctness defect, with every standing policy item and every bug fixed in checkpoints 1-103 explicitly excluded. It converged on `web_server.py`'s `_task_summary()`.

### 🐛 Proven live before touching anything

`_task_summary()`'s own docstring states its contract plainly: pulling `quality_score`/`token_cost` up from a task's `result` blob to the top level (so the Tasks list can show a per-row signal without a click-through) follows "[the] same absence-means-never-computed convention as the detail view: a task that never executed (queued, or escalated before execution) gets neither key, not a zeroed one." But the code implementing that contract - `if result.get("quality_score"):` / `if result.get("token_cost"):` - checks **truthiness**, not **presence**. Python's `or`-adjacent `.get()` truthy-check treats a genuinely-computed `0.0` exactly the same as a missing key, which is precisely the falsy-zero bug shape checkpoints 99, 100, and 103 each already closed at other sites, just never caught here.

It's reachable on a real production path, not just a hypothetical: `task_executor_v2.py`'s `DepartmentHeadAgent._run_locked()` has an `except Exception` branch (checkpoint 59) for when a real provider call raises - `llm_provider.py` deliberately does not fall back to mock on a genuine API failure, so this fires on real outages with real API keys configured, not only in tests. In that branch, `tokens_used` never advances past its `0` initializer (the exception fires before the line that would set it), so `mock_cost = tokens_used * 0.00001` is a real, correctly-computed `0.0` - and it's written into the returned dict unconditionally (`"token_cost": mock_cost`, no guard on the write side, in both the escalated-after-attempting and completed branches). This is a different case from the already-covered "escalated-before-execution" shape (`escalate()`'s delegation-cycle/budget-denial dict, and the decision-engine's outright-decline dict): those never compute these keys at all, by construction, so their absence really does mean "never attempted" - exactly what `_task_summary()` is trying to preserve.

Confirmed live, direct import, isolated `AgentRegistry`/`BudgetManager`/`CapacityManager`/`PerformanceAnalytics`, a provider whose `generate_with_tools()` raises before any token is counted (no mocking of `_task_summary()` itself):

```
status:        escalated
tokens_used:   0
token_cost:    0.0                       # real, present in result
quality_score: 2.0

summary keys (pre-fix): ['department', 'id', 'quality_score', 'status']
token_cost in summary:  False            # silently dropped
```

An attempted-and-escalated task - real staff time spent, a real (zero) token cost computed and already fed into `agent_state.record_performance()`/`analytics.record_task()` - showed up in the dashboard's Tasks list indistinguishable from a task the decision engine declined before anyone touched it. `quality_score` happens not to falsy-drop in any real path today (every production call site constructs a real `LLMProvider()`, and every branch with a truthy `self.llm` sets `quality_score` to 1.0/2.0/3.0/4.0, never `0`; only a test double passing `llm_provider=None` ever leaves it at its `0.0` initializer), so it was fixed defensively alongside `token_cost` for the same invariant, not because a live repro of its own was found.

Ruled out as already covered: every item on the standing policy-question list, and every bug fixed in checkpoints 1-103. `tests/test_web_server.py`'s two related tests (`test_task_detail_endpoint_exposes_the_fields_the_dashboard_needs`, `test_escalated_task_detail_has_no_execution_only_fields`) only exercise a completed task with real nonzero `token_cost` and a genuinely never-attempted escalation; neither drives the exception/attempted-then-escalated path through `_task_summary()`.

### 🔧 Fix

**`web_server.py`**: `_task_summary()`'s two guards changed from `if result.get("quality_score"):` / `if result.get("token_cost"):` to `if "quality_score" in result:` / `if "token_cost" in result:` - presence, not truthiness, matching the invariant the function's own docstring already claimed. No change to any other field, to the detail view (`/api/tasks/<id>`, which already returns the full `result` blob unfiltered and was never affected), or to `task_executor_v2.py`'s write side (already correct - it writes these keys unconditionally when, and only when, an attempt genuinely ran).

### 🧪 Validation

New file `tests/test_task_summary_zero_values.py`, three tests:

1. The exact live false positive proven above, via the real `DepartmentHeadAgent`/exploding-provider path (no mocking of the fix target): a real `token_cost: 0.0` now survives into the summary.
2. Regression guard: a synthetic genuinely-never-attempted result (mirroring `escalate()`'s own shape - no `quality_score`/`token_cost` key at all) still produces a summary with neither key.
3. Regression guard: a completed task with real nonzero `quality_score`/`token_cost` is promoted exactly as before.

Ran the new file individually (all three green) and twice back-to-back for idempotency (identical output both runs). Ran the full `tests/test_*.py` suite (87 files including this new one) - all green. `python3 -m py_compile` clean on `web_server.py` and the new test file; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance, core, strategy, tools, llm_provider, visualization, agent_loop` clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

The dashboard's `/api/tasks` list view (and anything reading `GET /api/tasks` directly) now shows a `quality_score`/`token_cost` badge for a task whose real execution attempt genuinely scored or cost exactly `0` - most concretely, a task that reached a real LLM call which then raised before any token was counted. A task that was declined before any attempt (budget denial, capacity denial, decision-engine decline, delegation-cycle/depth escalation) is completely unaffected - those result dicts never compute these keys at all, so they still show neither badge. A task with any real nonzero value is also unaffected - this only changes whether a real zero is told apart from "never computed," not the values themselves or the detail view.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-103's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker` (including its own separate falsy-zero `recommended_deadline * 100 if ... else 500` line, still deliberately unfixed since the class remains unwired/dead), `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the three workflow templates' unapprovable `design_lead`/`ceo`/`tech_lead` `approval_role`s, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split (the split itself is intentional and unchanged; only its truthy-vs-presence check was the bug), `rank_candidate()`'s `workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, the negation-handling residual limits (double negation, clause-spanning negation, sarcasm, the fixed 4-word cue window), `agent_state.py`'s `available_agents(skill_required=...)` key-mismatch, and the `tests/test_concurrent_first_creation.py` threading flake (pre-existing, unrelated) - unchanged, still open.
- Still open, noted by prior sessions and not chased again this one: the cross-department `BudgetManager.save()`/`AgentRegistry.save()`/`PerformanceAnalytics.save()` file-write race (never proven live across 20+ runs by two prior sessions - CPython's buffered-writer `close()` holds the GIL through the flush at this data size); the gemini/groq/nvidia single-shot path's `result.get("content", analysis)` silently passing through an empty string with no placeholder (never proven to fabricate anything, left as an owner policy question on consistency).
- A process gap, not a code gap: today's detached-`HEAD`/unpushed-`main` incident (see the top of this entry) suggests the daily routine's own close-out should end with an explicit `git push origin main` and a check that `origin/main`'s log matches local `HEAD`, rather than assuming the branch ref followed along - this is the second distinct way that assumption has broken (checkpoints 53-103's stale-but-already-pushed ref being the first).
- No new non-policy, self-contained gap beyond the items above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-104 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 20, 2026

## 🐛 CHECKPOINT 103: A GENUINELY COMPLETED RUN WITH EMPTY FINAL TEXT WAS REPORTED AS A FABRICATED PLAN

Session opened in a detached-`HEAD` state again (same recurring container quirk checkpoint 102 named, not a new issue): local `HEAD` sat on checkpoint 102's commit (`c32c98e`) with the locally-cached `main` ref still pointing at checkpoint 100 (`797655b`). A real `git fetch origin main` showed `origin/main` already at `c32c98e`, matching `HEAD` exactly - checkpoints 101 and 102 were both already pushed; the stale ref was purely this container's unrefreshed local `main` snapshot. Fast-forwarded (`git checkout main && git merge --ff-only origin/main`); no push was needed for the reconciliation itself. Ran the full 85-file suite to confirm checkpoint 102 is intact before starting new work - all green, including the previously-noted `tests/test_concurrent_first_creation.py` flake, which passed clean this run (consistent with it being a timing flake, not a regression). Restored the two seed files and removed the two generated data files the run dirtied.

### 🔎 Research pass

A background research fork surveyed `agent_decisions.py`, `agent_state.py`, `task_executor_v2.py`, `budgets.py`, `performance.py`, `departments.py`, `core.py`, `strategy.py`, `tools.py`, `main_v2.py`, `web_server.py`, `visualization.py`, `llm_provider.py`, `workflows.py`, and `agent_loop.py` for a fresh, non-policy correctness defect, with every standing policy item and every bug fixed in checkpoints 1-102 explicitly excluded, and specifically told not to re-propose the keyword/negation bug shape already closed in `departments.py`. It converged on `task_executor_v2.py`'s `DepartmentHeadAgent._run_locked()`, at the line immediately after the tool-calling agent loop returns.

### 🐛 Proven live before touching anything

`_run_locked()` initializes `analysis` to a fixed placeholder - `f"{self.department.title()} team analyzed the task and produced a plan."` - meant to stand in for a task that never reaches a real LLM at all (`self.llm is None`). When a real LLM call *is* made through the tool-calling path, the line `analysis = run.final_content or analysis` was meant to replace that placeholder with the model's real answer. But `agent_loop.AgentRunResult.completed()`'s own docstring already warns callers "not [to] merely check[] that final_content is non-empty" - `final_content` can legitimately be `""` on a run that genuinely finished (no tool calls pending, no exception, `stopped_reason="completed"`). Python's `or` treats that empty string as falsy exactly the same as "no answer came back", silently discarding the real (empty) completed answer and substituting the mock "analyzed the task and produced a plan" text in its place - with `incomplete_reason` staying `None` and `quality_score=4.0`, the system's highest execution-health tier.

Confirmed live, direct import, isolated `AgentRegistry`/`BudgetManager`/`CapacityManager`/`PerformanceAnalytics`, a fake tool-calling provider returning `content=""`, `tool_calls=[]` (a genuinely completed turn, not an error):

```
status: completed
analysis: '(none: the agent completed with no final answer text)'   # pre-fix: 'Engineering team analyzed the task and produced a plan.'
quality_score: 4.0
incomplete_reason: None
```

The same `or` also feeds the escalation path: when the loop instead runs out its iteration cap (`stopped_reason="max_iterations"`) with no text ever produced across any iteration, the pre-fix placeholder was embedded verbatim inside the escalation's own `"Partial output: {analysis[:200]}"` text - an escalated, unfinished run's "partial output" was the fabricated "produced a plan" sentence, not an honest "no output" marker. Confirmed live with a provider that always requests a nonexistent tool:

```
status: escalated
analysis: 'Escalated, not executed: agent stopped after the 4-iteration limit while still requesting tools.
           Partial output: Engineering team analyzed the task and produced a plan.'   # pre-fix
```

`run()` → `_run_locked()` is the production path every CLI `submit`/`process` and the dashboard's `/api/submit`+`/api/process` use, so any real provider/model whose final turn has blank content - plausible on some real API responses - gets this treatment on every task it touches.

Ruled out as already covered: every item on the standing policy-question list, and every bug fixed in checkpoints 1-102. The only related, already-fixed case is checkpoint 59 (an LLM call that *raised* was still reported "completed") - that fix touched only the `except Exception` branch and added its own honest placeholder for that branch specifically; it never touched this success-path `or` at all. `tests/test_llm_exception_escalates.py` only exercises the exception branch; no existing test ever drives a "completed, empty final_content" or "max_iterations, empty final_content" run. The research fork's sweep of other `x or <default>` patterns, dict-key mismatches, and rollover-skipping reads across the same module list found nothing else it could prove live in the time available.

### 🔧 Fix

**`task_executor_v2.py`**: the single line `analysis = run.final_content or analysis` is now an explicit three-way check - `run.final_content` wins if truthy; otherwise, an honest "(none: the agent completed with no final answer text)" if `run.completed()` is `True`, or "(none: the agent produced no final answer text before stopping)" if it ran out its iteration cap instead. The mock placeholder itself is untouched and still used verbatim when `self.llm is None` (this branch is never reached in that case, so `analysis` keeps its initializer value) - this fix only changes what happens after a real LLM call returns. No change to `stopped_reason`/`completed()` semantics, the exception branch, `quality_score`'s tiers, or the gemini/groq/nvidia single-shot `result.get("content", analysis)` fallback (already safe: it only falls back when the `"content"` key is absent, not when it's present-but-empty, so it was not exhibiting this bug).

### 🧪 Validation

New file `tests/test_empty_final_content_not_fabricated.py`, three tests against the real `task_executor_v2`/`agent_loop` modules (no mocking of the fix itself - only the LLM provider boundary is a test double, exactly as `test_llm_exception_escalates.py` already does):

1. The exact live false positive proven above (completed, empty content): analysis is the honest placeholder, not the fabricated one; `status == "completed"`, `incomplete_reason is None`, `quality_score == 4.0`.
2. The max-iterations/empty-content shape: `status == "escalated"`, and the embedded "Partial output:" text carries the honest "before stopping" placeholder, not the fabricated plan sentence.
3. Regression guard: a real, non-empty final answer is used completely unchanged - the fix must not touch the common case.

Ran the new file individually (all three green) and twice back-to-back for idempotency (identical PASS output both runs - `BudgetManager.allocate()` resets `spent` to 0 each call, and each test resets `state.metrics`/`current_workload`/`learned_preferences` on the registered `AgentState` per CLAUDE.md, so neither accumulates across runs). Ran the full `tests/test_*.py` suite (86 files including this new one) - all green. `python3 -m py_compile` clean on `task_executor_v2.py` and the new test file; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance, core, strategy, tools, llm_provider, visualization, agent_loop` clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

Any task whose real LLM call completes cleanly but returns empty final text (previously indistinguishable from "no LLM was configured at all") now reports an honest "no final answer text" marker instead of the mock "team analyzed the task and produced a plan" sentence - both as the task's own `analysis` field and inside an escalation's "Partial output:" text. A task whose LLM call returns any real text, empty or not configured in the first place (`self.llm is None`), is completely unaffected - this only changes what's shown when a real call ran and produced nothing.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-102's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker` (including its own separate falsy-zero `recommended_deadline * 100 if ... else 500` line, still deliberately unfixed since the class remains unwired/dead), `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the three workflow templates' unapprovable `design_lead`/`ceo`/`tech_lead` `approval_role`s, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split, `rank_candidate()`'s `workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, the negation-handling residual limits (double negation, clause-spanning negation, sarcasm, the fixed 4-word cue window), `agent_state.py`'s `available_agents(skill_required=...)` key-mismatch, and the `tests/test_concurrent_first_creation.py` threading flake (pre-existing, unrelated) - unchanged, still open.
- New, noticed but not chased this session: the cross-department `BudgetManager.save()`/`AgentRegistry.save()`/`PerformanceAnalytics.save()` file-write race checkpoint 102's research fork tried and could not prove live (20+ runs, CPython's buffered-writer `close()` held the GIL through the flush) - still open for a future session with an injected yield point rather than timing alone, per that fork's recommendation.
- Related but out of scope this session: the gemini/groq/nvidia single-shot path's `result.get("content", analysis)` returns an empty string as-is (no placeholder substitution) when a provider's `"content"` key is present but empty - a different, lesser shape of the same underlying "what do we show when there's no real answer" question, not fixed here since it was never proven to fabricate anything (the empty string just passes through honestly, if silently). Worth an owner decision on whether an empty single-shot answer should also get an explicit "(none: ...)" marker for consistency with the fix above, or whether a bare empty string is acceptable there.
- No new non-policy, self-contained gap beyond the two items above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-103 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 19, 2026

## 🐛 CHECKPOINT 102: `route_task()` SCORED DEPARTMENTS BY RAW KEYWORD COUNT WITH NO NEGATION HANDLING

Session opened with `HEAD` detached on checkpoint 101's commit (`b4510a3`), one commit ahead of the locally-cached `main` ref - the same stale-ref shape checkpoints 53-100 have each hit. A real `git fetch origin main` showed `origin/main` already at `b4510a3`, matching `HEAD` exactly: checkpoint 101 was already pushed, and the local `main` ref was purely this container's unrefreshed snapshot. Fast-forwarded (`git checkout main && git merge --ff-only b4510a3`); no push was needed for the reconciliation itself. Ran the full 84-file suite to confirm checkpoint 101 is intact before starting new work - all green; restored the two seed files and removed the two generated data files the run dirtied.

### 🔎 Research pass

A background research fork surveyed `agent_decisions.py`, `agent_state.py`, `task_executor_v2.py`, `budgets.py`, `performance.py`, `departments.py`, `core.py`, `strategy.py`, `tools.py`, `main_v2.py`, `web_server.py`, `visualization.py`, `llm_provider.py`, `workflows.py`, and `agent_loop.py` for a fresh, non-policy correctness defect, with every standing policy item and every bug fixed in checkpoints 1-101 explicitly excluded. It pursued and falsified a cross-department file-save race (20+ runs, no corruption - CPython's buffered-writer `close()` held the GIL through the flush at this data size, so the theoretical race wasn't exploitable live), ruled the `"ceo"`/`"design_lead"` unapprovable workflow-approval roles as the same already-excluded gap shape as the `bug_fix` template's `tech_lead` item, and cleared the dashboard's escaping. It reported back with no new defect proven live.

This session continued the survey by hand rather than accepting that as final, and converged on `departments.py`'s `DepartmentManager.route_task()` - sitting in the same file, a few hundred lines below the three functions checkpoints 97/98 already fixed for this exact bug shape.

### 🐛 Proven live before touching anything

Checkpoint 97 gave `estimate_hours()`/`estimate_complexity()`/`estimate_urgency()` `\b`-bounded keyword matching (no more substring false-positives), and checkpoint 98 then gave those same three functions negation-awareness via `_is_negated()`/`_matches_non_negated()` (no more "not urgent" scoring as urgent). `route_task()` sits right above them in the same file, already has the `\b`-bounded fix (checkpoint 38), but its own scoring loop - `sum(1 for kw in keywords if re.search(...))` - was never given the negation fix at all. It has the identical shape (count a keyword as a hit anywhere it appears) and the identical blind spot.

Confirmed live, direct import, real `config.json`, no mocking:

```
route_task("This is not a sales deal, it is a support issue for an unhappy client")
-> "sales"
```

Scoring breakdown: sales keywords matched `sales`, `deal`, and `client` (score 3 - two of the three, `sales` and `deal`, sit inside the very clause that explicitly rules sales out); support keywords matched `support` and `issue` (score 2). A task description that explicitly denies being a sales matter and explicitly states it's a support issue was routed to Sales - the real production path `submit_task()` (`main_v2.py`) calls on every task submitted without an explicit `--dept`, which in turn drives which department's budget gets charged and which department head's decision engine runs.

Ruled out as already covered: every item on the standing policy-question list, and every bug fixed in checkpoints 1-101 (confirmed via `git log --oneline -150` and the corresponding `DAILY_PROGRESS.md` entries - checkpoints 97/98 touch `estimate_hours`/`estimate_complexity`/`estimate_urgency` specifically, never `route_task()`). No existing test (`test_product_department.py`, `test_finance_department.py`, `test_estimate_keyword_boundaries.py`) ever gives `route_task()` a negated department keyword, so this gap was never exercised.

### 🔧 Fix

**`departments.py`**: `route_task()`'s scoring loop now compiles a `\b`-bounded pattern per keyword (as before) but only counts it if `_is_negated()` - the same clause-bounded, 4-word-window, literal-cue-only check checkpoint 98 already defined for the estimate tiers - says `False` for at least one of its matches, via `any(not _is_negated(desc_lower, m.start()) for m in pattern.finditer(desc_lower))`. No change to word-boundary matching, tie-breaking (still Python's `max()`, first-insertion-order winner on a tie), or the empty-scores fallback to `config.json`'s `default_department`.

### 🧪 Validation

New file `tests/test_route_task_negation.py`, four tests against the real `departments` module and real `config.json` (no mocking):

1. The exact live false positive proven above, plus two more of the same shape - a negated department keyword no longer outscores the department the text actually names.
2. A regression guard: ordinary, un-negated routing (including sentences that reuse the same words the first test negates) is unaffected.
3. Clause-boundary guard: negation in an earlier clause (`"Not a design task, ..."`) must not suppress a real, un-negated keyword match in a later clause (`"...this is clearly a backend database error"`) - mirrors `test_negation_keyword_tiers.py`'s own clause-boundary test for the estimate tiers.
4. A description that negates every department it mentions falls through to `config.json`'s configured `default_department`, not a fabricated department kept alive only by a negated hit.

Every test case's underlying per-department scores were computed and printed by hand (not just the final routed department) before being pinned, specifically to rule out a coincidental tie-break masquerading as a correct fix - an earlier draft of test 3 happened to pass only because of dict-insertion-order luck on a 3-way tie, caught by checking the scores directly and rewritten to an unambiguous case. Ran the new file individually (all four green) and twice back-to-back for idempotency (identical PASS output both runs). Ran the full `tests/test_*.py` suite (85 files including this new one) - all green. `python3 -m py_compile` clean on `departments.py` and the new test file; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance, core, strategy, tools, llm_provider, visualization` clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

`submit_task()`'s automatic routing (every CLI `submit` or dashboard `/api/submit` call that omits `--dept`/`department`) no longer lets a department keyword that the description explicitly negates ("not a sales deal", "no design work here") count toward that department's routing score. A description with no negated language is completely unaffected - this only changes which department wins when the text explicitly rules one out, not the keyword list, the word-boundary matching, or the tie-break rule.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-101's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker` (including its own separate falsy-zero `recommended_deadline * 100 if ... else 500` line, still deliberately unfixed since the class remains unwired/dead), `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the three workflow templates' unapprovable `design_lead`/`ceo`/`tech_lead` `approval_role`s (now confirmed to span `feature_request` and `bug_fix` both, not just the one `tech_lead` case earlier sessions named - still a policy question: should approval roles auto-provision a stub `AgentState`, or should real department heads be eligible approvers?), `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split, `rank_candidate()`'s `workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, the negation-handling residual limits (double negation, clause-spanning negation, sarcasm, and now also confirmed: the fixed 4-word window means a cue more than 4 words before its keyword, e.g. "not sure if this needs design", is missed - deliberately narrow scope, not reopened here), `agent_state.py`'s `available_agents(skill_required=...)` key-mismatch, and the `tests/test_concurrent_first_creation.py` threading flake (pre-existing, unrelated) - unchanged, still open.
- New, noticed but not chased this session: this session's research fork spent real effort (20+ runs with an instrumented repro) trying to prove a cross-department `BudgetManager.save()`/`AgentRegistry.save()`/`PerformanceAnalytics.save()` file-write race live and could not - CPython's buffered-writer `close()` appears to hold the GIL through the full flush at this data size, so the theoretical unlocked-concurrent-write race isn't exploitable in practice here. A future session chasing this should monkey-patch `save()` to inject a controlled yield point mid-write (proving the race exists in principle) rather than relying on timing alone, per that fork's own recommendation.
- No new non-policy, self-contained gap beyond the item above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-102 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 18, 2026

## 🐛 CHECKPOINT 101: `propose_reallocations()` SCORED A DEPARTMENT'S UTILIZATION OFF A STALE, ALREADY-ELAPSED BUDGET PERIOD

Session opened already on `main`, matching `origin/main` exactly (`797655b`) - no detached-HEAD/stale-ref reconciliation needed this time. Ran the full 84-file suite to confirm checkpoint 100 is intact before starting new work: 83 green, one pre-existing flaky failure in `tests/test_concurrent_first_creation.py` (a threading-timing test, unrelated to budgets/strategy) that reproduces identically on a clean `git stash` of this session's own changes - confirmed not a regression from anything done here, and left untouched (out of scope for this checkpoint; noted below). Restored the two seed files and removed the two generated data files the run dirtied.

### 🐛 Proven live before touching anything

A background research pass surveyed `agent_decisions.py`, `agent_state.py`, `task_executor_v2.py`, `budgets.py`, `performance.py`, `departments.py`, `core.py`, `strategy.py`, `tools.py`, `main_v2.py`, `web_server.py`, `visualization.py`, `llm_provider.py`, and `workflows.py` for a fresh, non-policy correctness defect, with every standing policy item and every already-fixed bug from checkpoints 1-100 explicitly excluded. It converged on `strategy.py`'s `StrategicPlanner.propose_reallocations()`.

`BudgetManager` has three other organization-wide reads that score every tracked department's utilization: `organization_summary()`, `over_budget_departments()`, and `rollover_history()`. All three call `self._roll_all_due()` first, so a department whose budget period has already elapsed (`DepartmentBudget.period_elapsed()` is True) gets rolled into its new, empty period - `spent` reset to `0.0`, logged as a `PeriodRollover` - before being read, exactly as `get_budget()` already does for a single department on every real access path. `propose_reallocations()` is a fourth organization-wide read of the same `self.budgets.budgets` dict, added later (Phase 5+), and it iterated `self.budgets.budgets.items()` directly - the raw `DepartmentBudget` objects, with no rollover check at all.

Confirmed live, direct import, isolated `BudgetManager` (no mocking):

```
# "eng" allocated $1000 on a "daily" period, $950 (95%) spent, period_start
# backdated 2 days - period_elapsed() is True, a rollover is due but nothing
# has triggered it yet. "design" allocated $1000 "daily", $50 (5%) spent,
# same backdating.
PROPOSAL: ReallocationProposal(from_department='design', to_department='eng',
  amount=117.65, reason='design at 5% utilization (underspending) ->
  eng at 95% utilization (approaching limit)')
eng.spent before any official roll-triggering read: 950.0
eng.spent AFTER get_budget() (should be 0 if rollover had been due): 0.0
```

A department sitting at 95% of a period that had already run its full length - and would read as 0% the instant anything else touched it (`get_budget()`, `budget status`, the dashboard's `/api/status`) - was proposed a $117.65 transfer to cover a shortfall that no longer existed. Had that proposal been applied (`strategy --apply`, or `rebalance()`'s propose-and-apply-in-one-call convenience, both real CLI/production paths), the donor's `allocated` would have been permanently reduced to fund a need the rollover had already erased - and the recipient's `allocated` permanently inflated for the same already-moot reason, since `apply_reallocations()` mutates `allocated` itself, not a reversible hold.

Ruled out as already covered: every item on the standing policy-question list, and every bug fixed in checkpoints 1-100 (confirmed via `git log --oneline -120` and the corresponding `DAILY_PROGRESS.md` entries - none touch `strategy.py` or this particular read path). No existing test (`tests/test_strategic_planning.py`, `tests/test_web_server.py`) ever allocates a budget on anything but the default "monthly" period with a fresh `period_start` (`datetime.utcnow()` at `allocate()` time), so `period_elapsed()` is always False in every prior test and this gap was never exercised.

### 🔧 Fix

**`strategy.py`**: `propose_reallocations()`'s loop now reads `for dept in list(self.budgets.budgets.keys())`, fetching each department's `DepartmentBudget` via `self.budgets.get_budget(dept)` (skipping a department that somehow no longer resolves) instead of unpacking `self.budgets.budgets.items()` directly. `get_budget()` already triggers `_roll_if_due()` for that one department - the same public method `organization_summary()`/`over_budget_departments()`'s private `_roll_all_due()` wraps per-department, and the one other call site in this codebase that reads a single department's budget by name. No change to the threshold logic (`low_threshold`/`high_threshold`), the greedy donor/recipient matching, `reserve_pct`'s donor protection, `apply_reallocations()`, or `rebalance()` - the fix is entirely in which object the scoring loop reads.

### 🧪 Validation

New file `tests/test_strategy_rollover_before_propose.py`, three tests against the real `budgets`/`strategy` modules (no mocking, isolated `data/test_strategy_rollover_budgets*.json`):

1. The exact live false positive proven above: two departments on an already-elapsed daily period (95%/5% spend from the old period) produce zero proposals, not the stale $117.65 transfer.
2. `propose_reallocations()` itself performs the rollover as a side effect (both departments' `spent` reset to `0.0`, and a real `PeriodRollover` is logged for each) - proving the fix routes through the real rollover mechanism, not just suppresses the symptom.
3. A regression guard: two departments at 5%/95% utilization in their *current*, not-elapsed period still produce exactly the proposal checkpoint-era behavior already did (pinned to the same `$1,176.47` figure `tests/test_strategic_planning.py`'s own non-rollover test uses) - the fix narrows the stale-data case, it doesn't dampen a real, live shortfall.

Ran the new file individually (all three green) and twice back-to-back for idempotency (identical PASS output both runs). Ran the full `tests/test_*.py` suite (85 files including this new one) - 84 green, the one pre-existing `test_concurrent_first_creation.py` flake noted above, confirmed unrelated (reproduces identically with this session's changes stashed out). `python3 -m py_compile` clean on `strategy.py` and the new test file; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance, core, strategy, tools, llm_provider, visualization` clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

`strategy --apply`/the dashboard's strategy actions, and any direct `rebalance()` call, no longer act on a department's utilization from a budget period that has already elapsed but hasn't yet been touched by another read path - that department is now rolled into its new period (spend reset, a `PeriodRollover` logged) as part of `propose_reallocations()` itself, the same moment every other organization-wide budget read already does it, rather than being scored against stale numbers from a period that's effectively already over. A department whose period has *not* elapsed is completely unaffected - this only changes which numbers an elapsed-period department is scored against, not the thresholds, the greedy matching, or the reserve protection.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-100's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker` (including its own separate falsy-zero `recommended_deadline * 100 if ... else 500` line, still deliberately unfixed since the class remains unwired/dead), `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the `bug_fix` template's unapprovable `tech_lead` `approval_role`, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split, `rank_candidate()`'s `workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, the negation-handling residual limits (double negation, clause-spanning negation, sarcasm), and `agent_state.py`'s `available_agents(skill_required=...)` key-mismatch) - unchanged, still open.
- New, noticed but not chased this session: `tests/test_concurrent_first_creation.py` failed intermittently (1 run in 5 during this session's own full-suite run, and reproduced on a clean checkout with this session's changes stashed out, so it predates this checkpoint) - a threading-timing flake in the "many brand-new departments created concurrently" scenario, unrelated to budgets/strategy. Left uninvestigated: out of scope for a `strategy.py` fix, and not a new regression. A future session should treat this as its own "prove it live" starting point if it recurs.
- No new non-policy, self-contained gap beyond the item above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-101 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 17, 2026

## 🐛 CHECKPOINT 100: `approve_decision()`'S `recommended_deadline or 5.0` FALLBACK BILLED A LEGITIMATE 0-HOUR TASK AS A FABRICATED 5-HOUR ONE

Session opened with `HEAD` detached on checkpoint 99's commit (`0647e62`), one commit ahead of the locally-cached `main` ref - the same stale-ref shape checkpoints 53-99 have each hit. A real `git fetch origin main` showed `origin/main` already at `0647e62`, matching `HEAD` exactly: checkpoint 99 was already pushed, and the local `main` ref was purely this container's unrefreshed snapshot. Fast-forwarded (`git checkout main && git merge --ff-only 0647e62`); no push was needed for the reconciliation itself. Ran the full 82-file suite to confirm checkpoint 99 is intact before starting new work - all green; restored the two seed files and removed the two generated data files the run dirtied.

### 🐛 Proven live before touching anything

A background research fork surveyed `agent_decisions.py`, `agent_state.py`, `task_executor_v2.py`, `budgets.py`, `performance.py`, `departments.py`, `core.py`, `strategy.py`, `tools.py`, `main_v2.py`, `web_server.py`, `visualization.py`, `llm_provider.py`, and `workflows.py` for a fresh, non-policy correctness defect, with every standing policy item and every already-fixed bug from checkpoints 42-99 explicitly excluded. It converged on `budgets.py`'s `BudgetManager.approve_decision()`.

`DecisionResult.recommended_deadline` is documented as "hours from now" and is set by `agent_decisions.py`'s `decide()` to `context.estimated_hours` verbatim on both `execute` returns (`agent_decisions.py:298`, `:307`) - i.e. it's exactly the real `estimated_hours` a caller gave the task, never a placeholder. `submit_task()`/the CLI's `--hours` validation explicitly allow `0.0` (only negative values are rejected). But `approve_decision()` computed the labor charge as `(decision.recommended_deadline or 5.0) * cost_per_hour` - and Python's `or` treats `0.0` as falsy, so a task legitimately estimated at exactly 0 hours that also requires approval silently fell back to the 5.0h default instead of its real, correct 0.0h estimate.

Confirmed live, direct import, isolated `BudgetManager` (no mocking, no shared state), both the bridge method in isolation and the full real production call path:

```
# isolated approve_decision() call, recommended_deadline=0.0, cost_per_hour=210.0
approved: True reason: Expense approved
spent (should be 0.0 for a 0-hour task): 1050.0

# full path: real DepartmentHeadAgent("finance"), isolated registry/budget/capacity/analytics,
# task "Conduct a security compliance review of our financial systems", estimated_hours=0.0
# (estimate_complexity() scores it HIGH via "security"/"compliance" -> requires_approval()==True)
allocated: 20000 spent before: 0.0
status: completed
approved: True
spent after: 1050.0
```

A department was charged $1,050 (5h x $210/h) for a task declared, end to end, to need 0 hours.

Reaches the real production path: `task_executor_v2.py`'s `DepartmentHeadAgent._run_locked()` calls `self.budget_manager.approve_decision(decision, department=self.department, cost_per_hour=self.cost_per_hour, task_id=task_id)` whenever `decision.approval_required` is true - every real execute-with-approval task. Ruled out as not bugged: `request_expense()`'s own direct-charge path (the `approval_required=False` branch in `_run_locked()`) multiplies `estimated_hours * self.cost_per_hour` with no `or` fallback, so a 0-hour non-approval task was always billed correctly at $0 - only the `approve_decision()` bridge had the falsy-zero bug. `recommended_deadline` is `None` (not `0.0`) on `delegate`/`escalate` decisions, which never reach `approve_decision()` at all, so the `5.0` fallback itself is not dead code - it is reachable and correct for a genuinely-unset estimate, just wrongly reachable for a genuinely-zero one too. `agent_decisions.py:57`'s task-id mismatch, `must_approve_over_100k`, and `OrganizationDecisionMaker.approve_decision()`'s own separate `# mock cost` formula are pre-existing, already-excluded items, untouched here.

### 🔧 Fix

**`budgets.py`**: `approve_decision()`'s cost line now reads `hours = decision.recommended_deadline if decision.recommended_deadline is not None else 5.0` before multiplying by `cost_per_hour`, replacing the `(decision.recommended_deadline or 5.0)` falsy check with an explicit `is not None` check. The 5.0h default value itself, `request_expense()`, `reserve_funds()`/`commit_reservation()`/`release_reservation()`, and every other `BudgetManager`/`DepartmentBudget` method are untouched.

### 🧪 Validation

New file `tests/test_budget_zero_hour_approval.py`, three tests against the real `budgets`/`agent_decisions` (no mocking, isolated `data/test_budget_zero_hour_approval.json`):

1. The exact live false positive proven above: a `DecisionResult` with `recommended_deadline=0.0` and `approval_required=True` now charges exactly $0, not the $1,050 fallback.
2. A `DecisionResult` with `recommended_deadline=None` (a genuinely-unset estimate) still charges the 5.0h default - proving the fix narrows the falsy check rather than removing the fallback outright.
3. A normal truthy estimate (`3.0`) is charged exactly `3.0 * cost_per_hour`, unaffected by the fix.

Ran the new file individually (all three green) and twice back-to-back for idempotency (identical PASS output both runs). Ran the full `tests/test_*.py` suite (83 files including this new one) - zero failures. `python3 -m py_compile` clean on `budgets.py` and the new test file; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance, core, strategy, tools, llm_provider, visualization` clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

Any real approval-required `execute` decision whose task was estimated at exactly 0 hours (`decision.recommended_deadline == 0.0`) is now billed $0 for that approval, instead of a fabricated 5-hour charge (`5.0 * cost_per_hour`) against the department's budget. A decision with a genuinely unset `recommended_deadline` (`None` - i.e. one never set by `agent_decisions.decide()`'s normal paths) is unaffected and still falls back to the same 5.0h default as before. Every other estimated-hours value, zero or not, was already passed through correctly and is unaffected.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-99's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the `bug_fix` template's unapprovable `tech_lead` `approval_role`, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split, `rank_candidate()`'s `workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, the negation-handling residual limits from checkpoint 98 (double negation, clause-spanning negation, sarcasm), and `agent_state.py`'s `available_agents(skill_required=...)` key-mismatch) - unchanged, still open.
- New, noticed but not chased this session: `OrganizationDecisionMaker.approve_decision()` (`agent_decisions.py:326`) has its own, separate `decision.recommended_deadline * 100 if decision.recommended_deadline else 500` line with the identical falsy-zero shape as the bug fixed here - but that class is already on the standing policy list as unwired/dead code (nothing in production constructs or calls it), so it was deliberately left untouched rather than fixed as a drive-by. If `OrganizationDecisionMaker` is ever wired into a real call path, this sibling line should get the same `is not None` fix.
- No new non-policy, self-contained gap beyond the item above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-100 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 16, 2026

## 🐛 CHECKPOINT 99: `rank_candidate()`'S AFFINITY TERM AND `decide()`'S `affinity_diff` BOTH READ A CANDIDATE'S LEARNED PREFERENCES UNDER THE WRONG KEY, MAKING A 25%-WEIGHTED RANKING FACTOR DEAD WEIGHT IN EVERY REAL DELEGATION

Session opened already on `main`, matching `origin/main` exactly (`b325dde`) - no detached-HEAD/stale-ref reconciliation needed this time, the first session in this run's memory where that wasn't the first thing to do. Ran the full 81-file suite to confirm checkpoint 98 is intact before starting new work - all green; restored the two seed files and removed the two generated data files the run dirtied.

### 🐛 Proven live before touching anything

A background research fork surveyed `agent_decisions.py`, `agent_state.py`, `task_executor_v2.py`, `budgets.py`, `performance.py`, `departments.py`, `core.py`, `strategy.py`, `tools.py`, `main_v2.py`, `web_server.py`, `visualization.py`, and `llm_provider.py` for a fresh, non-policy correctness defect, with every standing policy item and every already-fixed bug from checkpoints 42-98 explicitly excluded. It converged on `agent_decisions.py`'s `AgentDecisionEngine.rank_candidate()` (nested inside `find_best_delegate()`) and the related `affinity_diff` computation inside `decide()`.

`DecisionContext.task_type` is always the *delegator's own* department - every `DecisionContext` ever built in production (`task_executor_v2.py:233`) sets `task_type=self.department`, never a real task category like `"code_review"` (the field's own docstring example). `learned_preferences` is only ever written keyed the same way - `self.agent_state.learn_preference(self.department, 0.3 if quality>=3.0 else -0.2)` in `_run_locked()` (`task_executor_v2.py:777`), i.e. keyed by whichever department actually executed the task, on itself. A delegation candidate always sits in a *different* department than the delegator (one head per department in this system - confirmed against `config.json`'s seven built-in department heads), so `candidate.learned_preferences.get(context.task_type, 0)` can never find a real entry: it misses every time and silently falls back to the hardcoded default `0`.

Confirmed live, direct import, isolated `AgentRegistry` (no mocking, no shared state):

```
support_pref=+0.9 sales_pref=-0.8 -> find_best_delegate() winner = support_head
support_pref=-0.8 sales_pref=+0.9 -> find_best_delegate() winner = support_head   # unchanged!
```

Swapping which candidate held the strong, real, recorded self-affinity didn't move the winner at all - `affinity = (candidate.learned_preferences.get(context.task_type, 0) + 1) / 2` evaluated to a constant `0.5` for both candidates both times, so the 25%-weighted "3. Affinity for task type" ranking factor rank_candidate()'s own comment lists contributed nothing, ever, to a real decision. The identical key mismatch corrupts `decide()`'s should_execute()=False delegation branch too: `affinity_diff = delegate.learned_preferences.get(context.task_type, 0) - self.agent.learned_preferences.get(context.task_type, 0)` always evaluated to `0 - (delegator's own self-affinity)` - a number that happens to look plausible in the reasoning string (`"Delegating to X who has higher affinity (0.9 difference)"`) but is not a comparison against the delegate actually chosen at all.

Reaches the real production delegation path both ways: `find_best_delegate()` is called from `decide()` on both the `can_execute()==False` branch and the `should_execute()==False` branch - every real task a department head can't or shouldn't execute itself. Ruled out as already covered: `rank_candidate()`'s *`workload_factor`* ranking-quality note (a different term, still an open standing policy item, untouched here) and every item in checkpoints 42-98's Next Steps.

### 🔧 Fix

**`agent_decisions.py`**: `rank_candidate()`'s affinity line (`candidate.learned_preferences.get(context.task_type, 0)`) now reads `candidate.learned_preferences.get(candidate.profile.department, 0)` - the candidate's own department, the same question `self.agent`'s own affinity elsewhere in this file already correctly answers by reading `self.department` (which `context.task_type` happens to equal, for whoever currently holds the task). `decide()`'s `affinity_diff` line changed the same way for its `delegate` term (`delegate.learned_preferences.get(delegate.profile.department, 0)`); its `self.agent` term was already correct and is untouched. No change to the ranking weights (`0.35/0.2/0.25/0.15/0.05`), the `> 0.5` acceptance threshold, `skill_match`, `coverage`, `workload_factor`, `trust`, `should_execute()`, `can_execute()`, or anything in `task_executor_v2.py`.

### 🧪 Validation

New file `tests/test_delegate_affinity_own_department.py`, three tests against the real `agent_decisions`/`agent_state` (no mocking, isolated `AgentRegistry` data files):

1. The exact live false-negative proven above: two otherwise-identical candidates, differing only in their own recorded self-affinity, with the *weaker* one registered first (so a tie - the pre-fix, always-0.5 shape - would resolve to it via `max()`'s first-occurrence tie-break). The real higher-self-affinity candidate wins regardless of registration order, both ways after swapping which one holds the strong value.
2. A decoy candidate with a strong positive entry planted under the *delegator's* department (the old buggy key) but nothing under its own, against a real candidate with a strong positive entry under its own department - the real one must win; the decoy's planted value must never be read.
3. `decide()`'s `affinity_diff` reasoning string, pinned to the exact expected value (`1.6`, from a delegate's real `+0.7` self-affinity minus the delegator's `-0.9`) and asserted *not* to equal the old bug's value (`0.9`, from `0` minus the delegator's `-0.9`).

Ran the new file individually (all three green) and twice back-to-back for idempotency (byte-identical output both runs). Ran the full `tests/test_*.py` suite (82 files including this new one) - zero failures. `python3 -m py_compile` clean on `agent_decisions.py` and the new test file; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance, core, strategy, tools, llm_provider, visualization` clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json` after every run, per CLAUDE.md.

A methodological note for future sessions, not a code change: the first live-proof pass in this session used the default `AgentRegistry()` (no `data_file` argument) for a throwaway `python3 -c` repro, which - like any real `register()`/`learn_preference()` call - immediately persisted to the *real*, tracked `data/agent_states.json`. That transiently broke `tests/test_web_server.py`'s escalation test (a stray `sales_head` entry with a fabricated profile got written to the seed file and picked up by that test's shared, non-isolated registry singleton), which looked at first like a regression from this fix. `git checkout -- data/agent_states.json` before re-running confirmed it wasn't: the fix alone, verified against an isolated `data_file`, left the full suite green. Any future ad hoc live-proof script against this registry should pass an isolated `data_file` (or write under `/tmp`) from the start, never the bare default constructor.

### Behavior change: yes, named here per CLAUDE.md

Any real delegation where at least one candidate has accumulated a real, nonzero self-affinity (i.e. has previously executed at least one task directly, recording `learn_preference(self.department, ...)` on itself) now scores that candidate's affinity term from their real value instead of a constant `0.5` - a candidate who has thrived in their own department's work (positive recorded affinity) now ranks higher on this factor than one who has struggled (negative), all else equal; previously every candidate scored identically here regardless. `decide()`'s delegation reasoning string's `"(N.N difference)"` affinity figure now reflects the actual delegate's own recorded affinity minus the delegator's, instead of `0` minus the delegator's. No change to any candidate with no recorded self-affinity yet (new agents, or agents that have only ever delegated, never executed) - they still score the same `0.5`/`0` default as before, since the default itself is unchanged.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-98's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the `bug_fix` template's unapprovable `tech_lead` `approval_role`, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split, `rank_candidate()`'s *`workload_factor`* ranking-quality note (distinct from this session's `affinity` fix), `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, the negation-handling residual limits from checkpoint 98 (double negation, clause-spanning negation, sarcasm), and `agent_state.py`'s `available_agents(skill_required=...)` key-mismatch) - unchanged, still open.
- New, noticed but not chased this session: `decide()`'s *other* two `learned_preferences.get(context.task_type, ...)` reads (lines near the final two `DecisionResult` returns, in the `reasoning` f-strings for `self.agent`'s own forced-execution and normal-execution cases) are **not** bugged - `context.task_type` really does equal `self.department` for whichever agent currently holds the task, so those two remain correct as-is and were deliberately left untouched.
- No new non-policy, self-contained gap beyond the items above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-99 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 15, 2026

## 🐛 CHECKPOINT 98: `estimate_hours()`/`estimate_complexity()`/`estimate_urgency()` HAD NO NEGATION HANDLING - "NOT URGENT" STILL SCORED AS URGENT

Session opened with the local `main` ref behind `origin/main`'s detached-work state again (the stale-ref shape checkpoints 53-97 have each hit, most recently described in checkpoint 97's own opening): `HEAD` was detached two commits ahead of the cached `main` branch, on checkpoint 97's commit (`632bd79`). A real `git fetch origin main` showed `origin/main` already at `632bd79` too - checkpoints 96 and 97 were already pushed; the local `main` ref was purely this container's unrefreshed snapshot, same reconciliation as every prior session. Fast-forwarded (`git checkout main && git merge --ff-only 632bd79`); push was a no-op, confirming `origin/main` already matched. Ran the full 80-file suite to confirm checkpoints 96/97 are intact before starting new work - all green; restored the two seed files and removed the two generated data files the run dirtied.

### 🐛 Proven live before touching anything

A background research fork surveyed the codebase for a fresh, non-policy correctness defect, starting from checkpoint 97's own flagged-but-deferred candidate: checkpoint 97 fixed `estimate_hours()`/`estimate_complexity()`/`estimate_urgency()`'s substring-containment bug (`"typo"` inside `"typography"`) with `\b`-bounded regex patterns, but explicitly noted in its Next Steps that the tiers still have "no negation handling - `'not urgent'`, `'non-critical'`, `'isn't blocking'` etc. still match `HIGH_URGENCY_KEYWORDS`'s real standalone words... because the words genuinely are present, just negated," and deferred it as "a different, harder problem."

Confirmed live, direct import, no mocking, before this fix:

```
>>> DepartmentManager.estimate_urgency("This is not urgent, take your time")
0.9                                                           # HIGH - the task says the opposite
>>> DepartmentManager.estimate_urgency("This is a non-critical fix, no rush")
0.9                                                           # HIGH
>>> DepartmentManager.estimate_urgency("This isn't blocking anything, whenever is fine")
0.9                                                           # HIGH
>>> DepartmentManager.estimate_complexity("This is not a major overhaul, just a small tweak")
0.9                                                           # HIGH
>>> DepartmentManager.estimate_hours("No platform migration needed here")
16.0                                                           # HIGH_EFFORT_HOURS
```

Reaches the exact same real call path checkpoint 97 documented: `estimate_hours()` feeds `main_v2.py:72`'s default `--hours`, which becomes the budget charge; `estimate_complexity()`/`estimate_urgency()` feed `task_executor_v2.py`'s `decide_on_task()`, driving `cannot_execute_alone`, `requires_approval()`'s complexity trigger, and `should_execute()`'s urgency branch. A task explicitly described as *not* urgent, *non*-critical, needing *no* migration, and *not* a major overhaul was billed, gated, and routed exactly as if it were urgent, critical, a migration, and an overhaul. Notably, `LOW_URGENCY_KEYWORDS` already lists `"not urgent"` and `"no hurry"` as their own LOW-urgency phrases (and `LOW_COMPLEXITY_KEYWORDS` already has `"tweak"`) - they were simply unreachable, because `HIGH_URGENCY`'s bare `"urgent"`/`"blocking"`/`"critical"` word match ran first and returned before LOW was ever checked.

Scope check against CLAUDE.md's "leave policy questions to the owner": this is not a threshold or vocabulary judgement call - the tier values, keyword lists, and `>`/`<=` cutoffs are all unchanged. It's the same class of fix as checkpoint 97's own `\b`-boundary correction: an occurrence that shouldn't count as a real match of its tier. The genuinely hard, judgement-laden parts of negation (double negation, sarcasm, negation whose scope spans a clause boundary) are deliberately left unhandled and named below, not quietly mishandled.

### 🔧 Fix

**`departments.py`**: added `_NEGATION_WORDS` (a fixed set of literal negation cues - `"not"`, `"non"`, `"no"`, `"never"`, `"isn't"`, `"doesn't"`, `"won't"`, `"without"`, `"lacking"`, and their contraction variants), `_is_negated(desc_lower, match_start)`, and `_matches_non_negated(pattern, desc_lower)`. `_is_negated()` looks at the text before a match, **clause-bounded** (stops at the nearest `. , ; : ! ?` so negation in an earlier clause - `"Not sure about scope, but this platform migration is critical"` - can't suppress a real match in a later one) and **word-windowed** (the last 4 words of that clause, not just the immediately-adjacent token, so `"not a major overhaul"` and `"no platform migration needed"` are caught, not only `"not overhaul"`/`"no migration"`). `estimate_hours()`/`estimate_complexity()`/`estimate_urgency()` now call `_matches_non_negated()` instead of `pattern.search()` for both their HIGH and LOW tier checks, so a negated match of either tier is skipped and the next check (LOW, then DEFAULT) runs on what's left - no change to the tier values, keyword lists, `approval_level_for_complexity()`, `route_task()`, or `infer_required_skills()`.

### 🧪 Validation

New file `tests/test_negation_keyword_tiers.py`, five tests against the real `departments` module (no mocking):

1. The exact live false positives proven above no longer return their wrong HIGH value.
2. Once HIGH is correctly suppressed, each case resolves to the real LOW signal already present in the same text (`"not urgent"`/`"no rush"`/`"whenever"`/`"tweak"`) - proving the fix makes the tier design's own existing LOW phrases reachable, not just removing a wrong answer.
3. A negated match with no other keyword present falls through all the way to DEFAULT (`1.0`h), never a fabricated tier.
4. Every real, un-negated keyword match checkpoint 97 pinned (`"urgent"`, `"platform migration"`, `"security overhaul"`, `"typo"`) is unaffected.
5. Negation does not cross a clause boundary - `"Not sure about scope, but this platform migration is critical"` still returns the real HIGH values for both `estimate_hours()` and `estimate_urgency()`.

Ran the new file individually (all five green) and twice back-to-back for idempotency (byte-identical output both runs). Ran the full `tests/test_*.py` suite (81 files including this new one) - zero failures. `python3 -m py_compile` clean on every top-level module and the new test file; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance, core, strategy, tools, llm_provider, visualization` clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

A task description where a HIGH- or LOW-tier keyword is immediately preceded (within the same clause, within 4 words) by a literal negation cue (`"not"`, `"non"`, `"no"`, `"never"`, `"isn't"`, `"doesn't"`, `"won't"`, `"without"`, `"lacking"`/`"lacks"`/`"lack"`, and their contraction spellings) no longer counts that occurrence toward that tier - it falls through to the next tier's check (LOW, then DEFAULT) exactly as if the keyword weren't there, and any other real, un-negated keyword in the same description is still found normally. Negation that crosses a clause boundary (separated by `. , ; : ! ?`), spans more than 4 words, or is doubled/sarcastic is unaffected by this fix - those cases keep today's existing (potentially wrong) behavior, same as before. No change to any description with no negation cue in it.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-97's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the `bug_fix` template's unapprovable `tech_lead` `approval_role`, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split, `rank_candidate()`/`workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, and `agent_state.py`'s `available_agents(skill_required=...)` key-mismatch) - unchanged, still open.
- New, noticed but not chased this session: `_is_negated()`'s 4-word window and clause-boundary stop are a deliberately conservative heuristic, not real NLP. Known residual gaps, left exactly as checkpoint 97 left its own residual negation note: double negation (`"not un-urgent"`), negation whose scope spans a clause the cue isn't literally in on the "wrong" side of this heuristic's boundary choice, and sarcasm/implicature (`"oh sure, no rush at all"` meaning the opposite) are all unhandled by design. If a real false case surfaces from production descriptions, widening `_NEGATION_WORDS` or the window is a one-line change; redesigning the boundary logic itself would need a real tokenizer, not a quick fix.
- No new non-policy, self-contained gap beyond the residual negation notes above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-98 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 14, 2026

## 🐛 CHECKPOINT 97: `estimate_hours()`/`estimate_complexity()`/`estimate_urgency()` MATCHED KEYWORDS AS SUBSTRINGS, FLAGGING "TYPOGRAPHY" AS A TYPO FIX AND "IMMIGRATION" AS A PLATFORM MIGRATION

Session opened with `HEAD` detached on checkpoint 96's commit (`1a20ec8`), one commit ahead of the locally-cached `main` ref - the same stale-ref shape checkpoints 53-95 have each hit. A real `git fetch origin main` showed `origin/main` already at `1a20ec8`, matching `HEAD` exactly: checkpoint 96 was already pushed, and the local `main` ref was purely this container's unrefreshed snapshot. Fast-forwarded (`git checkout main && git merge --ff-only 1a20ec8`); no push was needed for the reconciliation itself. Ran the full 80-file suite to confirm checkpoint 96 is intact before starting new work - all green; restored the two seed files and removed the two generated data files the run dirtied.

### 🐛 Proven live before touching anything

A background research fork surveyed every top-level module for a fresh, non-policy correctness defect, with all of checkpoints 42-96's ruled-out/standing-policy items (listed in checkpoint 96's Next Steps) explicitly excluded. It converged on `departments.py`'s `estimate_hours()`, `estimate_complexity()`, and `estimate_urgency()` (lines 194-252 before this fix).

`route_task()` and `infer_required_skills()` were already fixed in checkpoint 38 to match their keyword vocabularies with `\b`-bounded regexes instead of plain substring containment, after "Build a thing" was found to falsely require `ui_design` because `"build"` contains `"ui"`. The three effort/complexity/urgency estimators next to them were left on the old substring check, on a documented claim (departments.py's block comment, now corrected) that their keywords are "long enough that an accidental substring hit is implausible." That claim is false for ordinary English:

- `"typo"` (`LOW_EFFORT_KEYWORDS`/`LOW_COMPLEXITY_KEYWORDS`) is a substring of **"typography"** and **"typology"**.
- `"migration"` (`HIGH_EFFORT_KEYWORDS`/`HIGH_COMPLEXITY_KEYWORDS`) is a substring of **"immigration"**.

Confirmed live, direct import, no mocking, before the fix:

```
>>> DepartmentManager.estimate_hours("Update the typography and font sizes across the marketing site")
0.5                                                                      # should be 1.0 (DEFAULT)
>>> DepartmentManager.estimate_hours("Review the new immigration policy document for the support team")
16.0                                                                     # should be 1.0 (DEFAULT)
>>> DepartmentManager.estimate_complexity("Update the typography and font sizes across the marketing site")
0.2                                                                      # should be 0.5 (DEFAULT)
>>> DepartmentManager.estimate_complexity("Review the new immigration policy document for the support team")
0.9                                                                      # should be 0.5 (DEFAULT)
```

Both functions run on every real task's live description on the production call path, not a side path: `estimate_hours()` feeds `main_v2.py:72`'s default `--hours`, which becomes the budget charge; `estimate_complexity()`/`estimate_urgency()` feed `task_executor_v2.py:170/182`'s `decide_on_task()`, which drives `cannot_execute_alone`, `requires_approval()`'s complexity trigger, and `should_execute()`'s urgency branch (checkpoints 24/39 wired these to read real, varying values). A design-system task about typography was silently billed and measured as a trivial 0.5h typo fix; a support/policy-review task about immigration was silently treated as a 16-hour, approval-gated platform migration - neither task mentions a typo or a migration. Same bug shape as checkpoint 38, in the three sibling functions checkpoint 38 didn't touch.

Candidates ruled out by the research fork, for the record: `agent_state.py`'s `AgentRegistry.available_agents(skill_required=...)` affinity no-op (already flagged last session as an owner policy call, excluded per instructions); negation handling for the urgency tiers (e.g. `"not urgent"` still matches `HIGH_URGENCY_KEYWORDS`'s `"urgent"` even after this fix, since `"urgent"` is a real standalone word inside that phrase) - a different, harder semantic problem, explicitly out of scope for this substring-boundary fix and left as a Next Step below.

### 🔧 Fix

**`departments.py`**: added `_keyword_pattern()`, the same `\b`-bounded-alternation builder `_SKILL_KEYWORD_PATTERN` already uses, and six module-level compiled patterns (`_HIGH_EFFORT_PATTERN`, `_LOW_EFFORT_PATTERN`, `_HIGH_COMPLEXITY_PATTERN`, `_LOW_COMPLEXITY_PATTERN`, `_HIGH_URGENCY_PATTERN`, `_LOW_URGENCY_PATTERN`) - one per keyword tier. `estimate_hours()`/`estimate_complexity()`/`estimate_urgency()` now call `.search()` against the matching compiled pattern instead of `any(kw in desc_lower for kw in ...)`. Corrected the stale block comment that claimed substring matching was safe for these tiers. No change to the keyword lists themselves, the tier values, `approval_level_for_complexity()`, `route_task()`, or `infer_required_skills()`.

### 🧪 Validation

New file `tests/test_estimate_keyword_boundaries.py`, four tests against the real `departments`/`main_v2` (no mocking):

1. The exact false positives proven above (`"typography"`, `"immigration"`, plus `"typology"`) no longer trip the wrong tier for `estimate_hours()`/`estimate_complexity()`.
2. Real standalone keyword matches (`"typo"`, `"migration"`, `"refactor"`, `"rename"`, `"asap"`/`"outage"`, `"no rush"`/`"whenever"`) are preserved across all three functions - the fix closes false positives without losing true positives.
3. Multi-word phrase keywords (`"copy change"`, `"no hurry"`) still match as whole phrases under the `\b`-bounded pattern.
4. A live `main_v2.submit_task()` call (no explicit `--hours`, isolated tempdir with the real `config.json`) for a typography-description task persists `estimated_hours: 1.0`, not the old false-positive `0.5` - proving the fix through the actual CLI call path, not just the unit function.

Ran the new file individually (all four green) and twice back-to-back for idempotency (byte-identical output both runs). Ran the full `tests/test_*.py` suite (80 files including this new one) - zero failures. `python3 -m py_compile` clean on every top-level module and the new test file; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance, core, strategy, tools, llm_provider, visualization` clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

Task descriptions that merely *contain* a tier keyword as a substring of a longer, unrelated word (`"typography"`, `"typology"`, `"immigration"`, and any other English word that happens to contain `"typo"`, `"migration"`, `"redesign"`, `"overhaul"`, `"rewrite"`, `"rearchitect"`, `"platform"`, `"architecture"`, `"security"`, `"compliance"`, `"scale"`, `"refactor"`, `"integration"`, `"small"`, `"minor"`, `"tweak"`, `"trivial"`, `"rename"`, `"urgent"`, `"asap"`, `"emergency"`, `"critical"`, `"immediately"`, `"outage"`, `"blocking"`, `"hotfix"`, `"deadline"`, `"whenever"`, `"eventually"`) now get the `DEFAULT` hours/complexity/urgency instead of the falsely-triggered tier. A task whose description contains the keyword as a real standalone word, or one of the listed multi-word phrases, is completely unaffected - same tier, same value, as before. No change to `route_task()`, `infer_required_skills()`, `approval_level_for_complexity()`, or anything downstream of a correctly-estimated value.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-96's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()` zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the `bug_fix` template's unapprovable `tech_lead` `approval_role`, `DecisionResult.decision`'s dead `"reject"` branch, `web_server.py`'s `_task_summary()` list/detail split, `rank_candidate()`/`workload_factor` ranking-quality note, `departments.py`'s `get_staff_count()`/`get_staff_range()` band-mismatch note, and `agent_state.py`'s `available_agents(skill_required=...)` key-mismatch) - unchanged, still open.
- New, noticed but not chased this session: the urgency tiers have no negation handling - `"not urgent"`, `"non-critical"`, `"isn't blocking"` etc. still match `HIGH_URGENCY_KEYWORDS`'s real standalone words (`"urgent"`, `"critical"`, `"blocking"`) even after this fix, because the words genuinely are present, just negated. This is a different, harder problem (semantic negation, not substring boundaries) - worth a real NLP-lite negation scan as a future owner-prioritized increment, not a one-line fix like this session's.
- No new non-policy, self-contained gap beyond the negation note above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-97 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 13, 2026

## 📊 CHECKPOINT 96: `show_status()` DROPPED ESCALATED AND FAILED TASKS FROM ITS OWN COUNT, LEAVING THE TOTAL UNRECONCILED

Session opened clean on `main`, up to date with `origin/main` at `fcb9c8c` (checkpoint 95) - no stale-ref reconciliation needed this time. Ran the full 78-file suite to confirm checkpoint 95 is intact before starting new work - all green; restored the two seed files and removed the two generated data files the run dirtied.

### 🐛 Proven live before touching anything

A background research fork was sent looking for a fresh, non-policy correctness defect, with checkpoint 95's own list of ruled-out/standing-policy items excluded so they wouldn't be re-proposed. It surveyed every top-level module and converged on `main_v2.py`'s `show_status()` (lines 282-297 before this fix).

A task's `status` field (`_task_status_for_result()`, main_v2.py:91-103) takes one of four values: `"queued"`, `"completed"`, `"escalated"`, `"failed"`. `show_status()`'s `stats` dict counted only two of them:

```python
stats = {
    "total": len(tasks),
    "queued": len([t for t in tasks if t["status"] == "queued"]),
    "completed": len([t for t in tasks if t["status"] == "completed"]),
}
```

`web_server.py`'s `build_status_payload()` - whose own docstring says it "Mirrors `main_v2.show_status()`" - already computed all four keys (plus `total`) from the exact same task list, proving the right numbers and the right shape already existed one file away; `show_status()` simply never asked for them.

Confirmed live, direct import, no mocking, isolated tempdir with the real `config.json`: drained `engineering`'s budget to $0, submitted two tasks to it, ran `process_tasks()` so both were escalated through the real budget-denial path (not injected):

```
REAL STATUSES ON DISK: ['escalated', 'escalated']
----- show_status() output (before fix) -----
Total Tasks          2
Queued               0
Completed            0
```

Two real escalations - this system's own budget-safety gate doing exactly what it's supposed to do - were completely invisible in the primary CLI status view: `2 = 0 + 0` with no third line and no indication anything happened to the other two tasks. A human running `status` saw a total that didn't reconcile with queued+completed and had no clue why. Same shape as this project's named "signature bug" (budget escalations hidden behind "completed"-equivalent reporting, checkpoints 27/28/34/36) and the repeated "computed in one place, dropped before reaching a human" pattern (checkpoints 72/88/90/94/95) - except here the correct computation was already sitting in the sibling function, so there was no ambiguity about what to copy.

Candidates ruled out by the research fork, for the record: `agent_state.py`'s `available_agents(skill_required=...)` sort-key vocabulary mismatch (real but unreachable - the one production caller never passes `skill_required`, an already-documented, deliberately single-skill test/one-off path); `departments.py`'s `route_task()` `max(scores.values())` on a theoretically-empty `departments` dict (no config state in this repo produces that today - a config-authoring risk, not a demonstrated bug, same shape as checkpoint 95's own `get_staff_count()`/`get_staff_range()` note); nothing else in `budgets.py`, `workflows.py`, `performance.py`, `agent_decisions.py`, `tools.py`, `core.py`, `strategy.py`, or `visualization.py` produced a fresh, self-contained correctness gap this pass.

### 🔧 Fix

**`main_v2.py` `show_status()`**: `stats` now also counts `"escalated"` and `"failed"` (identical list-comprehension shape to the existing two keys), and prints an `Escalated` / `Failed` line for each - the exact same five keys and counting logic `build_status_payload()` already uses, so the two views can no longer silently drift on what a status means. `queued`/`completed`'s own counting, and every other section of `show_status()` (LLM provider, departments, budget/capacity, over-budget flag), are untouched.

### 🧪 Validation

New file `tests/test_status_escalated_failed_counts.py`, three tests against the real `main_v2`/`web_server` (no mocking):

1. `show_status()` counts two tasks real-escalated through the live budget-denial path (not injected) - `Escalated` reads `2`, and `Total Tasks` reconciles exactly with `Queued + Completed + Escalated + Failed`.
2. A `"failed"` task (injected directly into `tasks.json`, the same idiom several existing tests use, since the only *live* path to `"failed"` is a worker-thread crash) is counted correctly alongside a real completed one.
3. A full four-status mix (`queued`, `completed`, `escalated`, `failed`) is run through both `main_v2.show_status()`'s printed output and `web_server.build_status_payload()`, and every one of the five counts is asserted equal between the two - pinning the actual invariant this fix restores: the sibling views can't drift apart on what a status means.

Ran the new file individually (all three green) and twice back-to-back for idempotency (identical computed counts both runs; only non-deterministic event-trace timestamps differed, as expected). Ran the full `tests/test_*.py` suite (79 files including this new one) - zero failures. `python3 -m py_compile` clean on `main_v2.py`, `web_server.py`, the new test file, and every other top-level module; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance, core, strategy, tools, llm_provider, visualization` clean. Re-ran a real CLI `submit`/`process`/`status` cycle in an isolated temp directory with the real `config.json` to confirm the overwhelmingly common (nothing escalated, nothing failed) case prints `Escalated 0` / `Failed 0` and is otherwise byte-for-byte unchanged. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

`show_status()` now prints two additional lines, `Escalated` and `Failed`, with real counts - on top of the existing `Total Tasks`/`Queued`/`Completed` lines, which are computed exactly as before and unchanged in value. Any task queue with at least one escalated or failed task will now show that in the CLI's `status` command where it previously showed nothing; a queue with none of either (the common case today, since no caller currently drives tasks to those statuses in day-to-day use beyond the budget/capacity gates checkpoints 27/28/34/36 added) prints `Escalated 0` / `Failed 0` and is otherwise identical. No change to `/api/status`, `build_status_payload()`, or `static/dashboard.html` - those already had the correct counts; no change to `list`/`show`/task persistence.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-95's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, checkpoint 91's `bug_fix` template's unapprovable `tech_lead` `approval_role`, `DecisionResult.decision`'s dead `"reject"` branch, and `web_server.py`'s `_task_summary()` list/detail split) - unchanged, still open.
- Checkpoint 93's `rank_candidate()`/`workload_factor` ranking-quality note, and checkpoint 95's `departments.py` `get_staff_count()`/`get_staff_range()` band-mismatch note, remain open; both still ranking-quality/config-authoring questions, not correctness bugs.
- New, noticed but not chased this session: `agent_state.py`'s `AgentRegistry.available_agents(skill_required=...)` ranks candidates by `learned_preferences.get(skill_required, 0)`, but `skill_required` is a skill tag (e.g. `"architecture"`) while `learned_preferences` is keyed by `task_type` (e.g. `"bug_fix"`) - the affinity tiebreak is structurally a no-op whenever this parameter is actually passed. Not chased because the one production caller (`find_best_delegate()`) never passes `skill_required`, so there's no live caller to show a wrong real-world outcome - worth either retiring the parameter's affinity tiebreak or wiring a real skill-keyed preference store, as an owner call.
- No new non-policy, self-contained gap beyond the `available_agents(skill_required=...)` note above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-96 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 12, 2026

## 🏆 CHECKPOINT 95: `get_top_performers("cost"/"success", ...)` RANKED AGENTS CORRECTLY AND THEN REPORTED A FABRICATED 0 FOR EVERY ONE OF THEM

**Session opened on a detached `HEAD`, three commits ahead of the local `main` ref** - the same stale-cached-ref shape checkpoints 53-94 have each hit. A real `git fetch origin main` showed `origin/main` already at `c74b0ce`, matching `HEAD` exactly: checkpoint 94 was already pushed, and the local `main` ref was purely this container's unrefreshed snapshot from clone time. Fast-forwarded (`git checkout main && git merge --ff-only origin/main`); no push needed for the reconciliation. Ran the full 77-file suite to confirm checkpoint 94 is intact before starting new work - all green; restored the two seed files and removed the two generated data files the run dirtied.

### 🐛 Proven live before touching anything

A background research fork was sent looking for a fresh, non-policy correctness defect, with checkpoint 94's two ruled-out candidates (the `workload_factor` ranking-quality note, `_task_summary()`'s list/detail split) explicitly excluded so they wouldn't be re-proposed. It surveyed every top-level module against the git log and converged on `performance.py`'s `PerformanceAnalytics.get_top_performers()` - a public method with four documented metric branches (`"quality"`, `"speed"`, `"cost"`, `"success"`), but only ever called with `"quality"` anywhere in this codebase (`web_server.py:136`, `generate_report()`'s own internal call) and never once tested with the other three.

Before this fix, the value each entry reported was computed as:

```python
return [(a.name, getattr(a, f"avg_{metric}", 0) if metric != "speed" else a.avg_duration_hours)
        for a in ranked[:limit]]
```

`"quality"` happens to match a real attribute (`avg_quality`). `"speed"` was hand-cased to `avg_duration_hours` because `AgentMetrics` has no `avg_speed`. But `"cost"` and `"success"` were never hand-cased, and `AgentMetrics` has no `avg_cost` or `avg_success` either - the real fields are `cost_per_task` and `success_rate`. `getattr()`'s `default=0` silently covered the miss. The *ranking* itself was correct the whole time (`sorted(agents, key=lambda a: a.cost_per_task)` / `a.success_rate` - both read the real field directly), so this wasn't a sort bug; it was a reporting bug sitting right next to a correct sort, which is exactly the shape that hides from casual testing.

Confirmed live, direct import, no mocking, isolated `data_file`, three agents with deliberately distinct real values:

```
Real cost_per_task: {'Cheap Agent': 10.0, 'Mid Agent': 50.0, 'Expensive Agent': 200.0}
get_top_performers("cost", 3)    -> [('Cheap Agent', 0), ('Mid Agent', 0), ('Expensive Agent', 0)]
get_top_performers("success", 3) -> [('Cheap Agent', 0), ('Mid Agent', 0), ('Expensive Agent', 0)]
```

Correct names, correct order, every value a lie: a caller reading `get_top_performers("cost", ...)` would see three agents tied at $0 - indistinguishable from "no cost data exists" - when real, varying cost data was sitting on each `AgentMetrics` object the whole time. Same shape as checkpoint 88's `avg_cost_per_task`/`avg_completion_time_hours` gap and the `bottleneck_department` fix inside checkpoint 93's own session: a real value computed and already reachable, dropped one hop before a human would see it - just this time by a wrong attribute-name guess instead of a missing assignment.

Candidates ruled out by the research fork, for the record: nothing else in `agent_state.py`, `agent_decisions.py`, `agent_loop.py`, `budgets.py`, `core.py`, `main_v2.py`, `strategy.py`, `task_executor_v2.py`, `tools.py`, `visualization.py`, `web_server.py`, `workflows.py`, `llm_provider.py`, or `static/dashboard.html` produced a provable correctness gap this pass - `departments.py`'s `get_staff_range()`/`staff_range` band (checkpoint 91) and `performance.py`'s own `get_quality_trend()`/`bottleneck_department` (checkpoints 94/93) are already wired through; `get_staff_count()` and `get_staff_range()` can disagree in principle (a department's flat `staff` number need not sit inside its head's declared band) but no config entry in this repo actually does, so there was no live case to show a wrong number - a config-authoring risk to flag, not a demonstrated bug.

### 🔧 Fix

**`performance.py`**: `get_top_performers()` now looks up a fixed `_METRIC_ATTR` class-level dict (`{"quality": "avg_quality", "speed": "avg_duration_hours", "cost": "cost_per_task", "success": "success_rate"}`) instead of guessing `f"avg_{metric}"` and silently defaulting to `0` on a miss. The four `if/elif` ranking branches (and their sort direction - ascending for cost/speed, descending for quality/success) are untouched; only the value each tuple reports changed. An unrecognized `metric` string still returns `[]` exactly as before (that branch returns early and never reaches the lookup).

### 🧪 Validation

New file `tests/test_top_performers_metric_value.py`, four tests against the real `PerformanceAnalytics` (no mocking, isolated `data/test_top_performers_metrics.json`):

1. `get_top_performers("cost", 3)` on three agents with real, distinct `cost_per_task` (10.0/50.0/200.0) returns them in the correct ascending order with each one's *real* value - not just "nonzero," cross-checked field-by-field against the live `AgentMetrics` objects.
2. `get_top_performers("success", 3)` likewise for `success_rate`, including asserting the one agent with a real failure reports strictly less success than the two agents with none - pinning that a real difference actually shows up, not just three equal non-zero numbers.
3. `"quality"` and `"speed"` - the two metrics that already worked - are pinned unchanged against the live attributes, so the fix provably didn't alter the paths that were already correct.
4. An unrecognized metric name still returns `[]`, pinning that switching the lookup from an f-string guess to a dict didn't turn a bad metric name into a `KeyError`.

Ran the new file individually (all four green) and twice back-to-back for idempotency (byte-identical stdout both runs). Ran the full `tests/test_*.py` suite (78 files including this new one) - zero failures. `python3 -m py_compile` clean on every top-level `.py` file and the new test file; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance, core, strategy, tools, llm_provider, visualization` clean. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json`/`data/test_top_performers_metrics.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

`get_top_performers("cost", ...)` and `get_top_performers("success", ...)` now report each agent's real `cost_per_task`/`success_rate` instead of a fabricated `0` for every entry. No existing caller in this codebase passes either metric today (both are dead branches in practice, reachable only by a future web route, CLI flag, or test that asks for them) - so this session changes no currently-observable output, but fixes the value any such future caller would get. `get_top_performers("quality", ...)` and `get_top_performers("speed", ...)` - the two paths every real caller uses today - are provably unchanged.

### 📝 Next Steps

- All standing policy-question items from checkpoints 42-94's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, checkpoint 91's `bug_fix` template's unapprovable `tech_lead` `approval_role`, `DecisionResult.decision`'s dead `"reject"` branch, and `web_server.py`'s `_task_summary()` list/detail split) - unchanged, still open.
- Checkpoint 93's `rank_candidate()`/`workload_factor` ranking-quality note remains open; still a ranking-quality question, not a correctness bug.
- New, noticed but not chased this session: `departments.py`'s `get_staff_count()` (reads `config.json`'s flat `departments.<dept>.staff`) and `get_staff_range()` (reads `config.json`'s `agents.<dept>_head.staff_range`) are two independent numbers with no validation tying them together - a department whose `staff` sits outside its own head's declared `staff_range` band would silently use the out-of-band flat number wherever `get_staff_count()` is read, with nothing to flag the mismatch. No config entry in this repo currently disagrees, so there's no live case to point to yet - worth either a startup-time consistency check or an owner call on which number should win if they ever diverge.
- No new non-policy, self-contained gap beyond the `get_staff_count()`/`get_staff_range()` note above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-95 each did, wire a consumer to `get_top_performers("cost"/"success", ...)` if the owner wants one (dashboard panel or CLI flag), or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 11, 2026

## 📉 CHECKPOINT 94: AN ESCALATED-AFTER-ATTEMPTING TASK'S METRICS AND STAFFING CAPACITY WERE COMPUTED, RECORDED, AND THEN DROPPED

**Session opened on a detached `HEAD`, two commits ahead of the local `main` ref** - the same stale-cached-ref shape checkpoints 53-93 have each hit. A real `git fetch origin main` showed `origin/main` already at `7312c2c`, matching `HEAD` exactly: checkpoint 93 was already pushed, and the local `main` ref was purely this container's unrefreshed snapshot from clone time. Fast-forwarded (`git checkout main && git merge --ff-only origin/main`); no push needed for the reconciliation. Ran the full 76-file suite to confirm checkpoint 93 is intact before starting new work - all green.

### 🐛 Proven live before touching anything

Checkpoint 93's own Next Steps named one lead (`rank_candidate()`'s `workload_factor` axis never factoring in weekly hours) but flagged it itself as "not a correctness bug... a possible ranking-quality gap" - exactly the kind of debatable improvement CLAUDE.md says to leave alone rather than fold into a fix. A background research fork was sent looking for a genuine correctness defect elsewhere instead, and found one in `task_executor_v2.py`'s `_run_locked()`.

That method has two different shapes of `"escalated"` return. The early ones (decision-engine escalation at line ~493, budget denial at line ~538) happen *before* any work is attempted - no LLM call, no `record_performance()`, nothing to show, and `main_v2.py`'s own comment above its `metrics`/`staffing_capacity` print blocks already says so explicitly. Those are correct and untouched by this fix.

The `incomplete_reason` return (hit when the agent exhausts `AGENT_MAX_ITERATIONS`, or the LLM call raises) is different. By the time it executes, `self.agent_state.add_task()`, `self.agent_state.record_performance()`, and `self.analytics.record_task()` have *all* already run unconditionally (lines 760-774), and `capacity`/`over_capacity` (lines 465-466) and `staff_count` (line 787) were computed earlier in the same call. The attempt genuinely happened and was genuinely recorded. But this branch's return dict (lines 801-821, pre-fix) carried only `analysis`/`department`/`agent_id`/`status`/`approved`/`confidence`/`llm_provider`/`tokens_used`/`token_cost(...)`/`quality_score`/`used_tools`/`tool_calls(...)` - it never included `metrics`, `staffing_capacity`, or `staff_contributions`, even though the sibling "completed" return eleven lines below computes those exact three keys from the exact same already-in-scope values.

Confirmed live, direct import, no mocking, isolated registry/budget files:

```
ExplodingLLM.generate_with_tools raises RuntimeError -> incomplete_reason path
status: escalated
has 'metrics' key in result: False
has 'staffing_capacity' key in result: False
has 'staff_contributions' key in result: False
agent_state.metrics.tasks_completed recorded: 1   <- really recorded
agent_state.metrics.avg_quality_score recorded: 2.0
```

`main_v2.py:247`/`main_v2.py:270` already have `if result.get('metrics'): ...` / `if result.get('staffing_capacity'): ...` print blocks that would render these for an escalated-after-attempting task too - they're dead code on this one path only because the keys never arrive, not because there is nothing real to print. Same shape as checkpoints 72/88/90 (a value computed and persisted, never surfaced to a human) - this was the one path those checkpoints' own fixes didn't reach, because none of them specifically exercised the exception/iteration-exhaustion branch.

Candidates ruled out by the research fork, for the record: `web_server.py`'s `_task_summary()` dropping `confidence`/`staffing_capacity` from the list view (weaker case - already visible via detail-view click-through, and the summary/detail split is the function's own documented design, not an oversight); `performance.py`'s `get_quality_trend()` overlapping-window math (dampens the trend signal in a narrow band, but no constructed case flipped its direction vs. the true signal - "could be nicer," not provably wrong); the `workload_factor` ranking-quality note itself (both candidates it's about genuinely *can* take the task - a ranking-quality question, not a correctness one).

### 🔧 Fix

**`task_executor_v2.py` `_run_locked()`**'s `incomplete_reason` return now includes `metrics`, `staffing_capacity`, and `staff_contributions`, built from the exact same expressions (`self.agent_state.metrics.*`, `capacity.*`/`over_capacity`, `staff_count`) the completed-path return a few lines below already uses. No other file changed: `main_v2.py`'s print blocks and `task_executor_v2.py`'s own `execute()` (which spreads `**result` before layering its own derived keys, per checkpoint ~45's comment there) already handle these keys arriving or not - this was purely a producer-side gap.

### 🧪 Validation

New file `tests/test_incomplete_result_metrics_visibility.py`, four tests against the real `DepartmentHeadAgent`/`AgentRegistry`/`CapacityManager` (no mocking):

1. An exploding provider (`generate_with_tools` raises): `metrics`/`staffing_capacity`/`staff_contributions` are all present and match the registry's/capacity manager's real post-call state exactly (not just "present" - each value is cross-checked against the live `AgentState`/`CapacitySnapshot`).
2. A provider that always requests tools (iteration-exhaustion): same cross-checks, pinning both of `incomplete_reason`'s two triggers are covered, not just the exception one.
3. The early escalation shape (no budget at all, decision never reaches execution): `metrics`/`staffing_capacity`/`staff_contributions` are asserted *absent* - pinning the fix didn't leak these fields onto a task that was genuinely never attempted, which would misrepresent a before-the-fact budget denial as having consumed real agent time.
4. `main_v2.py` already gates its print blocks on `result.get('metrics')`/`result.get('staffing_capacity')` - pinning the fix needed no new consumer code, only the missing producer-side keys.

Ran the new file individually (all four green) and twice back-to-back for idempotency (byte-identical output both runs, including the exact `metrics`/`staffing_capacity` dict contents). Ran the full `tests/test_*.py` suite (77 files, including this new one) - zero failures. `python3 -m py_compile` clean on `task_executor_v2.py`, the new test file, and every other top-level module; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance, core, strategy, tools, llm_provider, visualization` clean. Re-ran a real CLI `submit`/`process`/`list` cycle in an isolated temp directory with the real `config.json` to confirm the overwhelmingly common (completed, non-escalated) path is byte-for-byte unchanged. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json`/`data/test_wagmv_*.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

A task that exhausted its iteration budget or hit an LLM-call exception now reports the same `metrics`/`staffing_capacity`/`staff_contributions` a completed task does, on top of the fields it already reported (`llm_provider`, `tokens_used`, `quality_score`, etc.) - the CLI and dashboard will now print an agent-metrics line and a staffing-capacity line for these escalations where they previously printed nothing for either. No change to the early escalations (decision-engine escalation, budget denial) - those correctly still carry none of these fields, since no attempt was made. No change to any completed task's result shape at all.

### 📝 Next Steps

- All policy-question items from checkpoints 42-93's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the escalated-branch task `"metrics"` key gap - now closed by this checkpoint for the incomplete_reason shape specifically, see below, `/api/tasks`'s `_task_summary()` not surfacing `confidence`/`staffing_capacity`, checkpoint 91's `bug_fix` template's unapprovable `tech_lead` `approval_role`, and `DecisionResult.decision`'s dead `"reject"` branch noted in checkpoint 92) - unchanged, still open.
- Checkpoint 93's `rank_candidate()`/`workload_factor` ranking-quality note (`agent_decisions.py:178` - ranks purely by task-slot workload, no equivalent hours-based factor now that `available_agents()` has one) remains open; still a ranking-quality question, not a correctness bug, so left for an owner call rather than folded into this session's fix.
- New, noticed but not chased this session: `web_server.py`'s `_task_summary()` omits `confidence`/`staffing_capacity` from the `/api/tasks` list view (both are present in the full per-task detail). Ruled out as this session's own fix because the summary/detail split appears to be the function's deliberate design, not an oversight - but worth an owner call on whether the list view should surface either field directly, especially `staffing_capacity.over_capacity` as an at-a-glance flag.
- No new non-policy, self-contained gap beyond the `_task_summary()` note above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-94 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 10, 2026

## 🧮 CHECKPOINT 93: `find_best_delegate()` COULD HAND A TASK TO AN AGENT THE SYSTEM'S OWN CAPACITY CHECK SAYS CANNOT TAKE IT

**Session opened on a detached `HEAD`, three commits ahead of the local `main` ref** - the same stale-cached-ref shape checkpoints 53-92 have each hit. `git log origin/main..HEAD` (cached ref, no fetch) showed checkpoints 90-92's own commits (`12dda79`, `64c5c69`, `84d7efd`) all missing from `origin/main`, which would have meant three full days of merged, tested work were never actually pushed - worth treating as a real possibility, not waving off as "probably the same stale-ref thing again." A real `git fetch origin main` resolved it: `origin/main` landed exactly on `84d7efd`, matching `HEAD` - all three were pushed, and the discrepancy was purely this container's unrefreshed snapshot of `origin/main` from clone time, confirmed by the *fetch* actually changing the ref (`aa52709..84d7efd`), not just by re-reading an already-current one. Fast-forwarded local `main` to it (`git checkout main && git merge --ff-only origin/main`); no push needed for the reconciliation. Ran the full 75-file suite to confirm checkpoint 92 is intact before starting new work - all green.

### 🐛 Proven live before touching anything

Checkpoint 92's own Next Steps named no fresh non-policy lead (every item was tagged a standing policy question). Rather than re-read those again, this session looked one level away from where checkpoint 92 had just worked: `agent_decisions.py`'s `find_best_delegate()`, the method both of `decide()`'s delegation attempts call, and its one real collaborator, `agent_state.py`'s `AgentRegistry.available_agents()`:

```python
# agent_state.py (before this fix)
def available_agents(self, skill_required: Optional[str] = None) -> List[AgentState]:
    available = [
        state for state in self.agents.values()
        if state.is_available(1.0)  # Simplified: check capacity
    ]
    ...

# agent_decisions.py find_best_delegate() (before this fix)
candidates = [
    candidate for candidate in self.registry.available_agents()
    if candidate.profile.agent_id != self.agent.profile.agent_id
    and (not required_skills or required_skills & set(candidate.profile.expertise_areas))
]
```

`AgentState.is_available(task_hours)` has correctly checked `task_hours` against `max_hours_per_week` since an earlier checkpoint fixed its body (its own docstring documents that fix). But `available_agents()` never forwarded a real task's size into that check - it hardcoded `1.0` regardless of caller, and `find_best_delegate()` called it with no arguments at all, even though the real number was sitting right there on `context.estimated_hours`. Confirmed live, direct import, no mocking, isolated registry file:

```
>>> delegate.active_hours = 38.0  # already at 38 of 40 weekly hours
>>> delegate.is_available(10.0)   # the task really needs 10 more hours
False
>>> delegate.is_available(1.0)    # what available_agents() actually checked
True
>>> engine.find_best_delegate(context)   # context.estimated_hours == 10.0
<AgentState delegate_head>
>>> engine.decide(context)
DecisionResult(decision='delegate', assigned_agent_id='delegate_head',
                reasoning='Delegating to Delegate: SpecialistAgent. (Own reason: ...)',
                confidence=0.8, approval_required=False, ...)
```

A 10-hour task got delegated, at `confidence=0.8`, to an agent the system's own `is_available()` says cannot take it - indistinguishable in the returned `DecisionResult` from delegating to someone with real room. Checked downstream: `task_executor_v2._dispatch_delegation` (the only real caller that acts on a `"delegate"` decision) never calls `is_available()` itself - confirmed by grep, no hit anywhere near dispatch - so nothing re-validates the delegate's capacity before committing to them. This is independent of the `skill_required` filtering checkpoints 38-40 hardened; it's the capacity axis, not the skill axis, and `available_agents()`'s skill filter was never touched here.

A background research fork spent real effort ruling out several near-misses before landing on this one, for the record: `strategy.py apply_reallocations()`'s silent `continue` on a missing department (dead code - its only real caller always applies proposals it just generated against the same live `budgets` dict, so `get_budget()` can't actually return `None` there); `core.py EventBus.print_trace()`'s unconditional `"..."` truncation suffix (cosmetic, not a "reported done" bug); and `llm_provider.py`'s docstring typo (`"tokens_estimated"` vs. the real `"tokens_estimate"` key) that no real reader is ever affected by.

### 🔧 Fix

**`agent_state.py` `AgentRegistry.available_agents()`** now takes a `task_hours: float = 1.0` parameter and checks `state.is_available(task_hours)` instead of the hardcoded literal. The default preserves the one other real caller (`tests/test_agent_decisions.py`'s demo, which calls it with no `task_hours` at all) and anything else indifferent to the task's real size.

**`agent_decisions.py` `find_best_delegate()`** now calls `self.registry.available_agents(task_hours=context.estimated_hours)` instead of `self.registry.available_agents()` - the only change at this call site. Both of `decide()`'s delegation attempts (the `can_execute()=False` branch and checkpoint 92's `should_execute()=False` branch) go through this one method, so both are fixed by the same change; `decide()` itself is untouched.

Re-verified live after the fix: the same over-capacity delegate is now excluded (`available_agents(task_hours=10.0)` returns `[]`, `find_best_delegate()` returns `None`, `decide()` returns `decision="escalate"`), while a task sized to fit the delegate's real remaining capacity (1 hour, not 10) still finds and delegates to them exactly as before (`confidence=0.8`, unchanged).

### 🧪 Validation

New file `tests/test_delegate_capacity_check.py`, four tests against the real `AgentDecisionEngine`/`AgentRegistry`/`AgentState` (no mocking):

1. A candidate at 38/40 weekly hours, given a 10-hour task: `is_available(10.0)` directly confirms `False`, `available_agents(task_hours=10.0)` returns `[]`, `find_best_delegate()` returns `None`, and `decide()` returns `decision="escalate"` with `assigned_agent_id=None` - pinning that the fix actually changes the outcome, not just an intermediate value.
2. The identical delegate, given a 1-hour task instead: still found and still delegated to, at the pre-existing `confidence=0.8` - pinning that a genuinely-fitting delegate is unaffected.
3. Checkpoint 92's `should_execute()=False` branch, with the only other registered agent over capacity for the task: `decide()` now correctly falls through to `forced_despite_preference` execution (`confidence=0.6`, override named in `reasoning`) instead of confidently "delegating" to someone who cannot take it - proving the fix covers both of `decide()`'s call sites, not just the one this session traced first.
4. `available_agents()` called with no `task_hours` argument at all (the one other real caller's exact usage) behaves identically to an explicit `task_hours=1.0`, and a larger explicit value still correctly excludes a near-capacity agent - pinning the default didn't silently change that caller's behavior.

Ran the new file individually (all four green, confirmed via printed output) and twice back-to-back for idempotency (byte-identical output both runs). Ran the full `tests/test_*.py` suite (76 files, including this new one) twice back-to-back - zero failures both times. `python3 -m py_compile` clean on `agent_state.py`, `agent_decisions.py`, and the new test file; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance` clean. Re-ran a real CLI `submit`/`process`/`list` cycle in an isolated temp directory with the real `config.json` to confirm the overwhelmingly common (solo-agent, no delegation needed) path is untouched - unchanged `completed` result, unchanged trace shape, unchanged `agent_decision` event. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed every generated `data/budgets.json`/`data/workflows.json`/`data/test_delegate_capacity_*.json` after every run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

A task whose size would push a would-be delegate over their weekly-hours cap is no longer delegated to them - `decide()` now returns `"escalate"` (if no other delegate qualifies, `can_execute()=False` branch) or forces the original agent to execute with disclosure (`should_execute()=False` branch, checkpoint 92's `forced_despite_preference` path) instead of confidently reporting `"delegate"` to someone the system's own capacity check would refuse. No change to tasks whose estimated hours actually fit the chosen delegate's remaining weekly capacity - the overwhelmingly common case, since most registered agents in the shipped `config.json` start each run with `active_hours=0.0`. No change to any already-dispatched or in-flight task; this only affects the decision made for a *new* task going forward.

### 📝 Next Steps

- All policy-question items from checkpoints 42-92's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the escalated-branch task `"metrics"` key gap, `/api/tasks`'s `_task_summary()` not surfacing `confidence`/`staffing_capacity`, checkpoint 91's `bug_fix` template's unapprovable `tech_lead` `approval_role`, and `DecisionResult.decision`'s dead `"reject"` branch noted in checkpoint 92) - unchanged, still open.
- New, noticed but not chased this session: `rank_candidate()`'s `workload_factor` axis (`agent_decisions.py:159`) still ranks purely by *task-slot* workload (`current_workload` vs. `max_concurrent_tasks`), with no equivalent hours-based factor now that `available_agents()` has one. Two candidates who both clear the new capacity filter but have very different remaining weekly hours (one nearly full, one wide open) still rank identically on this axis - not a correctness bug like today's (both candidates genuinely *can* take the task), but a possible ranking-quality gap. Left alone rather than folded into this fix, since this checkpoint's job was "can this candidate take the task at all," not "how should capacity affect who wins among those who can."
- No new non-policy, self-contained gap beyond the ranking-quality note above was spotted and deliberately left this session. The next session should look for a new non-policy gap the way checkpoints 45-93 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 9, 2026

## 🎭 CHECKPOINT 92: `decide()` SILENTLY EXECUTED TASKS IT HAD JUST DECIDED NOT TO EXECUTE

**Session opened on a detached `HEAD`, two commits ahead of the local `main` ref** - the same stale-cached-ref shape checkpoints 53-91 have each hit. `git fetch origin main` showed `origin/main` already at `64c5c69`, matching `HEAD` exactly: checkpoint 91 was already pushed, and the local `main` ref was this container's own unrefreshed snapshot. Fast-forwarded (`git checkout main && git merge --ff-only origin/main`); no push needed for the reconciliation. Ran the full 74-file suite to confirm checkpoint 91 is intact before starting new work - all green.

### 🐛 Proven live before touching anything

Checkpoint 91's own Next Steps named no fresh non-policy lead, so this session looked for a new one the way checkpoints 45-91 each did, in `agent_decisions.py` - a file no checkpoint has touched since confidence-visibility work (checkpoint 72) and urgency-wiring (a prior session). `AgentDecisionEngine.decide()`'s should-execute branch:

```python
if not self.should_execute(context):
    delegate = self.find_best_delegate(context)
    if delegate:
        return DecisionResult(decision="delegate", ...)
    # no else - execution falls through to the code below regardless

needs_approval = self.requires_approval(context)
return DecisionResult(decision="execute", ...)
```

`should_execute()` returns `False` for exactly two real reasons: the agent rates this task type below -0.5 (disliked), or the agent is near-full (>=80% of `max_concurrent_tasks`) on an urgent (`urgency >= 0.5`) task - both documented as "hand this off if you can." If `find_best_delegate()` can't find anyone, the `if not self.should_execute(...)` block has no `else` and nothing returns from it, so the method falls straight into the same "We're executing" code a freely-chosen task uses. Confirmed live, direct engine call, no mocking:

```
>>> state.learned_preferences["code_review"] = -0.9   # strongly disliked
>>> registry has only this one agent                  # find_best_delegate() -> None
>>> engine.can_execute(context)    -> (True, "Ready to execute")
>>> engine.should_execute(context) -> False
>>> engine.find_best_delegate(context) -> None
>>> engine.decide(context)
DecisionResult(decision='execute', assigned_agent_id='solo_engineer',
               reasoning='Executing with skill level 4/5, affinity: -0.9',
               confidence=0.9, approval_required=False, recommended_deadline=2.0)
```

`confidence=0.9` and a reasoning string identical in shape to the happy path - nothing in the returned `DecisionResult` distinguishes "the engine decided this agent shouldn't do this and had no choice" from "the agent gladly took this on." This is the exact silent-fallback shape `task_executor_v2._dispatch_delegation`'s own docstring names as the bug it exists to prevent ("never a silent fallback that lets the trace keep claiming the work went somewhere it didn't") - one layer upstream, in the decision itself rather than its dispatch. The parallel branch just above it (`can_execute()=False` with no delegate) already gets this right: it escalates with a flat `confidence=0.6` and a reasoning string naming both facts. The `should_execute()=False` branch had no equivalent for its own no-delegate case - it just forgot to handle it at all.

Per CLAUDE.md's "prove the defect before fixing it," also checked whether `OrganizationDecisionMaker.approve_decision()` (the only other reader of `DecisionResult.confidence` anywhere in the codebase) is reachable from this path: it is not - `task_executor_v2.py` calls `BudgetManager.approve_decision()`, an unrelated same-named method, and `OrganizationDecisionMaker` has no caller in production at all. So the live impact of the old `confidence=0.9` was confined to what a human or trace reader would see, not to any approval math - still worth fixing (CLAUDE.md: "prefer an honest limitation to a convenient fiction"), just not a budget-correctness bug on top of a disclosure one.

### 🔧 Fix

**`agent_decisions.py` `decide()`** now sets a `forced_despite_preference` flag when `should_execute()` is `False` and `find_best_delegate()` returns `None`, and branches on it before falling into the shared "We're executing" return:

- `decision` stays `"execute"` - the task still gets done, by the only agent that can do it; there is nowhere else for it to go, same as the `can_execute()=False` branch's own fallback-to-escalate logic reflects "no alternative exists," not "pretend this didn't happen."
- `confidence` is now a flat `0.6`, matching the `can_execute()=False`/no-delegate escalation just above it - the uncertainty here is in the decision (this agent didn't want the task and had no choice), not in its skill at performing it, so the skill-scaled formula (up to 0.95) would keep overstating confidence in a decision the engine had just said it wouldn't prefer.
- `reasoning` now names the override explicitly: `"should_execute() said this task should have been delegated (affinity: X or workload too high), but no suitable delegate was available - executing anyway with skill level N/5"`.
- `approval_required` is untouched - still `requires_approval()`'s own call, so this fix changes what the record *says*, not what triggers approval. That's a policy question (should a forced execution always need sign-off?) this session is leaving alone rather than settling inside a bug fix.

One concrete, positive side effect: `task_executor_v2.py`'s budget charge for a normal execution already passes `decision.reasoning` as the labor expense's `description` (line 532) - so a forced execution's budget-ledger entry now reads as a forced execution too, instead of looking identical to a task the agent wanted.

### 🧪 Validation

New file `tests/test_forced_execution_disclosure.py`, four tests against the real `AgentDecisionEngine`/`AgentState`/`AgentRegistry` (no mocking - these are pure decision-engine mechanics, same pattern `test_urgency_wiring.py` already uses):

1. Disliked task (-0.9), solo agent (no possible delegate) - asserts `decision="execute"`, `confidence==0.6` exactly, and both "no suitable delegate" and the actual affinity value appear in `reasoning`.
2. Full (4/5 concurrent slots) and urgent (0.9), same solo-agent setup - the *other* `should_execute()=False` branch - asserts the identical disclosure.
3. `approval_required` still tracks `requires_approval()`'s own complexity threshold (0.9 complexity -> `True`, 0.2 complexity -> `False`) under the new forced-execution path, pinning that this fix did not fold approval policy into itself.
4. The untouched paths: neutral-affinity execution keeps the original skill-scaled confidence formula and never mentions "no suitable delegate"; and with a real delegate available, the pre-existing `decision="delegate"`/`confidence=0.75` path still wins outright, unreached by any of this fix's new code.

Ran the new file individually (all four green, confirmed via printed output) and twice back-to-back for idempotency (byte-identical output both runs - these tests only read agent state they themselves just set, consistent with the project convention of resetting `metrics`/`current_workload`/`learned_preferences` after `register()` rather than trusting a clean file). Ran the full `tests/test_*.py` suite (75 files, including this new one) - zero failures. `python3 -m py_compile` clean on `agent_decisions.py` and the new test file; `import main_v2, agent_decisions, agent_state, task_executor_v2, workflows, web_server, budgets, departments, performance` clean. Re-ran a real CLI `submit`/`process`/`list` cycle in an isolated temp directory with the real `config.json` to confirm the overwhelmingly common (`should_execute()=True`) path is untouched - unchanged `completed` result, unchanged trace shape. Restored `data/agent_states.json`/`data/performance_metrics.json` and removed the generated `data/budgets.json`/`data/workflows.json` after every suite run, per CLAUDE.md.

### Behavior change: yes, named here per CLAUDE.md

A task whose decision engine determines it should be delegated (disliked, or the agent is near-full on an urgent task) but has no available delegate now reports `confidence=0.6` and a reasoning string naming the override, instead of the skill-scaled confidence (up to 0.95) and happy-path reasoning it reported before. `decision` is still `"execute"` and `approval_required` is computed exactly as before - no change to what gets executed, what gets charged, or any approval outcome. Only the honesty of the confidence/reasoning fields for this one previously-undistinguished fallback path changes. The normal, overwhelmingly common paths (preferred execution, successful delegation, `can_execute()=False` escalation) are byte-for-byte unchanged, pinned by test 4 above.

### 📝 Next Steps

- All policy-question items from checkpoints 42-91's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the escalated-branch task `"metrics"` key gap, `/api/tasks`'s `_task_summary()` not surfacing `confidence`/`staffing_capacity`, checkpoint 91's `bug_fix` template's unapprovable `tech_lead` `approval_role`) - unchanged, still open.
- New, noticed but not chased this session: `DecisionResult.decision`'s own docstring documents four values (`"execute"`, `"delegate"`, `"escalate"`, `"reject"`), but `decide()` never returns `"reject"` anywhere - it is dead, unreachable, and no caller branches on it either (`task_executor_v2.py` only ever checks for `"escalate"` and `"delegate"`, falling through to execute otherwise - the same shape this checkpoint's own bug exploited). Whether a "reject" outcome should exist at all, and what would trigger it, is a design/policy call this session is surfacing rather than guessing at.
- `OrganizationDecisionMaker` (noted above) remains entirely unreached from any production code path - confirmed again this session. Whether it should be wired in, or removed as dead code, is also a policy call rather than something to decide inside this fix.
- No new non-policy, self-contained gap was spotted and deliberately left this session beyond the "reject" dead-branch note above. The next session should look for a new non-policy gap the way checkpoints 45-92 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 8, 2026

## 🧯 CHECKPOINT 91: A WORKFLOW ESCALATED VIA `execute_step()` COULD NEVER REPORT "COMPLETED" AGAIN, EVEN AFTER EVERY REMAINING STEP SUCCEEDED

**Session opened on a detached `HEAD`, one commit ahead of the local `main` ref** - `git log --oneline origin/main` (no fetch) showed `aa52709`, one commit *behind* `HEAD` (checkpoint 90's own commit `12dda79`), the same stale-cached-ref shape checkpoints 53-89 have each hit. A real `git fetch origin main` resolved it immediately: `origin/main` was already at `12dda79`, matching `HEAD` exactly - checkpoint 90 was already pushed, and the stale `aa52709` was this container's own unrefreshed snapshot. Fast-forwarded local `main` to it (`git checkout main && git merge --ff-only 12dda79`); no push needed for the reconciliation. Re-ran `tests/test_workflow_step_results_visibility.py` and the full 74-file suite to confirm checkpoint 90 is intact before starting new work.

### The named follow-up turned out not to be a bug - a deeper one was, next to it

Checkpoint 90's own Next Steps flagged one lead by name: an escalated step's stored result has no `summary` key, so its per-step detail line stays empty. Tracing it before touching anything (per CLAUDE.md's "prove the defect first") disproved it: `workflows.py execute_step()` always calls `executor.execute()`, and in every production path that executor is `task_executor_v2.TaskExecutor`, whose `execute()` *already* synthesizes a `summary` for the escalated case too (`f"{department.title()} team escalated task after {duration:.2f}s: {result.get('analysis', '')}"`, confirmed at `task_executor_v2.py:989-991`) - confirmed live, the detail line already prints correctly. The named lead was stale; checkpoint 90's own investigation of it had read `DepartmentHeadAgent.run()`'s raw return shape (which genuinely has no `summary`), not what the duck-typed `executor.execute()` actually hands to `execute_step()` one layer up.

### 🐛 Proven live before touching anything

Chasing that repro turned up two real, compounding bugs in the same branch of `execute_step()` instead. Isolated temp directory, own `data/`, copied `config.json`, real CLI, real `TaskExecutor`:

```
$ python main_v2.py workflow start bug_fix severity=high
✓ Started 'Bug Fix Workflow' -> instance bug_fix_1794146950_2624
$ python main_v2.py workflow complete bug_fix_1794146950_2624 triage
✓ Step 'triage' executed and marked complete
# (drained engineering's budget to $0.01 remaining in data/budgets.json)
$ python main_v2.py workflow complete bug_fix_1794146950_2624 fix
⚠ Step 'fix' escalated, not completed: ... Insufficient budget: $210.00 requested, $0.01 available
$ python main_v2.py workflow status bug_fix_1794146950_2624
...
Steps:
  triage               completed
    Support team completed task in 0.00s (quality 4.0) ($0.00124)
  fix                  pending
    Engineering team escalated task after 0.00s: Escalated, not executed: ...
```
**Bug 1**: `fix` reads `pending` - identical to `verify`/`deploy`, two steps genuinely never touched - directly above a detail line proving a real attempt just happened. `execute_step()`'s escalation branch has always left a comment saying the step's status should stay `IN_PROGRESS`, but never actually set it; that was only ever true by accident, when something had already called `get_next_step()` on this step first. Neither of this method's two real callers ever does: `main_v2.py`'s `workflow complete <id> <step>` and the dashboard's matching "Complete Step" button (a free-text `step_id` field next to the button - `static/dashboard.html:708`) both name a step_id and call `execute_step()` directly.

Topping the budget back up and retrying surfaced the second, worse bug:
```
$ python main_v2.py workflow complete bug_fix_1794146950_2624 fix   # budget restored
✓ Step 'fix' executed and marked complete
$ python main_v2.py workflow status bug_fix_1794146950_2624
Status: escalated          # <- still, after a real success
Current step: fix
```
**Bug 2**: `instance.status` never leaves `ESCALATED` once `execute_step()`'s escalation branch sets it - not `complete_step()`, not `check_complete()` (gated on `status == IN_PROGRESS`, so it never even evaluates whether the workflow just finished), not `retry_blocked_step()` (that one only resets status for the *other* escalation path - a BLOCKED budget *reservation* inside `get_next_step()` - not this one, which fires inside the executor itself). Completing every remaining step the same direct way (`verify`, `deploy`) left `step_status` showing all four `completed`/`awaiting_approval` while `instance.status` stayed `"escalated"` forever - **a workflow that finished every step could never report `status: completed`**, and `get_next_step()`'s own first line (`if instance.status != WorkflowStatus.IN_PROGRESS: return None`) meant `workflow next` could never walk the instance forward through its normal path again either, forcing a human to keep guessing step_ids and calling `complete <id> <step>` blind. `tests/test_workflow_execution_escalation.py`'s own second test had already worked around exactly this by hand (`refreshed.status = WorkflowStatus.IN_PROGRESS  # operator/CLI re-arms after noticing the issue`) - there was no code anywhere that actually did that re-arming.

### 🔧 Fix

**`workflows.py execute_step()`**'s escalation branch now explicitly sets `instance.step_status[step_id] = StepStatus.IN_PROGRESS` and `instance.current_step = step_id`, instead of trusting whatever they already happened to be - `current_step` mirrors the same field `get_next_step()`'s own BLOCKED branch already sets when *that* path stalls a step, so one escalated step is named the same way regardless of which mechanism stalled it.

**`workflows.py complete_step()`** now resets `instance.status` from `ESCALATED` back to `IN_PROGRESS` whenever a step actually completes - right next to the existing "clear a stale `instance.error`" line, same reasoning extended to the status it was set alongside: a step completing for real is proof the instance isn't stuck any more, on either escalation path (this one, or the pre-existing BLOCKED one `retry_blocked_step()` already un-stuck this same way). This one change makes `check_complete()` reachable again, so a fully-finished instance now correctly reaches `status: completed`, and makes `get_next_step()`/`workflow next` usable again for every later step instead of only the direct-by-name path.

**Left as-is, deliberately**: the checkpoint-90 `summary`-key lead itself needed no fix, per the disproof above - fixing a non-bug would have been exactly the "convenient fiction" CLAUDE.md warns against.

### 🧪 Validation

New file `tests/test_workflow_escalated_step_recovery.py`, three tests against the real `WorkflowEngine` (a `FakeExecutor` stands in for the department, same pattern `test_workflow_execution_escalation.py` already uses, so this is a pure engine-mechanics test, not a budget/LLM integration one):

1. `execute_step()` called directly on a step still at its initial `PENDING` (no `get_next_step()` first) - escalates it, then asserts `step_status` reads `IN_PROGRESS` (not the stale `PENDING`) and `current_step` names it.
2. The same step escalated, then retried with a `FakeExecutor` returning success on the second call - asserts `instance.status` is back to `IN_PROGRESS` (not stuck at `ESCALATED`) and `instance.error` is `None`.
3. A two-step template: first step completes normally, second escalates then recovers (confirming `get_next_step()` genuinely refuses while still escalated) - asserts the instance reaches `status: COMPLETED` with `completed_at` set once both steps are genuinely done.

Ran the new file individually (all three green) and the full `tests/test_*.py` suite (74 files, including the pre-existing `test_workflow_execution_escalation.py` and `test_workflow_retry.py`, both still green and unmodified) twice back-to-back - zero failures either time. `python3 -m py_compile` clean on every touched file. Re-ran the full live CLI repro above after the fix: `fix` now reads `in_progress` while escalated, and after the budget top-up and retry, `workflow status` reads `Status: in_progress` (not stuck at `escalated`) and `workflow next` correctly resumes, finding `verify` as the next step - confirmed separately in `DAILY_PROGRESS.md`'s own session transcript, reproduced again here for the record.

### Behavior change: yes, named here per CLAUDE.md

An instance that escalates via `execute_step()` and is later resolved by re-running the same step now correctly returns to `IN_PROGRESS` (and, once every step is genuinely done, to `COMPLETED`) instead of reporting `ESCALATED` forever. No change to what any step actually does, what gets charged, or any approval outcome - only to the instance-level status word reported once a real resolution has already happened. An instance that is *still* genuinely stuck reports exactly as before (`ESCALATED`, with `instance.error` set); only the already-resolved case changes.

### 📝 Next Steps

- All policy-question items from checkpoints 42-90's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the escalated-branch task `"metrics"` key gap, `/api/tasks`'s `_task_summary()` not surfacing `confidence`/`staffing_capacity`) - unchanged, still open.
- New, noticed but not chased this session: the default `config.json` declares `approval_role="tech_lead"` on the `bug_fix` template's `verify` step, but no agent in `config.json`'s `agents` section has agent_id or agent_type `"tech_lead"` (only `*_head` ids, type `ManagerAgent`/`LeaderAgent`) - `_approver_qualifies()` can never match it, so that step may be genuinely unapprovable by any real registered agent today. Not confirmed as a live-impact bug (no session has reported trying and failing to approve a real `verify` step), and fixing it is a config/policy call (what role name is right, or whether a `tech_lead`-typed agent should exist) rather than a code defect - left for an owner decision rather than guessed at.
- No new non-policy, self-contained gap was spotted and deliberately left this session beyond the one above. The next session should look for a new non-policy gap the way checkpoints 45-91 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 7, 2026

## 🧾 CHECKPOINT 90: A WORKFLOW STEP'S REAL RESULT WAS PERSISTED, BUT `get_status()` ONLY EVER SHOWED ITS STATUS WORD

**Session opened with a clean, up-to-date `main`** - `git status` showed nothing pending and `git log` matched the remote at `aa52709` (checkpoint 89's own commit). No stale-ref reconciliation needed this time. Full `tests/test_*.py` suite (73 files) ran clean before starting new work, confirming checkpoint 89 is intact.

### No self-contained lead was named last session

Checkpoint 89's own Next Steps said explicitly that no new non-policy gap was spotted and deliberately left beyond the one it fixed. Per CLAUDE.md's instruction to prove a defect before fixing it, this session searched fresh rather than touching any of the accumulated policy-question items (unchanged list, still open - see below). Audited every `@dataclass` in the repo end-to-end first: `performance.py`'s `AgentMetrics`/`DepartmentMetrics`/`SystemMetrics` (`get_quality_trend()`, `bottleneck_agent`/`bottleneck_department` - all already wired into `generate_report()` and the dashboard), `strategy.py`'s `ReallocationProposal` (fully wired - CLI `strategy` command, `/api/strategy`, dashboard panel), `workflows.py`'s `WorkflowStep`/`WorkflowTemplate` fields (`input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries` are already on the open policy list; `version` fixed at checkpoint 87) - all dead ends. The actual gap was one level deeper: not a field nobody reads, but a field only one caller ever reads, at only one moment.

### 🐛 Proven live before touching anything

`workflows.py`'s `complete_step()`/`execute_step()` have always stored a step's real execution result - the exact dict `TaskExecutor.execute()` returns for a submitted task (`summary`, `quality_score`, `tokens_used`, `token_cost`, `status`, ...) - into `instance.step_results[step_id]` (lines 349 and 441), and `save()`/`load()` have always round-tripped that dict to disk on every save (confirmed in `to_dict`/`from_dict`-equivalent blocks at lines ~218/238). But `get_status()` - the one shape `main_v2.py`'s `workflow status <id>` CLI command, `static/dashboard.html`'s workflow cards, and `web_server.py`'s `/api/workflows` route (`build_workflows_payload()`, which returns `get_status()`'s dict unmodified) all read - never included it, only `step_statuses` (the bare status word: `"completed"`, `"pending"`, ...).

Confirmed live with the real CLI, in an isolated temp directory (own `data/`, copied `config.json`):
```
$ python main_v2.py workflow start bug_fix severity=high
✓ Started 'Bug Fix Workflow' -> instance bug_fix_1794060201_5168
$ python main_v2.py workflow complete bug_fix_1794060201_5168 triage
✓ Step 'triage' executed and marked complete
  Support team completed task in 0.00s
$ python main_v2.py workflow status bug_fix_1794060201_5168
...
Steps:
  triage               completed
  fix                  pending
  verify               pending
  deploy               pending

=== get_status() keys ===
['completed_at', 'created_at', 'current_step', 'error', 'instance_id',
 'progress', 'started_at', 'status', 'step_statuses', 'workflow_name']
'step_results' in get_status()? False
```
`triage`'s real result - a genuine summary, a quality score, a token cost, charged against the support department's budget - was sitting on `instance.step_results["triage"]` and in `data/workflows.json` on disk the entire time. The only place it was ever printed was `workflow complete`'s own one-shot `result.get("summary")` line (`main_v2.py:474`), gone the instant that command's process exits. Running `workflow status` on the exact same instance immediately afterward - the command whose entire purpose is reporting an instance's status, including to come back to later - showed nothing but the word "completed." Same blind spot for the dashboard's workflow cards and `/api/workflows`: a step past the moment it finished had no visible trace of what it actually did, cost, or how it scored, only a status badge.

### 🔧 Fix

**`workflows.py`**: `get_status()` now returns `"step_results": instance.step_results` alongside the existing `"step_statuses"` - the same dict already sitting on the `WorkflowInstance` object and already round-tripped by `save()`/`load()`, not a second, possibly-divergent read.

**`main_v2.py`**'s `workflow_status()`: each step's status line gains an indented detail line directly underneath it when `step_results` has a result with a `summary` for that step - the summary text, plus `quality_score` and `token_cost` when present, same `.get()`-guarded "no value yet" convention every other optional field in this function already follows. A step with no result yet (pending, or in-progress with nothing stored) renders exactly as before - no fabricated line.

**`static/dashboard.html`**'s `loadWorkflows()`: the per-step summary string (`stepId: status`) gains the same detail, appended as a `<br>`-separated muted line, same guard.

**Left out of scope, deliberately**: `web_server.py`'s route handler needed no code change - `build_workflows_payload()` already returns `get_status()`'s dict unmodified, so `/api/workflows` picks up the new key for free. Only its docstring, which names the exact keys `get_status()` returns, was corrected to mention `step_results` so it stays accurate. The escalated-step path (`execute_step()` line 441, which stores a result but leaves the step `IN_PROGRESS` rather than `COMPLETED`) was not special-cased: its stored result also has a `summary`-shaped `analysis`/`status` dict in practice, but genuinely has no `summary` key today (confirmed by reading `TaskExecutor.execute()`'s escalation-branch return shape), so the existing `result.get("summary")` guard correctly renders nothing extra for it rather than a fabricated line - consistent with, not a workaround for, the same convention.

### 🧪 Validation

New file `tests/test_workflow_step_results_visibility.py`, five tests, each driving the real production code path (no mocks of `WorkflowEngine` itself):

1. A directly-constructed `WorkflowEngine`/`complete_step()` call with a real result dict - asserts `get_status()["step_results"]` matches the live object's own `step_results` exactly, including the injected `summary`/`quality_score`.
2. A real `bug_fix` instance driven through `main_v2.workflow_start()`/`workflow_complete()` (the exact CLI path) - asserts `workflow_status()`'s captured stdout, run as a *separate* command afterward, still contains the step's real summary text, not just its status word.
3. The same instance before any step has run - asserts `workflow_status()` prints no fabricated detail line under a step with no result yet (`pending`).
4. Regex/substring-checks `static/dashboard.html`'s `loadWorkflows()` section for the new `step_results`/`summary`/`quality_score` references.
5. A real completed step served by the actual `DashboardRequestHandler` over a real HTTP request to `/api/workflows` - asserts the returned `step_results` for that instance matches the live object's own dict exactly.

Ran the new file individually (all 5 sections green, real computed values logged - a genuine `"Support team completed task in 0.00s"` summary with `quality 4.0`/`$0.00124`) and the full 73-file suite (`for f in tests/test_*.py; do python3 "$f"; done`) twice back-to-back, zero failures both times. `python3 -m py_compile` clean on every touched file. Beyond the unit tests: re-ran the live CLI repro above after the fix - `workflow status` now prints the step's summary and cost directly under its status word, and the persisted `data/workflows.json`'s `step_results` already held exactly what now surfaces.

### Behavior change: none to any workflow transition, budget charge, or approval outcome - one more already-persisted field now visible

`complete_step()`/`execute_step()`'s own logic is untouched - same inputs, same status transitions, same result dict. The only change is that `get_status()` - and everything built on it (`workflow status`, the dashboard's workflow cards, `/api/workflows`) - now shows the same result a step's own execution already produced and already saved to disk, instead of that result existing only in one command's scrollback the moment it ran.

### 📝 Next Steps

- All policy-question items from checkpoints 42-89's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the escalated-branch task `"metrics"` key gap, `/api/tasks`'s `_task_summary()` not surfacing `confidence`/`staffing_capacity`) - unchanged, still open.
- The escalated-step branch's stored result (`execute_step()` line 441) has no `summary` key today, so it renders no detail line under this fix - consistent with the existing guard, but means an escalated step's own reason for stopping is still only visible via `instance.error` (already surfaced), not via its stored result. Whether that branch's result shape should gain a human-readable summary of its own is a small follow-up, not a defect this session's fix needs to cover.
- No new non-policy, self-contained gap was spotted and deliberately left this session beyond the one above. The next session should look for a new non-policy gap the way checkpoints 45-90 each did, or get an owner decision on one of the policy questions above.

---

# Daily Progress Report - November 6, 2026

## 🏭 CHECKPOINT 89: THE CAPACITY READING THAT PICKED `staff_count` NEVER REACHED THE TASK IT PICKED FOR

**Session opened on a detached `HEAD`, six commits ahead of the local `main` ref** - the same stale-cached-`origin/main`-ref shape checkpoints 53-88 have each hit. `git rev-parse origin/main` (no fetch) showed `c79a9eb`, six commits *behind* `HEAD` (checkpoints 83-88's own commits: `9c753a2`/`b957d8d`/`a4a5a8a`/`8b0d15d`/`f42183a`/`a1073a6`), which briefly looked like six straight sessions' work had never reached the remote. A real `git fetch origin main` resolved it immediately: `origin/main` updated to `a1073a6` on the fetch, matching `HEAD` exactly - everything was already pushed, exactly as checkpoints 83-88 each said, and the stale `c79a9eb` was this container's own unrefreshed shallow-clone snapshot, not the remote's real state. Fast-forwarded local `main` to the freshly-fetched `origin/main` (`git checkout -B main origin/main`); no push needed for the reconciliation. Full `tests/test_*.py` suite (71 files) ran clean twice back-to-back before starting new work, confirming checkpoint 88 is intact.

### No self-contained lead was named last session

Checkpoint 88's own Next Steps said explicitly that no new non-policy gap was spotted and deliberately left beyond the one it fixed. Per CLAUDE.md's instruction to prove a defect before fixing it, this session searched fresh rather than touching any of the accumulated policy-question items (unchanged list, still open - see below). Checked `budgets.py`'s `CapacityManager`/`CapacitySnapshot` end-to-end first (`utilization_pct()`, `slack()`, `.snapshot()`, `.organization_report()`, `.is_over_capacity()` - all fully wired into `web_server.py`, `tools.py`, `main_v2.py`, `performance.py`, and `strategy.py`, confirmed by grepping every public name across the whole tree), then `agent_loop.py`'s `AgentRunResult`/`ToolCallRecord` (also fully wired - `.messages`, `.successful_tool_calls()` both consumed by `main_v2.py`/`task_executor_v2.py`), then `agent_state.py`'s `RelationshipScore` (`trust_score` already wired by the trust-feedback checkpoint; `collaboration_count`/`last_collaboration` already fixed at commit `425e594`).

### 🐛 Proven live before touching anything

One field inside `CapacitySnapshot` *was* still a genuine gap: `budgets.py:398`'s `timestamp: str = field(default_factory=...)` has existed since `CapacitySnapshot` itself was first added, and `grep -rn "\.timestamp\b"` across every `.py`/`.html` file in the repo, including all 71 test files, showed it had zero consumers anywhere - unlike `ExpenseRecord.timestamp`, which the CLI, the dashboard, and a dedicated test all already display.

That alone looked like another `WorkflowTemplate.version`-shaped "nobody set a non-default value yet" gap - until tracing *why* nobody had reached for it turned up something more concrete. `task_executor_v2.py`'s `DepartmentHeadAgent._run_locked()` takes a `CapacitySnapshot` once, near the top of the method, and uses it twice: once to emit the `capacity_check` trace event (`utilization`/`agent_count`/`slack`/`over_capacity`), and once - over 300 lines later, after the LLM call, after budget charges, after quality scoring - to pick `staff_count` via `_effective_staff_count(capacity)` (idle departments flex toward the department head's declared `staff_range` floor, busy ones toward its ceiling; see that method's own docstring). `staff_count` becomes `staff_contributions`' own length, and `staff_contributions` **is** persisted, shown by `show`/the dashboard/`/api/tasks/<id>`. But the capacity reading that produced that count was not - only the ephemeral `capacity_check` trace event ever saw it.

Confirmed live with the real CLI, in an isolated temp directory (own `data/`, copied `config.json`):
```
$ python main_v2.py submit "Write a routine status update for the engineering team" --department engineering --hours 2
$ python main_v2.py process
   ...
   [9.942136] capacity_check  {"utilization": 0.0, "agent_count": 1, "slack": 4, "over_capacity": false}
$ python main_v2.py show 0001
...
  Staff Contributions:
    - Engineering Staff 1: Task component 1
    (... 5 entries total)

=== persisted result keys (before fix) ===
['agent_id', 'analysis', 'approved', 'confidence', 'department', 'details', 'execution_steps',
 'llm_provider', 'metrics', 'quality_score', 'staff_contributions', 'staff_count', 'status',
 'summary', 'token_budget_note', 'token_cost', 'token_cost_charged', 'tokens_used',
 'tool_call_errors', 'tool_calls', 'tool_calls_failed', 'used_tools']
any capacity/utilization/staffing key present? False
```
A human reading that result - via `show`, the dashboard, or the API - sees 5 staff contributions with no way to tell whether that reflects an idle department (and would've been fewer if the department head's `staff_range` floor were higher) or one running hot, let alone *when* that reading was taken relative to right now. The only place the real number (`utilization: 0.0`) ever appeared was one terminal's trace output during one `process` run, gone the moment the process exited - the exact same "trace that dies with the process" shape as checkpoint 88's `decision.confidence`, one method and 300 lines further down in the same file.

### 🔧 Fix

**`task_executor_v2.py`**: `_run_locked()`'s `capacity_check` block now computes `over_capacity` into a local variable once and reuses it for both the trace event and the new result field, instead of calling `is_over_capacity()` a second time later - a small, purely internal simplification that also guarantees the persisted reading can never diverge from the trace event's own verdict (both would otherwise independently re-snapshot the registry). The completed-task return dict gains one new key, `"staffing_capacity"`, placed directly alongside `"staff_contributions"` since it explains that field's own count: `{"utilization_pct", "agent_count", "slack", "over_capacity", "as_of"}`, where `as_of` is `capacity.timestamp` - `CapacitySnapshot`'s own long-dead field, given its first real consumer and, with it, actual meaning: *when this specific task's staffing math was computed*, not confused with "right now" on a live-refreshing dashboard view.

**`main_v2.py`**'s `show_task()`: one new `.get()`-guarded line, `Staffing Capacity`, placed directly before the existing `Staff Contributions` block since it explains that block's count. Shows utilization as a percentage, agent count, slack, an `[OVER CAPACITY]` flag when the persisted `over_capacity` is true, and the `as_of` timestamp.

**`static/dashboard.html`**'s `renderTaskDetail()`: the same entry, same placement (in the `extra` list, right before the `execution_steps` block), same `OVER CAPACITY` flag reusing the existing `.not-charged` warning style already used for `[NOT CHARGED: ...]`.

**Left out of scope, deliberately**: both escalate-before-staffing return paths (`can_execute()`-false/no-delegate, and budget denial) return long before `capacity` or `staff_count` are ever computed in `_run_locked()` - there is nothing to attach, and `staffing_capacity` correctly stays absent there, pinned by test 2 below. The iteration-exhausted path *does* compute `staff_count` (for the workload bookkeeping that follows it) but, like `staff_contributions` itself, was already deliberately excluded from that smaller return dict before this session - a task that never finished has no staffing figure worth dating, the same reasoning that already keeps `staff_contributions` out of it. `web_server.py` needed no change: `GET /api/tasks/<id>` already returns the task dict unmodified (confirmed first at checkpoint 72), so the new key reaches the API for free - pinned by test 5.

### 🧪 Validation

New file `tests/test_staffing_capacity_visibility.py`, five tests, each driving the real production code path (no mocks of `CapacityManager` itself):

1. A plain completed task (real `submit_task`/`process_tasks`/`show_task`) - asserts `result["staffing_capacity"]` has all five keys with sane types/ranges, and `show_task()`'s captured stdout contains the formatted `Staffing Capacity:` line built from those exact values.
2. A real engine-level escalation (one agent, already at its concurrency limit, no delegate candidate) - asserts `staffing_capacity` is absent entirely, not a fabricated zeroed dict, matching `staff_contributions`' own absence on this path.
3. A department at 90% utilization (over the 0.85 default threshold) - asserts the persisted `over_capacity` is `True` and agrees *both* with a fresh `is_over_capacity()` call *and* with the `capacity_check` trace event emitted during the same run (proving one snapshot drives all three, not three independent reads that could disagree), and that `show_task()` prints `[OVER CAPACITY]`.
4. Regex-checks `static/dashboard.html` for the new guarded block and both new labels.
5. A real completed task injected into an isolated task store, served by the actual `DashboardRequestHandler` over a real HTTP request to `/api/tasks/0001` - asserts the new key arrives in the JSON response unmodified.

Ran the new file individually (all 5 sections green, real computed values logged - `43%`/2 agents/4 slack for a shared department, `90%`/`[OVER CAPACITY]` for the busy one) and the full 72-file suite (`for f in tests/test_*.py; do python3 "$f"; done`) twice back-to-back, zero failures both times. `python3 -m py_compile` clean on every touched file. Beyond the unit tests: re-ran the live CLI repro above after the fix - `show 0001` now prints `Staffing Capacity: 43% utilized, 2 agent(s), 4 slack (as of ...)` and the persisted JSON's `result` dict contains a real `"staffing_capacity"` dict.

### Behavior change: none to staffing, cost, or approval - one more already-computed reading now visible, and `is_over_capacity()` called once instead of twice per task

`_effective_staff_count()`'s own math is untouched - same inputs, same clamped `staff_range` formula, same `staff_count`. The only semantic change is that `_run_locked()` no longer re-snapshots the registry a second time to compute `over_capacity` for the trace event; it reuses the one read already taken for staffing, which cannot observably differ within one synchronous call but removes a redundant registry scan. The only user-visible change is that a completed task's result - via `show`/`list`'s detail view, the dashboard, or `/api/tasks/<id>` - now shows the same capacity reading the `capacity_check` trace event already printed during `process`, instead of that reading existing nowhere once the process exits.

### 📝 Next Steps

- All policy-question items from checkpoints 42-88's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the escalated-branch task `"metrics"` key gap, `/api/tasks`'s `_task_summary()` not surfacing `confidence`) - unchanged, still open.
- `/api/tasks` (the list view) and its `_task_summary()` helper do not surface `staffing_capacity` either, for the same reason `confidence` was left off it at checkpoint 88: the Tasks table has no column for it today, and adding one is a UI design decision for the owner, not folded into this display-only fix.
- No new non-policy, self-contained gap was spotted and deliberately left this session beyond the one above. The next session should look for a new non-policy gap the way checkpoints 45-89 each did, or get an owner decision on one of the policy questions above.

---


# Daily Progress Report - November 5, 2026

## 🎯 CHECKPOINT 88: `DecisionResult.confidence` WAS COMPUTED ON EVERY DECISION SINCE PHASE 1, SEEN ONLY BY A TRACE THAT DIES WITH THE PROCESS

**Session opened on a detached `HEAD`, five commits ahead of the local `main` ref.** This looked different from the usual checkpoint 53-87 shape at first - `git rev-parse origin/main` (no fetch) showed `c79a9eb`, five commits *behind* `HEAD` (`9c753a2`/checkpoint 83, `b957d8d`/84, `a4a5a8a`/85, `8b0d15d`/86, `f42183a`/87's own commits), which briefly looked like four straight sessions' work had never reached the remote at all. A real `git fetch origin main` resolved it immediately: `origin/main` updated to `f42183a` on the fetch, matching `HEAD` exactly - the stale `c79a9eb` was this container's own initial shallow-clone snapshot, never refreshed this session, not the remote's real state. Everything was already pushed, exactly as checkpoints 85-87 each said. Fast-forwarded local `main` to the freshly-fetched `origin/main` (`git checkout -B main origin/main`); no push needed. Full `tests/test_*.py` suite (70 files) ran clean twice back-to-back before starting new work, confirming checkpoint 87 is intact. Noted for whichever session hits this next: always `git fetch` before trusting a cached `origin/main` ref's absolute position, not just its relationship to `HEAD`.

### No self-contained lead was named last session

Checkpoint 87's Next Steps said explicitly that no new non-policy gap was spotted and deliberately left. Per CLAUDE.md's instruction to prove a defect before fixing it, this session searched fresh for a new gap in the same "computed/declared but never consumed" shape as checkpoints 45-87, rather than touching any of the accumulated policy-question items (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default, the escalated-branch task `"metrics"` key gap).

Checked the three least-touched modules first (`strategy.py`, `visualization.py`, one commit each since Phase 3/the first commit) on the theory that a module nobody has revisited since might still hide an unwired field - both turned out to already be fully wired end-to-end (CLI `strategy`/dashboard panel/`/api/strategy`; `render_bar`/`bar_chart` used by both `main_v2.py` and `performance.py`'s reports), confirmed by grepping every one of their public names across the whole tree before moving on. `core.py`'s `agent_registry`/`skill_registry` and `tools.py`'s `build_delegation_tool` were the next candidates and also already fully wired (the latter into `task_executor_v2.py`'s real tool loop, with its own dedicated test file). The actual gap was in `task_executor_v2.py` itself, hiding behind code checkpoints 84-86 had just finished threading `task_id` through.

### 🐛 Proven live before touching anything

`agent_decisions.py`'s `AgentDecisionEngine.decide()` has computed a real `DecisionResult.confidence` (0.6 for an engine-level escalation, 0.75/0.8 for a delegation, up to 0.95 for an execution - scaled by the deciding agent's own `skill_level`) on every single decision since this project's first commit. `task_executor_v2.py`'s `decide_on_task()` even puts it in the dict it returns: `{"decision":..., "assigned_agent_id":..., "requires_approval":..., "confidence": decision.confidence, "context":..., "raw_decision":...}`. But `grep -n 'decision_info\['` against `_run_locked()` - `decide_on_task()`'s only caller - showed it reads back exactly two keys, `"raw_decision"` and `"context"`, never `"confidence"`. From there, `decision.confidence` only ever reached the `"agent_decision"` trace event (`self._emit(...)`, `core.py`'s `EventBus`, which exists only for the lifetime of one process run) - not any of the four dicts `_run_locked()` actually returns as the task's result (escalate-no-delegate, escalate-budget-denied, iteration-exhausted, completed), and not `_DelegationRequest` either, so a delegation lost it entirely at the hand-off.

Confirmed live with the real CLI, in an isolated temp directory (own `data/`, copied `config.json`):
```
$ python main_v2.py submit "Write a routine status update for the engineering team" --department engineering --hours 2
$ python main_v2.py process
$ python main_v2.py show 0001
...
  Quality Score: 4.0
  Agent Metrics: avg_quality=4.00, ...
=== raw result JSON keys ===
['agent_id', 'analysis', 'approved', 'department', 'details', 'execution_steps', 'llm_provider',
 'metrics', 'quality_score', 'staff_contributions', 'staff_count', 'status', 'summary',
 'token_budget_note', 'token_cost', 'token_cost_charged', 'tokens_used', 'tool_call_errors',
 'tool_calls', 'tool_calls_failed', 'used_tools']
confidence in r? False
```
A human watching this system - via the CLI, the dashboard, or the API - had no way to see how confident the decision engine was in ANY decision it made: executed, delegated, or escalated. The only place that number ever appeared was a trace event printed to one terminal during one `process` run, gone the moment the process exited.

### 🔧 Fix

**`task_executor_v2.py`**: every result dict `_run_locked()` builds now carries `"confidence": decision.confidence` - the engine-level escalate path, the budget-denied escalate path, the iteration-exhausted path, and the normal completed path, all four purely additive (no existing key removed or renamed). `_DelegationRequest` gained a new optional `confidence: Optional[float] = None` field, set from `decision.confidence` at the one engine-driven delegate call site. `_dispatch_delegation()` threads it onward as `result.setdefault("delegation_confidence", request.confidence)`, guarded so a `None` (the mid-reasoning `delegate_to` TOOL path, which never runs through `AgentDecisionEngine.decide()` and so has no `DecisionResult` to read a confidence from) is never written as a fabricated key - same `setdefault`-not-assignment reasoning `delegation_reasoning` already uses one line above it, so an A->B->C chain keeps B's own delegation confidence rather than having A's outer frame clobber it on the way back up. Kept under its own key rather than overwriting `"confidence"` deliberately: that key belongs to whichever agent's decision actually produced the result (the delegate's, recursively) - "how sure was the agent who did the work" and "how sure was the agent who passed it along" are two different numbers about two different decisions, the same reason `delegation_reasoning` has never overwritten the executing agent's own `reasoning`-derived fields.

**`main_v2.py`**'s `show_task()`: two new `.get()`-guarded lines, `Decision Confidence` (checked right after `Analysis`, since it's present for every decision outcome, not just completed ones) and `Delegation Confidence` (placed directly after the existing `Delegation Reasoning` line). Both use `is not None` rather than truthiness, since `0.0` is never a real value here but the convention elsewhere in this function already distinguishes "computed" from "merely falsy."

**`static/dashboard.html`**'s `renderTaskDetail()`: the same two entries, same placement, same `!= null` guard, formatted as a percentage to match the CLI's `:.0%`.

**Left out of scope, deliberately**: `web_server.py` needed no change - `GET /api/tasks/<id>` already returns the task dict unmodified (confirmed first at checkpoint 72, re-pinned by `test_delegation_detail_visibility.py` for the delegation fields), so both new keys reach the API for free. `_task_summary()` (the `/api/tasks` list view) was deliberately left alone: `quality_score`/`token_cost` are pulled to that summary's top level because the dashboard's Tasks table already has a "Result" column that renders them - `confidence` has no such column today, and adding one is a UI design decision, not part of proving today's defect.

### 🧪 Validation

New file `tests/test_decision_confidence_visibility.py`, six tests, each driving the real production code path (no mocks of `AgentDecisionEngine` itself):

1. A plain completed task (real `submit_task`/`process_tasks`/`show_task`) - asserts `result["confidence"]` is persisted and `show_task()`'s captured stdout contains `Decision Confidence: {value:.0%}`.
2. A real engine-level escalation: a one-agent registry with that sole agent already at its concurrency limit, so `can_execute()` refuses for capacity and `find_best_delegate()` has no other candidate to find - asserts `confidence == 0.6` (the engine's own hardcoded value for that branch) and that it reaches `show_task()`'s output, distinguishing this from `_dispatch_delegation()`'s separate cycle/depth-limit `escalate()` closure, which has no `DecisionResult` in scope and correctly stays untouched.
3. A real two-department delegation (engineering dislikes its own work, design is the only candidate) - asserts the delegate's own `confidence` (0.95, design's skill_level 5) and the delegator's `delegation_confidence` (0.75, engineering's own should-execute-false branch) are both present, both correct, and different from each other - pinning that the fix keeps two agents' confidence separate rather than one clobbering the other.
4. A real mid-reasoning `delegate_to` tool call (same provider-scripting shape as `tests/test_delegate_to_tool.py`) - asserts the executing delegate's own `confidence` is present while `delegation_confidence` is absent entirely (not `None`-valued, not zero) - pinning that this path's lack of a `DecisionResult` is honestly represented, not papered over with a fabricated default.
5. Regex-checks `static/dashboard.html` for both new guarded blocks and both new labels.
6. A real delegation injected into an isolated task store, served by the actual `DashboardRequestHandler` over a real HTTP request to `/api/tasks/0001` - asserts both new keys arrive in the JSON response unmodified.

Ran the new file individually (all 6 sections green, real computed values logged - `0.9`, `0.6`, `0.95`/`0.75`, `0.9`/absent) and the full 71-file suite (`for f in tests/test_*.py; do python3 "$f"; done`) twice back-to-back, zero failures both times. `python3 -m py_compile` clean on every touched file. Beyond the unit tests: re-ran the live CLI repro above after the fix - `show 0001` now prints `Decision Confidence: 90%` and the persisted JSON's `result` dict contains `"confidence": 0.9`.

### Behavior change: none to any decision, budget charge, or approval outcome - one more already-computed number now visible

Nothing about which decision gets made, what gets billed, or what gets approved changed - `decision.confidence` has driven zero branching logic anywhere in this codebase since Phase 1 and still doesn't; `OrganizationDecisionMaker.approve_decision()`/`resolve_conflict()` are the only code that ever reads a `DecisionResult.confidence` to decide anything, and both remain dead (named in the policy-question list above, not touched here). The only observable change is that a task's result - via `show`/`list`'s detail view, the dashboard, or `/api/tasks/<id>` - now shows the same confidence number the `agent_decision` trace event already printed during `process`, instead of that number existing nowhere once the process exits.

### 📝 Next Steps

- All policy-question items from checkpoints 42-87's Next Steps (listed in full above) - unchanged, still open.
- `/api/tasks` (the list view) and its `_task_summary()` helper do not surface `confidence` - deliberately left out this session (see Fix above). Whether the Tasks table should gain a per-row confidence indicator, and if so what it should look like next to the existing quality/cost badge, is a UI design question for the owner, not folded into this display-only fix.
- No new non-policy, self-contained gap was spotted and deliberately left this session beyond the one above. The next session should look for a new non-policy gap the way checkpoints 45-88 each did, or get an owner decision on one of the policy questions above.

---


# Daily Progress Report - November 4, 2026

## 🧮 CHECKPOINT 87: `WorkflowTemplate.version` HAD EXISTED SINCE THE FIRST COMMIT, READ BY NOTHING

**Session opened on a detached `HEAD`, one commit ahead of the local `main` ref but already present on `origin/main`** (`8b0d15d`/checkpoint 86's own commit) - the same stale-local-ref shape checkpoints 53-86 have each hit, not unpushed work. `git fetch origin main` confirmed `origin/main` already carried it; fast-forwarded local `main` to match (`git checkout -B main origin/main`), no push needed for the reconciliation. Full `tests/test_*.py` suite (70 files) ran clean before starting new work, confirming checkpoint 86 is intact.

### No self-contained lead was named last session

Checkpoint 86's own Next Steps said explicitly that no new non-policy gap was spotted and deliberately left - the two production callers of `TaskExecutor.execute()` both already had their real task id threaded through, and everything else open was a policy question for the owner. Per CLAUDE.md's instruction to prove a defect before fixing it, this session searched fresh for a new non-policy gap in the same "computed/declared but never consumed" shape as checkpoints 45-86, rather than touching any of the named policy items.

### 🐛 Proven live before touching anything

`workflows.py:144`'s `WorkflowTemplate` dataclass has carried a real `version: int = 1` field since the project's first commit - but `grep -rn "\.version\b" --include=*.py --include=*.html .` across the entire repo, including all 70 test files, returned **nothing at all**. Both of the system's two template-listing surfaces construct their output by hand, naming only `template_id`/`name`/step count:

- `main_v2.workflow_list()` (CLI `workflow list`)
- `web_server.build_workflow_templates_payload()` (`/api/workflow-templates`) - its own docstring says it mirrors that CLI command's fields, and it did: `template_id`, `name`, `steps`, never `version`.

Confirmed live against the real module-level `WORKFLOW_TEMPLATES`/`workflow_engine` (no mocks, no temp dir needed - read-only, nothing touches `data/*.json`):
```
feature_request: name='Feature Request Process' version=1
bug_fix: name='Bug Fix Workflow' version=1

--- workflow_list() CLI output (before fix) ---
  feature_request    Feature Request Process (7 steps)
  bug_fix             Bug Fix Workflow (4 steps)

--- /api/workflow-templates JSON payload (before fix) ---
[{"template_id": "feature_request", "name": "...", "steps": 7}, {"template_id": "bug_fix", "name": "...", "steps": 4}]

version key present in any payload entry? False
```
A human has never had any way to see a workflow template's version anywhere in this system - not the CLI, not the API, not the dashboard. Neither of the two real templates (`create_feature_request_workflow()`/`create_bug_fix_workflow()`) sets `version=` explicitly either, so both sit at the untouched default of `1` - this is a pure display/read-side gap, not a case where a meaningful non-default value was silently hidden.

### 🔧 Fix

**`web_server.py`**: `build_workflow_templates_payload()`'s dict comprehension now includes `"version": factory().version` alongside the existing `template_id`/`name`/`steps` keys.

**`main_v2.py`**: `workflow_list()`'s print line now appends `, v{template.version}` after the step count.

**`static/dashboard.html`**: `loadWorkflowTemplates()`'s `<option>` text now shows `({t.steps} steps, v{t.version})`, matching the API payload field 1:1.

All three changes are purely additive - no existing caller of any touched function needed updating, and nothing about which templates exist, how many steps they have, or how a workflow instance runs changed.

### 🧪 Validation

Extended `tests/test_web_server.py`'s `test_workflow_templates_endpoint_lists_the_real_registered_templates()` with `assert feature["version"] == 1`, and added a `t.version` assertion to `test_dashboard_html_wires_up_the_workflow_action_controls()` pinning that the dropdown's option text actually reads the new field rather than a hand-typed literal.

Added `test_cli_workflow_list_shows_each_template_s_version()` to `tests/test_workflow_list_instances.py` (section 5) - runs the real `main_v2.workflow_list()` inside the file's existing `IsolatedCwd()` harness and asserts every registered template's real `template.version` value appears in the captured output as `v{version}`, derived from `main_v2.WORKFLOW_TEMPLATES` itself rather than a hard-coded `"v1"` literal, so this would still catch a regression if either template's version is ever bumped.

Ran both touched test files individually (`test_workflow_list_instances.py`, `test_web_server.py` - all sections/36 web-server checks green) and the full 70-file suite (`for f in tests/test_*.py; do python3 "$f"; done`) twice back-to-back, zero failures both times. `python3 -m py_compile` clean on every touched file.

Beyond the unit tests: re-ran the live CLI repro above after the fix in an isolated temp directory (own `config.json`, own `data/`) - `python main_v2.py workflow list` now prints `(7 steps, v1)` / `(4 steps, v1)`. Separately started the real `main_v2.py serve` dashboard server in its own isolated temp directory and `curl`'d `GET /api/workflow-templates` directly - the live JSON payload now includes `"version": 1` on every entry. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed afterward, including after every ad-hoc live check.

### Behavior change: none to how workflows run, one more already-existing field now visible

No template behavior, step ordering, approval gate, or budget charge changed - `version` has never been read by any decision-making code, only displayed. The only observable change is that `workflow list`, `/api/workflow-templates`, and the dashboard's "start a workflow" template dropdown now show a version number that existed on the data since commit one but was invisible everywhere a human could look.

### 📝 Next Steps

- All policy-question items from checkpoints 42-86's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default) - unchanged, still open.
- The escalated-branch task `"metrics"` key gap named by checkpoint 81 - unchanged, still open. Design question for the owner (does an escalated, not-executed task's result carry the agent's running metrics at all?).
- `version` is still never *incremented* by anything - nothing in this system changes a template's steps and bumps its version to match. Whether template edits should auto-bump it, and whether `WorkflowInstance` should snapshot the template version it was created from (so an in-flight instance isn't silently reinterpreted if the template changes under it later), is a design question for the owner, not folded into this display-only fix.
- No new non-policy, self-contained gap was spotted and deliberately left this session beyond the one above. The next session should look for a new non-policy gap the way checkpoints 45-87 each did, or get an owner decision on one of the policy questions above.

---


# Daily Progress Report - November 3, 2026

## 🔗 CHECKPOINT 86: `workflows.execute_step()` HAD THE IDENTICAL `task_id` GAP CHECKPOINT 85 FIXED FOR `main_v2.py` - NAMED, NOT FIXED, LAST SESSION

**Session opened on a detached `HEAD`, one commit ahead of the local `main` ref but already present on `origin/main`** (`a4a5a8a`/checkpoint 85's own commit) - the same stale-local-ref shape checkpoints 53-85 have each hit, not unpushed work. `git fetch origin main` confirmed `origin/main` already carried it; fast-forwarded local `main` to match (`git branch -f main origin/main && git checkout main`), no push needed for the reconciliation. Full `tests/test_*.py` suite (70 files) ran clean before starting new work, confirming checkpoint 85 is intact.

### Took checkpoint 85's own named non-policy lead

Checkpoint 85's Next Steps named one self-contained, non-policy gap it deliberately didn't fix: `workflows.py`'s `execute_step()` calls `executor.execute(step.owner_department, task_description)` with no `task_id` - the identical buggy call shape checkpoint 85 fixed for `main_v2.py`'s submitted tasks - but checkpoint 85 left it out of scope because seven test files hand it a `FakeExecutor`/`CountingExecutor` with a fixed two-positional-argument `execute(self, department, description)` signature, and passing `task_id=` as a keyword would raise `TypeError` on every one of them. Per CLAUDE.md's instruction to prove a defect before fixing it, this session re-confirmed the gap live first rather than assuming checkpoint 85's description was complete.

### 🐛 Proven live before touching anything

Built a real `WorkflowEngine` + real `TaskExecutor` + real `BudgetManager`/`AgentRegistry` (no fakes), registered `create_bug_fix_workflow()`, started an instance, and ran its first step (`"triage"`, `requires_approval=False`, `estimated_cost=0`) through `execute_step()`:

```
instance_id: bug_fix_1793714632_5536
step: triage Bug Triage requires_approval=False cost=0.0
execute_step ok: True
expenses for support:
  labor      180.0    'task_1793714626' Executing with skill level 3/5, affinity: 0.0
  llm_tokens 0.00124   'task_1793714626' 124 tokens via mock
```

The expense ledger's `task_id` (`task_1793714626`, a bare Unix-timestamp string `decide_on_task()` invents when no caller supplies one) has nothing to do with the real workflow instance (`bug_fix_1793714632_5536`) that requested the work - a human reading `budget expenses`/`/api/budget-expenses` for a workflow-driven charge had no way to connect it back to `workflow status`'s own instance id, exactly the disconnected-identifier shape checkpoint 85 closed for `main_v2.py`'s CLI-submitted tasks, just via the other production caller of `TaskExecutor.execute()`. Confirmed this is a *different* gap from `approve_step()`'s own `confirm_reservation(..., task_id=instance_id)` call (`workflows.py:503`, the approval-gated reservation charge) - that call site already passes the real `instance_id` correctly and needed no change; only the `"labor"`/`"llm_tokens"` charge triggered via `executor.execute()` had this gap.

### 🔧 Fix

**`workflows.py`**: `execute_step()`'s `executor.execute()` call now passes `task_id=instance_id` - the workflow instance id already in scope as the method's own first parameter, the exact value `approve_step()`'s `confirm_reservation()` call one method below already uses for the same purpose. The method's docstring now documents the duck-typed `execute()` contract as `execute(department, description, task_id=None) -> dict`, matching every production executor's real signature.

**Seven test stand-ins updated to accept the new keyword** (mechanical, no judgement calls, as checkpoint 85 predicted): `FakeExecutor`/`CountingExecutor` classes in `test_workflow_execution.py`, `test_workflow_execute_step_idempotent.py`, `test_workflow_execution_escalation.py`, `test_workflow_output_schema.py`, `test_workflow_depends_on_enforced.py`, `test_workflow_auto_completion.py`, and both stand-ins (`FakeExecutor` and the inline `CountingExecutor`) in `test_workflow_approval_gate_blocks_completion.py` - each gained `task_id=None` as an accepted (and, where cheap, ignored) parameter. All additive: no caller of any touched method needed updating, and a caller with no real id (any existing test that drives `execute_step()` without this change, and every call site this session didn't touch) gets the unchanged synthetic fallback from `decide_on_task()`.

### 🧪 Validation

`test_workflow_execution.py`'s `test_execute_step_calls_the_executor_with_the_right_department_and_description()` extended to assert the exact 3-tuple `(department, description, instance.instance_id)` the `FakeExecutor` now records, pinning the new behavior at the unit level, not just "doesn't crash."

Added `tests/test_workflow_execute_step_real_task_id.py` (new file, following the project's own convention) driving a **real** `WorkflowEngine` + `TaskExecutor` + `BudgetManager` + `AgentRegistry` end to end (no fakes): one test asserts a no-approval step's labor and `llm_tokens` `ExpenseRecord`s both carry the real instance id and neither starts with the old `"task_"` synthetic prefix; a second test runs two separate instances of the same `bug_fix` template through `execute_step()` and asserts their departments' expenses keep distinct, correctly-attributed `task_id`s - the same per-caller-not-shared concern checkpoint 85's own tests pinned for `main_v2.py`'s per-task ids. Ran this file twice back-to-back (idempotent, each run's own isolated `data/test_wetrti_*` files cleaned up after).

Ran all seven touched test files individually (all green) and the full 70-file suite (`for f in tests/test_*.py; do python3 "$f"; done`) twice back-to-back, zero failures both times. `python3 -m py_compile` clean on every tracked `.py` file.

Beyond the unit tests: re-ran the live repro above after the fix (now shows the real instance id, confirmed again with two further instances through separate `workflow start`/`workflow complete` sequences, each keeping its own distinct id); separately drove the **real CLI** in an isolated temp directory (own `config.json`, own `data/`) - `python main_v2.py workflow start bug_fix bug=repro` → `workflow next` → `workflow complete <instance> triage` → `budget expenses support` - and confirmed the printed ledger shows `task=bug_fix_1793714878_5408` (the real instance id `workflow instances` already displays for that run) instead of a disconnected timestamp string. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed afterward, including after every ad-hoc live check.

### Behavior change: none observable in what gets charged or decided, one more identifier now meaningful

No return value, status field, dollar amount, or approval outcome changed - `task_id` was already being persisted on every labor/`llm_tokens` `ExpenseRecord` since checkpoint 84; this fix only corrects *which* value gets persisted there for workflow-driven charges, the second of the two production callers of `TaskExecutor.execute()` (after `main_v2.process_tasks()`, fixed by checkpoint 85) that has a real id to give. The one place this is newly visible to a human is `budget expenses`/`/api/budget-expenses` output for a workflow step's labor/token charge: it now shows the same instance id `workflow status`/`workflow instances` already use, instead of an unrelated timestamp string. Expenses already on disk from before this fix keep their recorded synthetic `task_id` - this is not a backfill. A caller with no real id of its own is entirely unaffected: unchanged synthetic fallback, same as before.

### 📝 Next Steps

- All sixteen-plus policy-question items from checkpoints 42-85's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default) - unchanged, still open.
- The escalated-branch task `"metrics"` key gap named by checkpoint 81 - unchanged, still open. Design question for the owner (does an escalated, not-executed task's result carry the agent's running metrics at all?).
- No new non-policy, self-contained gap was spotted and deliberately left this session - the two production callers of `TaskExecutor.execute()` (`main_v2.process_tasks()` and `workflows.execute_step()`) now both thread their real task id through. The next session should look for a new non-policy gap the way checkpoints 45-86 each did, or get an owner decision on one of the policy questions above.

---


# Daily Progress Report - November 2, 2026

## 🔗 CHECKPOINT 85: `decide_on_task()`'S `task_id` WAS ALWAYS A SYNTHETIC ONE - THE REAL SUBMITTED TASK ID NEVER REACHED IT

**Session opened on a detached `HEAD`, two commits ahead of the local `main` ref but already present on `origin/main`** (`9c753a2`/checkpoint 83 and `b957d8d`/checkpoint 84's own commits) - the same stale-local-ref shape checkpoints 53-84 have each hit, not unpushed work. `git fetch origin main` confirmed `origin/main` already carried both; fast-forwarded local `main` to match, no push needed for the reconciliation. Full `tests/test_*.py` suite (69 files) ran clean before starting new work, confirming checkpoints 83-84 are intact.

### Took checkpoint 84's own named non-policy lead, and found it was bigger than described

Checkpoint 84's Next Steps named one self-contained, non-policy gap in its own words: "`decide_on_task()`'s `task_id = f"task_{int(time.time())}"` has one-second resolution... Not fixed here: it's a pre-existing identifier-uniqueness gap." Per CLAUDE.md's instruction to prove a defect before fixing it, this session traced that `task_id` back to where it originates and where else it's used, to decide what "fixing the resolution" would actually require - and found the real gap was not timestamp precision at all.

### 🐛 Proven live before touching anything

`task_executor_v2.py`'s `decide_on_task()` generates `task_id=f"task_{int(time.time())}"` from scratch, with no parameter for a caller to supply one of its own - `TaskExecutor.execute()`/`execute_parallel()` (its only production entry points) had no `task_id` parameter either. Meanwhile `main_v2.py`'s `submit_task()` already assigns every task a real, stable, human-visible id - `task_id = str(len(tasks) + 1).zfill(4)` (`main_v2.py:67`), the exact "0001" shown by `show`/`list`/`show_status` and the dashboard's task views - but `process_tasks()` never passed it to `executor.execute()`. These are two entirely separate, never-intersecting id spaces for the *same* piece of work: checkpoint 84 made `budgets.py`'s `ExpenseRecord.task_id` finally carry a real value, but that value was always the synthetic one, never the task id a human could actually look up anywhere else in the system. Checkpoint 84's own "one-second resolution" framing undersold this - fixing the timestamp's precision would still have left every budget expense's `task_id` disconnected from the real task.

Confirmed live with the real CLI, in an isolated temp directory (own `data/`, copied `config.json`, same isolation main_v2 CLI tests use):
```
$ python main_v2.py submit "A routine repro task for task_id check" --department engineering --hours 2
✓ Task 0001 submitted to ENGINEERING (est. 2.0h)

$ python main_v2.py process
$ python main_v2.py budget expenses engineering

💳 Expense Ledger for 'engineering'
  ...  engineering  llm_tokens  $0.00    agent=engineering_head task=task_1793629549 - 126 tokens via mock
  ...  engineering  labor       $420.00  agent=engineering_head task=task_1793629549 - Executing with skill level 4/5...
```
The real task is `0001` (confirmed in `data/tasks.json`); the ledger says `task_1793629549` for both charges it produced - a human reading `budget expenses` to see which task cost what has no way to connect that id back to anything else the system shows them about the same task.

### 🔧 Fix

**`task_executor_v2.py`**: threaded a new optional `task_id: Optional[str] = None` parameter through every layer between the production entry points and where the id is minted - `TaskExecutor.execute()` → `DepartmentHeadAgent.run()` → `_run_locked()` → `decide_on_task()` → `DecisionContext.task_id` - plus through `_dispatch_delegation()`'s two re-entry points (`execute_here()`'s `self.run()` call and the cross-department `target.run()` call), so a delegated task keeps its originating caller's real id rather than losing it at the hand-off. `TaskExecutor.execute_parallel()` gained a 4th, optional tuple element (`(department, description, estimated_hours, task_id)`) threaded through to each `execute()` call. `decide_on_task()`'s `DecisionContext` construction now reads `task_id or f"task_{int(time.time())}"` - a caller with a real id gets it exactly; a caller with none (a bare `agent.run()` call in a test, or any future caller with nothing to offer) gets the unchanged synthetic fallback, so this is purely additive: no existing call site of any touched method needed updating.

**`main_v2.py`**'s `process_tasks()`: both branches now pass the real `task["id"]` through - the sequential branch as `execute(..., task_id=task["id"])`, the parallel branch as each task tuple's 4th element. `web_server.py`'s `/api/process` route calls `main_v2.process_tasks()` directly, so the dashboard's process action gets this fix for free with no change of its own needed.

**Left out of scope, deliberately**: `workflows.py`'s `execute_step()` calls the identical `executor.execute(step.owner_department, task_description)` - through the exact same buggy path - and so has the identical gap (a workflow step's labor/token expenses also get a disconnected synthetic `task_id` today, confirmed by the same live trace above). Threading `instance_id` through that call site looks like one line, but `execute_step()`'s own docstring documents `executor` as duck-typed ("anything with an `execute(department, description) -> dict` method works"), and seven existing test files (`test_workflow_execution.py`, `test_workflow_execute_step_idempotent.py`, `test_workflow_output_schema.py`, `test_workflow_execution_escalation.py`, `test_workflow_approval_gate_blocks_completion.py`, `test_workflow_depends_on_enforced.py`, `test_workflow_auto_completion.py`) each hand it a `FakeExecutor`/`CountingExecutor` with a fixed `execute(self, department, description)` signature and no `**kwargs` - passing `task_id=` as a keyword to `executor.execute()` in `execute_step()` would raise `TypeError` on every one of them. Fixing this properly means updating all seven fakes' signatures too (mechanical, but a second, broader change than "thread one new optional parameter through one real class"), so it's named here instead of folded into this session's fix. Note also that this is a *different* gap from `confirm_reservation(..., task_id=instance_id)` (`workflows.py:503`, `approve_step()`'s own `"workflow_step"`-category reservation charge) - that call site already passes the real `instance_id` correctly and needs no change; only the separate `"labor"`/`"llm_tokens"` charge `execute_step()` triggers via `executor.execute()` has this gap.

### 🧪 Validation

Extended `tests/test_executor_hours_threading.py` with `test_execute_passes_caller_s_real_task_id_through` (section 5): a single `execute(..., task_id="0001")` call asserts both the labor and `llm_tokens` `ExpenseRecord`s carry exactly `"0001"`, not a synthetic id; a two-task `execute_parallel()` batch with distinct `task_id`s per tuple (`"0010"`/`"0011"`, across two departments) asserts each department's labor expense carries its own task's id, not the other's or a shared/dropped one - same per-task-not-shared concern `test_execute_parallel_passes_per_task_hours_through` (section 2) already pins for `estimated_hours`. Section 4's existing `test_labor_expense_carries_real_task_id` (checkpoint 84's own test, calling `execute()` with no `task_id`) continues to assert the synthetic `task_` prefix unchanged - pinning that the fallback behavior this fix preserves actually stayed preserved.

Added `test_budget_expenses_show_the_real_submitted_task_id` (section 8) to `tests/test_main_cli_core.py` - drives the real CLI pipeline end-to-end (`submit_task()` → `process_tasks()` → `budget_expenses()`) inside the file's existing `IsolatedCwd()` harness, for both the sequential and parallel branches, and asserts the printed ledger shows `task=<real submitted id>` and contains no `task=task_` (the old disconnected form) anywhere in that department's output. Used two department names (`cli_task_id_seq_qa`/`cli_task_id_par_qa`) never used by any other test in this file, the same isolation reasoning `test_web_server.py`'s `"legal_ledger"` department comment already documents - `main_v2.py`'s `budget_manager` is the real shared-process singleton (not an isolated per-test instance), so a generic department name like `"engineering"` would pick up other tests' accumulated expenses from the same file run. Discovered this the hard way: an earlier draft of this test used `"engineering"` and its first run showed eight-plus accumulated entries (including one left over from an unrelated workflow test's dirtied `data/budgets.json`) rather than the two this test itself produced - not a bug in the fix, but a test-isolation mistake, corrected before this test was finalized.

Ran both extended files individually (all sections green, real ids logged) and the full 69-file suite (`for f in tests/test_*.py; do python3 "$f"; done`) twice back-to-back, zero failures both times. `python3 -m py_compile` clean on every tracked `.py` file. Beyond the unit tests: re-ran the live CLI repro above after the fix (now shows `task=0001` for both charges, confirmed with two further tasks `0002`/`0003` through both the parallel and `--sequential` code paths, each keeping its own distinct real id); separately started the real `main_v2.py serve` dashboard server in an isolated temp directory and `curl`'d `POST /api/submit` + `POST /api/process` followed by `GET /api/budget-expenses`, confirming the live JSON payload's `task_id` field carries the real submitted-task id (`"0001"`) end-to-end over HTTP, not just through direct Python calls. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed afterward, including after every ad-hoc live check.

### Behavior change: none observable in what gets charged or decided, one more identifier now meaningful

No return value, status field, dollar amount, or approval outcome changed - `task_id` was already being persisted on every labor/token `ExpenseRecord` since checkpoint 84; this fix only corrects *which* value gets persisted there, for the two production callers (`main_v2.process_tasks()`, and `web_server.py`'s `/api/process` which delegates to it) that have a real one to give. The one place this is newly visible to a human is `budget expenses`/`/api/budget-expenses` output: a labor or token-cost line now shows the same task id `show`/`list`/the dashboard already use for that task, instead of an unrelated timestamp string. Expenses already on disk from before this fix keep their recorded synthetic `task_id` - this is not a backfill. A caller with no real id of its own (a bare `agent.run()`/`decide_on_task()` call, as every existing test that doesn't pass `task_id` still makes) is entirely unaffected: it gets the exact same synthetic fallback as before.

### 📝 Next Steps

- **`workflows.execute_step()`'s identical gap, named above** - new, non-policy, self-contained, but broader than this session's own fix: thread `task_id=instance_id` into its `executor.execute()` call (matching the convention `approve_step()`'s own `confirm_reservation(..., task_id=instance_id)` call already uses one method below it), and update the `execute()` signature of all seven `FakeExecutor`/`CountingExecutor` test stand-ins listed above to accept it (`task_id=None` or `**kwargs`) so they don't break. Mechanical, no judgement calls, but multi-file - a clean lead for a session with room for it.
- **The escalated-branch task `"metrics"` key gap named by checkpoint 81** - unchanged, still open. Design question for the owner (does an escalated, not-executed task's result carry the agent's running metrics at all?).
- All sixteen policy-question items from checkpoints 42-84's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default) - unchanged, still open, per checkpoints 42-84.
- The next session should pick up `workflows.execute_step()`'s task_id gap named above (the cleanest non-policy lead left), get an owner decision on one of the policy questions above, or look for a new non-policy gap the way checkpoints 45-85 each did.

---


# Daily Progress Report - November 1, 2026

## 🧾 CHECKPOINT 84: EVERY LABOR `ExpenseRecord` HAD `task_id=None`, EVEN THOUGH `decide_and_budget()` ALWAYS HAD A REAL ONE

**Session opened on a detached `HEAD`, one commit ahead of `main`/`origin/main`**: checkpoint 83's own commit (`9c753a2`) existed locally but `main` was still parked at `c79a9eb`, and the prior session's push apparently never updated the local branch ref either (`git push` reported "Everything up-to-date" on first try - a `git fetch` showed `origin/main` already at `9c753a2`). Recovered by fast-forwarding `main` to the detached commit, re-running the full 69-file suite (clean), restoring the two tracked seed files `budget expenses`'s own CLI validation dirtied, and removing `data/budgets.json`/`data/workflows.json` before touching anything new. No code change of this session's own was needed to fix the stranded-ref situation - just getting the already-validated checkpoint 83 work where it belonged.

### Took checkpoint 83's own named non-policy lead

Checkpoint 83's Next Steps named one self-contained, non-policy gap it deliberately didn't fix: `approve_decision()` (`budgets.py`) only passed `agent_id` to `request_expense()`, never `task_id`, even though its caller (`decide_on_task()` in `task_executor_v2.py`) always has a real one. Per CLAUDE.md's instruction to leave policy questions to the owner and prove a defect before fixing it, this session confirmed that gap live - and found it was larger than checkpoint 83's note described.

### 🐛 Proven live before touching anything

`task_executor_v2.py`'s `decide_and_budget()` (formerly read as `_run_locked()`'s budget-charging block) generates a real `task_id` at line 430 (`decision_info["context"].task_id`, itself `decide_on_task()`'s `DecisionContext.task_id`) before it ever charges a department. But **both** of its two labor-charging branches dropped it:

- `decision.approval_required` → `self.budget_manager.approve_decision(decision, department=..., cost_per_hour=...)` - `approve_decision()` didn't even accept a `task_id` parameter.
- otherwise → `self.budget_manager.request_expense(department=..., amount=..., category="labor", description=..., agent_id=self.agent_id)` - every keyword except `task_id` was named.

Confirmed live with a real `TaskExecutor` (isolated `BudgetManager`/`AgentRegistry`, no mocks beyond the LLM) before the fix:

```
executor.execute("repro_dept", "A routine task, no approval needed", estimated_hours=1.0)
executor.execute("repro_dept", "A huge urgent cross-department strategic restructuring negotiation", estimated_hours=40.0)

labor expenses: [(180.0, None, 'repro_dept_head', '...'), (7200.0, None, 'repro_dept_head', '...')]
```

Both the routine (`request_expense()`-direct) and approval-required (`approve_decision()`) paths logged `task_id=None` - every labor `ExpenseRecord` this system has ever produced has a dead `task_id` field, the same "computed, never wired through" shape checkpoints 45-83 each closed, just on the write side instead of a missing read. Checkpoint 83's own new `budget expenses`/`/api/budget-expenses` surface (yesterday's fix) was already rendering `task=-` for every labor line as a result.

### 🔧 Fix

**`budgets.py`**: `approve_decision()` gained an optional `task_id: Optional[str] = None` parameter, passed straight through to its internal `request_expense()` call.

**`task_executor_v2.py`**: both labor-charging call sites now pass `task_id=task_id` (the value already computed two lines above either branch, at line 430) - the `approve_decision()` call and the direct `request_expense()` call.

Both changes are additive (new keyword-only parameter, default `None`) - no existing caller of `approve_decision()` or `request_expense()` needed updating, and a `DecisionResult` bridged from outside `task_executor_v2.py` (e.g. a future caller of `approve_decision()` with no task of its own) still gets `task_id=None`, same as before.

### 🧪 Validation

Re-ran the live repro above after the fix: both expenses now carry `task_1793541900` instead of `None`. (The two share one id because `decide_on_task()` derives it from `int(time.time())` - a pre-existing one-second-resolution limitation, unrelated to this fix and out of scope here; noted below instead of silently left for someone to rediscover.)

Extended `tests/test_budgets.py`'s `test_decision_bridge` (section 4) to pass a `task_id` through `approve_decision()` and assert it lands on the logged `ExpenseRecord` via `recent_expenses()`, plus a second call with no `task_id` confirming the default stays `None` for callers that don't have one.

Added `test_labor_expense_carries_real_task_id` to `tests/test_executor_hours_threading.py` (section 4) - drives a real `TaskExecutor.execute()` through both the routine (`request_expense()`-direct) and approval-required (`approve_decision()`) branches and asserts each logged labor expense's `task_id` is non-`None` and matches the `task_<timestamp>` shape `decide_on_task()` produces.

`python3 -m py_compile` clean on every tracked `.py` file. Ran the full 69-file suite (`for f in tests/test_*.py; do python3 "$f"; done`) twice back-to-back from a clean `main`, zero failures both times. `git grep approve_decision` confirmed every existing call site (budgets.py's own def, task_executor_v2.py, and the unrelated `agent_decisions.OrganizationDecisionMaker.approve_decision()`, a different method on a different class) uses keyword arguments, so the new parameter couldn't break a positional caller. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed afterward.

### Behavior change: none observable, one internal field corrected

No return value, status field, approval outcome, or dollar amount changed - `task_id` was already being persisted (as `None`) on every labor `ExpenseRecord`; this fix only corrects *what* gets persisted there. The one place this is newly visible to a human is checkpoint 83's own `budget expenses` CLI output and `/api/budget-expenses` dashboard panel, which will now show a real task identifier instead of `-` for labor charges going forward. Expenses already on disk from before this fix keep their recorded `task_id=None` - this is not a backfill.

### 📝 Next Steps

- **The escalated-branch task `"metrics"` key gap named by checkpoint 81** - unchanged, still open. Design question for the owner (does an escalated, not-executed task's result carry the agent's running metrics at all?).
- **`decide_on_task()`'s `task_id = f"task_{int(time.time())}"` has one-second resolution** - noticed in this session's own live validation (two `execute()` calls one line apart produced the identical `task_id`). Not fixed here: it's a pre-existing identifier-uniqueness gap unrelated to the write-side bug this checkpoint closed, and changing the id format is a bigger decision (does anything downstream depend on the current string shape - sort order, display, a test fixture?) than this session's scope. Flagging it here so it isn't rediscovered from scratch.
- All sixteen policy-question items from checkpoints 42-83's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default) - unchanged, still open, per checkpoints 42-83.
- The next session should either get an owner decision on one of the policy questions above, fix the `task_id` timestamp-resolution gap this session named, or look for a new non-policy gap the way checkpoints 45-84 each did.

---


# Daily Progress Report - October 31, 2026

## 💳 CHECKPOINT 83: `BudgetManager.expense_log` HAD A PER-CATEGORY TOTAL CONSUMER AND NOTHING THAT READ THE LEDGER ITSELF

**Session opened with `HEAD` clean and matching `origin/main` at `c79a9eb`** (checkpoint 82's own commit) - no stale-ref recovery needed, unlike checkpoints 53-81. Full `tests/test_*.py` suite (69 files) run clean before starting new work, confirming checkpoint 82 is intact.

### Took a new non-policy lead, since checkpoint 82's own Next Steps were policy questions or already-closed

Checkpoint 82's Next Steps named one open item (the escalated-branch `"metrics"` key gap from checkpoint 81) as an explicit design question for the owner, plus the same sixteen-item policy-question backlog carried since checkpoints 42-82, and stated "no new non-policy gap was found." Per CLAUDE.md's instruction to leave policy questions to the owner, this session surveyed the codebase for a new, self-contained, non-policy defect of the same "computed/persisted, zero human-facing consumer" shape checkpoints 45-82 each closed.

### 🐛 Proven live before touching anything

`budgets.py`'s `ExpenseRecord` (lines 36-44) carries five fields beyond `department`/`amount`/`category`: `description`, `task_id`, `agent_id`, and `timestamp`. Every real spend in this system - `request_expense()` (labor charges, LLM token charges) and `confirm_reservation()` (workflow-step approvals) - has populated all of them with real values and appended the record to `self.expense_log`, persisted to `data/budgets.json`'s `"expenses"` array on every `save()`, since the budget system existed.

But `expense_breakdown()` (added by an earlier checkpoint to close the *category*-total gap, and itself wired all the way through `performance.py`'s report, `main_v2.py`'s `report` command, and `static/dashboard.html`'s resource panel) only ever sums `amount` by `category` - it reads every record in `expense_log` and then discards `description`/`task_id`/`agent_id`/`timestamp` on the way out. `grep -rn "expense_log" --include=*.py --include=*.html .` outside `budgets.py`'s own read/write site and test files turned up nothing: no CLI command, no API route, no dashboard panel ever read an individual `ExpenseRecord`. A human could see "labor cost $630 this month" but had no way to see *which* task or agent that $630 came from, or the description attached at commit time - the same "aggregate had a reader, the ledger behind it didn't" gap `rollover_history()` closed for `rollover_log` at checkpoints 76-78, one field removed.

Confirmed live before the fix:
```
request_expense('engineering', 250.0, 'labor', description='Fix auth bug', task_id='task-42', agent_id='agent-dev-1')

Real ExpenseRecord on disk:
 department: engineering       amount: 250.0        category: labor
 description: Fix auth bug     task_id: task-42     agent_id: agent-dev-1
 timestamp: 2026-10-31T14:03:25.837806

Only consumer that reads expense_log at all: expense_breakdown()
 expense_breakdown(): {'labor': 250.0}
 -> task_id/agent_id/description/timestamp are not present anywhere in that result,
 and BudgetManager has no other method that returns expense_log entries themselves.
```

### 🔧 Fix

**`budgets.py`**: new `BudgetManager.recent_expenses(department=None)`, mirroring `rollover_history()` exactly - every `ExpenseRecord`, newest first, org-wide or scoped to one department, returned as the real dataclass objects (not re-summed).

**`main_v2.py`**: new `budget_expenses(department=None)` CLI function, printing each expense's timestamp, department, category, amount, agent/task identifiers (`-` when absent, same "absence means never recorded" convention `budget_history`'s rollover printer already follows), and description when present. Wired as `python main_v2.py budget expenses [department]` alongside the existing `budget history` subcommand, and added to the top-level usage banner.

**`web_server.py`**: new `build_budget_expenses_payload(department=None)`, calling straight through to `recent_expenses()` (same pattern as `build_budget_rollovers_payload`), and a new `GET /api/budget-expenses` route (optional `?department=`).

**`static/dashboard.html`**: new `#expense-panel`/`#expense-list`, mirroring the Budget Rollover History panel's markup; `loadBudgetExpenses()` fetches `/api/budget-expenses` and renders each record with `escapeHtml()` on every dynamic string, hidden entirely when nothing has been spent yet; wired into `refreshAll()`.

### 🧪 Validation

Extended `tests/test_budgets.py` with `test_recent_expenses_reads_back_individual_records` (section 11) - same shape as `test_rollover_history_reads_back_recorded_rollovers`: three real expenses across two departments, confirms org-wide and per-department filtering, newest-first ordering, and that `agent_id`/`description`/`amount`/`timestamp` all round-trip on the real objects.

Extended `tests/test_web_server.py` with two new tests (sections 35-36), mirroring tests 19-20 (`test_budget_rollovers_endpoint_exposes_a_real_recorded_rollover` / `test_dashboard_html_wires_up_the_budget_rollover_panel`) exactly: `test_budget_expenses_endpoint_exposes_a_real_recorded_expense` drives a real expense through a running server and confirms `GET /api/budget-expenses` reports every field (scoped and org-wide); `test_dashboard_html_wires_up_the_expense_panel` pins the panel markup, the `escapeHtml()` calls, and that `loadBudgetExpenses()` is wired into `refreshAll()`.

Ran `tests/test_budgets.py` and `tests/test_web_server.py` individually (all new sections green) and the full 69-file suite (`for f in tests/test_*.py; do python3 "$f"; done`) twice back-to-back, zero failures both times. `python3 -m py_compile` clean on every tracked `.py` file. Beyond the unit tests: ran the real CLI (`submit`/`process`/`budget expenses`) end-to-end in an isolated temp directory and confirmed `budget expenses engineering` printed the real labor and `llm_tokens` charges a genuine task execution produced; separately started the real `main_v2.py serve` dashboard server in another isolated temp directory and `curl`'d `POST /api/submit` + `POST /api/process` followed by `GET /api/budget-expenses`, confirming the live JSON payload carries the real `task_id`/`agent_id`/`description` values end-to-end over HTTP, and that the served HTML contains `id="expense-panel" hidden`. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed afterward, including after the ad-hoc live checks.

### Behavior change: none

Pure visibility fix. No return value, status field, or persisted schema changed shape - `recent_expenses()` is a new read-only method over data `expense_log` already held; no decision logic (budget approval, capacity, delegation) reads it, so nothing about what the system *does* changed, only what a human running `budget expenses` or opening the dashboard can now see about which task or agent incurred a given dollar of spend, and why.

### 📝 Next Steps

- **The escalated-branch task `"metrics"` key gap named by checkpoint 81** - unchanged, still open. Design question for the owner (does an escalated, not-executed task's result carry the agent's running metrics at all?).
- **A real `task_id` on labor expenses** - noticed in this session's own live validation (`approve_decision()`, budgets.py, only passes `agent_id` to `request_expense()`, never `task_id`, so every labor `ExpenseRecord`'s `task_id` is `None` even though the caller - `decide_on_task()` - knows the task) - not fixed here, since it's a write-side gap in a different method than the one this checkpoint touched, and not purely mechanical: `approve_decision()`'s signature would need a new parameter threaded from every call site, which is a bigger, judgement-free-but-not-trivial change than "add a missing read," worth its own session rather than folding into a visibility fix. Flagging it here so it isn't rediscovered from scratch.
- All sixteen policy-question items from checkpoints 42-82's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default) - unchanged, still open, per checkpoints 42-82.
- The next session should either get an owner decision on one of the policy questions above, fix the `approve_decision()` `task_id` gap this session named, or look for a new non-policy gap the way checkpoints 45-83 each did.

---


# Daily Progress Report - October 30, 2026

## 🕒 CHECKPOINT 82: `WorkflowInstance.started_at` WAS PERSISTED, NEVER LEFT `get_status()` — AND NO CONSUMER PRINTED ANY OF ITS THREE TIMESTAMPS

**Session opened with `HEAD` detached, two commits (`b92333b`, `698aa64` — checkpoints 80 and 81's own fixes) ahead of the local `main` ref but already present on `origin/main`** — a stale local ref from a prior session, same shape checkpoints 53-81 have each hit, not unpushed work. Fast-forwarded local `main` to it and confirmed with `git fetch` that `origin/main` already carried both commits; no push was needed for that reconciliation. Full `tests/test_*.py` suite (69 files) re-run clean before starting new work, confirming checkpoints 80-81 are intact.

### Took a new non-policy lead, since checkpoint 81's own Next Steps were policy questions or a design question needing an owner call

Checkpoint 81's Next Steps named one new item (the escalated-branch `"metrics"` key gap) explicitly as a design question for the owner ("does 'escalated, not executed' mean no metrics line by definition... worth an owner call before coding either answer"), plus the same sixteen-item policy-question backlog carried since checkpoints 42-81. Per CLAUDE.md's instruction to leave policy questions to the owner, this session searched for a new, self-contained, non-policy defect instead — surveying every production module for a field that is computed/persisted somewhere but never wired to where a human would see it, the same shape checkpoints 45-81 each used.

### 🐛 Proven live before touching anything

`workflows.py:119-121` declares `WorkflowInstance.created_at`/`started_at`/`completed_at` — all three round-tripped through `to_dict()`/`from_dict()` (lines 240-242) on every save/load, and `started_at` is set to a real timestamp by `start_instance()` (line 270) the moment an instance begins. But `get_status()` (lines 653-663) — the one dict every human-facing consumer reads (the CLI's `workflow status <id>`, `static/dashboard.html`'s workflow cards, and `/api/workflows`, which returns `get_status()`'s dict unmodified) — only ever returned `created_at` and `completed_at`. `started_at` was the only one of the three timestamp fields missing from the dict itself. Worse, neither human-facing consumer printed *any* of the three, even the two `get_status()` already supplied: `main_v2.py`'s `workflow_status()` (lines 460-476) prints `workflow_name`/`status`/`progress`/`current_step`/`error`/`step_statuses` with no timestamp line at all, and `static/dashboard.html`'s workflow-card renderer (`loadWorkflows()`) matched that same omission field-for-field.

Confirmed live before the fix, against a real instance:
```
real object: created_at='2026-10-30T14:11:48.388323' started_at='2026-10-30T14:11:48.388450' completed_at=None
get_status() keys: ['completed_at', 'created_at', 'current_step', 'error', 'instance_id', 'progress', 'status', 'step_statuses', 'workflow_name']
```
`started_at` is absent from the key list despite being a real, non-null value on the object one line above it. Every prior workflow checkpoint (53-56, 62-64, 69-71, 76) targeted step-level mechanics (dependencies, approval gates, retries, output schemas, execution) or the instance-list/web-route gap — none had audited the three plain timestamp fields on `WorkflowInstance` itself, which have no decision logic reading them and so never surfaced in a "field is read by nothing" grep sweep the way skill/trust/metrics fields did.

### 🔧 Fix

**`workflows.py`**: `get_status()` now includes `"started_at": instance.started_at` alongside the `created_at`/`completed_at` it already returned.

**`main_v2.py`**'s `workflow_status()`: three new print lines — `Created:`, `Started:` (or `(not started)` if `None` — can't happen today since `get_status()` is only reachable for an instance that already exists, but matches the `.get()`-guarded, absence-means-never-happened convention every other optional field in this file follows), and `Completed:` (or `(not completed)`).

**`static/dashboard.html`**'s `loadWorkflows()`: one new line per workflow card rendering all three timestamps, each through `escapeHtml()` like every other dynamic string on the card — same raw-ISO-string treatment the task-detail panel's own `task.created_at` line already uses (no `toLocaleString()` reformatting), for consistency with that existing convention rather than inventing a new one.

### 🧪 Validation

New `tests/test_workflow_timestamps_visibility.py`, 3 tests: `get_status()` carries a real `started_at` matching the object's own value (plus `created_at`/`completed_at` for completeness); the real CLI `workflow_status()` function, run through `main_v2.workflow_start()` on the real `bug_fix` template inside an isolated-cwd scratch directory (so the module-level `workflow_engine` singleton's relative `data/workflows.json` write never touches the repo's own data files), prints all three labeled lines with the real timestamp values in them; and `static/dashboard.html`'s `loadWorkflows()` source contains `escapeHtml(w.created_at...)`/`escapeHtml(w.started_at...)`/`escapeHtml(w.completed_at...)`.

Extended `tests/test_web_server.py`'s existing tests 21 (`test_workflows_endpoint_exposes_a_real_running_instance`) and 22 (`test_dashboard_html_wires_up_the_workflow_panel`) rather than adding new test functions there, since this is the same `/api/workflows` payload and the same rendered panel those tests already pin — just three more fields of each.

Ran `tests/test_workflow_timestamps_visibility.py` alone (all 3 green, real timestamps logged) and the full 69-file suite twice back-to-back, zero failures both times. `python3 -m py_compile` clean on every tracked `.py` file. Beyond the unit tests: started the real `main_v2.py serve` dashboard server and `curl`'d `POST /api/workflow/start` followed by `GET /api/workflows` against it, confirming the live JSON payload carries real `created_at`/`started_at`/`completed_at` values end-to-end through the actual HTTP route, not just the test harness's direct Python calls. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed afterward, including after the ad-hoc live server checks.

### Behavior change: none

Pure visibility fix. No return value, status field, or persisted schema changed shape beyond `get_status()`'s dict gaining one more already-existing key; no decision logic (budget, capacity, delegation, step execution) reads `started_at`, so nothing about what the system *does* changed — only what a human reading `workflow status <id>` or the dashboard's workflow cards can now see about when an instance actually began running, not just when it was created or finished.

### 📝 Next Steps

- **The escalated-branch task `"metrics"` key gap named by checkpoint 81** — unchanged, still open. Design question for the owner (does an escalated, not-executed task's result carry the agent's running metrics at all?).
- All sixteen policy-question items from checkpoints 42-81's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default) — unchanged, still open, per checkpoints 42-81.
- No new non-policy gap was found or left open by this session's own change beyond the one it closed — `started_at` was the only timestamp field missing from `get_status()`, and the CLI/dashboard now render all three consistently.
- The next session should either get an owner decision on one of the policy questions above, or look for a new non-policy gap the way checkpoints 45-82 each did.

---


## 📊 CHECKPOINT 81: CHECKPOINT 72 WIRED 3 OF 5 `PerformanceMetrics` FIELDS THROUGH — THE OTHER TWO STAYED DEAD

**Session opened with `HEAD` detached, one commit (`b92333b`, checkpoint 80's own `escapeHtml()` fix) ahead of the local `main` ref but already present on `origin/main`** - a stale local ref from a prior session, not unpushed work. Fast-forwarded local `main` to it and confirmed with `git fetch` that `origin/main` already carried it; no push was needed. Full `tests/test_*.py` suite (65 files) re-run clean before starting new work, confirming checkpoint 80 is intact.

### Took a new non-policy lead, since checkpoint 80's own Next Steps were all open policy questions

Checkpoint 80's Next Steps listed sixteen items, every one of them an unresolved owner-policy question carried forward from checkpoints 42-80 (token-cost rate, placeholder department heads, `must_approve_over_100k`, etc.) or explicitly marked "no new non-policy gap was found." Per CLAUDE.md's instruction to leave policy questions to the owner, this session searched for a new, self-contained, non-policy defect instead.

### 🐛 Proven live before touching anything

`agent_state.py:48-54` declares `PerformanceMetrics` with five fields - `tasks_completed`, `avg_quality_score`, `avg_completion_time_hours`, `avg_cost_per_task`, `error_rate` - all five updated identically, every task, by the same incremental-mean formula in `PerformanceMetrics.update()` (`agent_state.py:69-75`), and all five persisted to `data/agent_states.json` on every run (a real agent on disk already carried `"avg_completion_time_hours": 3.375, "avg_cost_per_task": 63.28125"`).

But `task_executor_v2.py`'s `DepartmentHeadAgent.run()` only ever copied three of those five into the `"metrics"` dict it returns (`avg_quality`, `tasks_completed`, `error_rate` - lines 772-775 pre-fix). `grep -rn "avg_cost_per_task\|avg_completion_time_hours" --include=*.py .` outside `agent_state.py`'s own declaration/update site turned up nothing in production code: not in `task_executor_v2.py`'s dict, not in `main_v2.show_task()`'s "Agent Metrics:" line (`main_v2.py:232-235`), not in `static/dashboard.html`'s matching renderer block (`dashboard.html:433-437`). This is literally the gap checkpoint 72 ("A task's own agent metrics were persisted to disk and never shown to a human") closed for the other three fields in the same dict - checkpoint 72 just didn't notice two of its five siblings.

Confirmed live with `tests/test_task_metrics_visibility.py`'s own harness before the fix: submitting and processing a real task produced `avg_cost_per_task=0.00122`/`avg_completion_time_hours=1.0` in the persisted `PerformanceMetrics`, while the `"metrics"` dict returned by `DepartmentHeadAgent.run()`, and both renderers reading it, never had those two keys at all.

### 🔧 Fix

**`task_executor_v2.py`** (completed-task branch of `DepartmentHeadAgent.run()`): added `"avg_cost_per_task"` and `"avg_completion_time_hours"` to the `"metrics"` dict, reading the same `self.agent_state.metrics` object the other three keys already read.

**`main_v2.py`**'s `show_task()`: extended the `"Agent Metrics:"` print line with `avg_cost_per_task=$X.XXXXX` (same `.5f` precision `token_cost` already uses) and `avg_completion_time_hours=X.XX`.

**`static/dashboard.html`**'s `renderTaskDetail()`: extended the matching `<dt>Agent Metrics</dt>` line the same way, reusing the existing `moneyPrecise()` helper for the cost field rather than inventing new formatting.

Left untouched: the escalated-task branch of `DepartmentHeadAgent.run()` has no `"metrics"` key at all (not three fields, not five) - a separate, pre-existing gap from this one. `agent_state.record_performance()` (and so `PerformanceMetrics.update()`) is called unconditionally before the completed/escalated branch even splits, so the data exists for an escalated task too; whether an escalated run's metrics should be surfaced the same way is a real design question (does "escalated, not executed" warrant showing the agent's running averages at all?), not the pure wiring gap this checkpoint fixed, so it's recorded here rather than folded into this fix.

### 🧪 Validation

Extended `tests/test_task_metrics_visibility.py` (no new test file - this is the same mechanism checkpoint 72's tests already pin, just two more fields of it) to assert `avg_cost_per_task`/`avg_completion_time_hours` are non-zero in the persisted dict, printed by `show_task()`, present in `dashboard.html`'s JS, and round-tripped unmodified through `GET /api/tasks/<id>` - mirroring each of the file's four existing tests exactly.

Ran `tests/test_task_metrics_visibility.py` alone (all 4 tests green, real non-zero values logged: `avg_cost_per_task=$0.00122`, `avg_completion_time_hours=1.00`) and the full 65-file suite twice back-to-back, zero failures both times. `python3 -m py_compile` clean on every tracked `.py` file. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed afterward.

### Behavior change: none

Pure visibility fix. No return value, status field, or persisted schema changed shape beyond gaining two more keys in an already-present dict; no decision logic (budget, capacity, delegation) reads these fields, so nothing about what the system *does* changed - only what a human reading `show_task()` or the dashboard can now see about an agent's own running cost/duration averages.

### 📝 Next Steps

- **The escalated-branch `"metrics"` key gap named above** - new, non-policy, but a real design question first: should an escalated task's result carry the agent's metrics at all, or does "escalated, not executed" mean no metrics line by definition (the convention `main_v2.py`'s own comment at line ~220 already states for `llm_provider`/`tokens_used`/`quality_score`)? Worth an owner call before coding either answer.
- All sixteen policy-question items from checkpoint 80's Next Steps (token-cost rate, placeholder department heads, `must_approve_over_100k`, `agent_decisions.py:57`'s task-id mismatch, `customer_satisfaction`, `EventBus.subscribe()`'s zero subscribers, `WorkflowStep.input_schema`/`timeout_minutes`/`retry_on_failure`/`max_retries`, `AgentProfile.capabilities`, `core.py`'s `agent_registry`/`skill_registry`, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`, the weekly-hours accumulator, `main_v2.run_agent()`'s injection point, `rollover_forfeiture_threshold`'s hardcoded default) - unchanged, still open, per checkpoints 42-80.
- The next session should either get an owner decision on one of the policy questions above (including the new escalated-metrics question this checkpoint raised), or look for a new non-policy gap the way checkpoints 45-81 each did.

---

# Daily Progress Report - October 28, 2026

## 🧹 CHECKPOINT 80: `#recs-list` WAS THE ONLY DYNAMIC PANEL ON THE DASHBOARD SKIPPING `escapeHtml()`

**Session opened with `HEAD` clean and matching `origin/main` at `c61b146`** (checkpoint 79's own commit) - no stale-ref recovery needed, unlike checkpoints 53-78.

### Took checkpoint 79's own named non-policy lead

Checkpoint 79's Next Steps named one concrete, non-policy gap in its own words: "The dashboard's `#recs-list` rendering (`static/dashboard.html`'s `loadReport()`) still does not call `escapeHtml()` on any recommendation field (`issue`, `action`, `agent`/`department`) the way other dynamic panels on that page do - every recommendation today is server-generated from department/agent names already validated elsewhere, so there is no live XSS path, but it's an inconsistency with the page's own convention." Self-contained (one rendering line, no policy call needed - "escape it like every other panel does" has an obvious meaning), unlike the policy-question backlog carried since checkpoints 42-79 (token-cost rate, placeholder department heads, `OrganizationDecisionMaker`, `must_approve_over_100k`, etc.), none of which a session can settle unilaterally.

### 🐛 Proven live before touching anything

```
$ grep -n "loadReport\|escapeHtml\|recs-list" static/dashboard.html
...
512:  return `<li><strong>${r.agent || r.department}</strong>: ${r.issue} — <span class="muted">${r.action}</span>${relief}</li>`;
```

Every other dynamic interpolation on this page - the task detail view, the performance panel, the resource panel, the strategy panel, the budget-rollover panel, the workflow panel, the ask-an-agent panel - routes its values through `escapeHtml()` before landing in `innerHTML`. `loadReport()`'s recommendation list (line 512) was the one holdout, interpolating `r.agent`/`r.department`/`r.issue`/`r.action` raw. Confirmed the fields themselves (traced through `performance.py`'s `get_recommendations()` and `budgets.py`'s `CapacityManager.recommend_actions()`) are always `agent.name`/`snap`'s department key, both sourced from `AgentState.profile`, itself populated from `config.json` at registration - not user-submitted text - so there is no live XSS path today, exactly as checkpoint 79 said. The gap was pure inconsistency with the page's own convention, not a live exploit, which is why it was correctly left as a non-policy lead rather than an urgent fix.

### 🔧 Fix

**`static/dashboard.html`**: `loadReport()`'s recommendation-list template literal now wraps `r.agent || r.department`, `r.issue`, and `r.action` each in `escapeHtml()`, matching every other dynamic panel on the page. `r.earliest_relief_at` is untouched - it was already rendered via `new Date(...).toLocaleString()`, a formatted timestamp, not raw text, the same reasoning that already exempts e.g. `money()`-formatted and `.toFixed()`-formatted values elsewhere on this page.

### 🧪 Validation

New `tests/test_web_server.py` test 34 (`test_dashboard_html_escapes_recommendation_fields`), same shape as `test_dashboard_html_wires_up_the_budget_rollover_panel`: fetches the real served `index.html`, isolates `loadReport()`'s own script body, and asserts `escapeHtml(r.agent || r.department)`, `escapeHtml(r.issue)`, and `escapeHtml(r.action)` are all present in the rendered source - so a future edit can't quietly drop the escaping again.

Ran `tests/test_web_server.py` alone (34 sections, all green) and the full 68-file suite (`for f in tests/test_*.py; do python3 "$f"; done`) twice back-to-back, zero failures both times. `python3 -m py_compile` clean on every tracked `.py` file. Beyond the unit tests: started the real `main_v2.py serve` dashboard server and `curl`'d `/`, confirming the served HTML carries `escapeHtml(r.agent || r.department)`, `escapeHtml(r.issue)`, and `escapeHtml(r.action)` verbatim, then `curl`'d `/api/report` against the live, un-seeded `_default_budget_manager`/`_default_capacity_manager` singletons and confirmed a real `underutilized`/`hiring_needed` recommendation pair renders through that path (no test data needed - the shipped `config.json` staffing already produces an over/under-utilized department pair at idle). `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed afterward, including the ad-hoc live server check.

### Behavior change: none

Pure defense-in-depth: the rendered text for every recommendation is unchanged for every recommendation that exists today (escaping plain department/agent names and formatted issue/action strings is a no-op visually), and no return value, status field, persisted schema, or CLI/API output shape changed. The only behavior difference is for a hypothetical future recommendation whose `issue`/`action`/`agent` text contained HTML-special characters - today's fix is the one that keeps that rendering safely instead of as markup, the same protection the task-detail panel already has for genuinely user-submitted text.

### 📝 Next Steps

- **`agent_decisions.py:57`'s `needs_approval_over_50k`/`high_budget` task-id mismatch** - unchanged, still open, per checkpoints 76-79. Policy question for the owner (what real signal "high budget" should key off).
- **`agent_state.py`'s `PerformanceMetrics.customer_satisfaction`** - unchanged, still open, per checkpoints 75-79. Policy question for the owner.
- **`core.py`'s `BaseAgent.supports_managed_tool_fallback`** - unchanged, still open, per checkpoints 75-79. Owner call: build the fallback it implies, or delete the attribute.
- **`WorkflowStep.input_schema` has zero production consumers** - unchanged, still open, per checkpoint 69. Policy question for the owner.
- **`AgentProfile.capabilities` has zero production consumers** - unchanged, still open, per checkpoint 68. Policy question for the owner.
- **`ceo`'s `must_approve_over_100k` constraint has no implementation attempt at all** - unchanged, still open, per checkpoint 68. Design question for the owner.
- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66. Policy question for the owner.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-79. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`**, and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-79. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **`main_v2.run_agent()` has no injection point for its budget/capacity managers or tasks file** - unchanged, still open, per checkpoint 71.
- **`core.py`'s `EventBus.subscribe()`/callback dispatch has zero registered subscribers anywhere** - unchanged, still open, per checkpoint 74.
- **`rollover_forfeiture_threshold`'s default of 0.5 is checkpoint 79's own guess**, not read from `config.json` - unchanged, still open, per checkpoint 79, same shape as every other hardcoded threshold in this codebase.
- Today's fix closed the one named non-policy lead from checkpoint 79; no new non-policy gap was found or left open by this session's own change (the `escapeHtml()` sweep touched exactly the one holdout line and nothing else needed it).
- The next session should either get an owner decision on one of the policy questions above, or look for a new non-policy gap the way checkpoints 45-80 each did.

---

# Daily Progress Report - October 27, 2026

## 📢 CHECKPOINT 79: A ROLLOVER'S FORFEITURE HAD A READ SURFACE SINCE CHECKPOINT 78, NO PUSH-SIDE SIGNAL

**Session opened with `HEAD` clean and matching `origin/main` at `90f4c25`** (checkpoint 78's own commit) - no stale-ref recovery needed this time, unlike checkpoints 53-78.

### Took checkpoint 78's own named non-policy lead

Checkpoint 78's Next Steps named one concrete, non-policy gap in its own words: "`rollover_log` now has a read surface (`budget history`, `/api/budget-rollovers`), but no automated alerting - today's fix is pull-only (an operator has to go look); there is still no push-side signal (e.g. a recommendation in `analytics.get_recommendations()`) when a rollover forfeits a large unused amount, the same gap shape `over_budget_departments()` closes for utilization but rollovers don't yet have for themselves." Self-contained (one new check inside an existing method, no policy call needed on *what* counts as a forfeiture worth flagging - "most of the period went unspent" already has an obvious meaning), unlike the policy-question backlog carried since checkpoints 42-78 (token-cost rate, placeholder department heads, `OrganizationDecisionMaker`, `must_approve_over_100k`, etc.), none of which a session can settle unilaterally.

### 🐛 Proven live before touching anything

```
>>> bm = BudgetManager(data_file='data/test_rollover_repro.json')
>>> budget = bm.allocate('engineering', 10000, period='daily')
>>> bm.request_expense('engineering', 500, category='labor', description='small task')
>>> budget.period_start = (now - 5 days).isoformat()  # force the period overdue
>>> bm.save()

>>> pa = PerformanceAnalytics()
>>> pa.get_recommendations()
[... agent-level entries only, nothing about engineering ...]

>>> 'budgets' in pa.get_recommendations.__code__.co_varnames
False   # get_recommendations() had no way to even be handed a BudgetManager

>>> bm.rollover_history()
[PeriodRollover(department='engineering', period='daily', ...,
                 spent_in_period=500.0, unused_forfeited=9500.0)]
```

`BudgetManager.rollover_log`/`rollover_history()` already had the real record - checkpoint 78 proved exactly that - but `get_recommendations()` (the one function both `main_v2.show_report()`'s CLI "Recommendations" section and the dashboard's `#recs-list` already read) took no `budgets` argument at all and had zero awareness that rollovers existed. `engineering` forfeiting 95% ($9,500 of $10,000) of a period is precisely the kind of signal `over_budget_departments()` already pushes for the opposite failure mode (too little budget) - underspend had no equivalent.

### 🔧 Fix

1. **`performance.py`**: `PerformanceAnalytics.get_recommendations()` gains a `budgets=None` parameter (same optional-injection shape `get_resource_summary()`/`generate_report()` already use, defaulting to the shared `_default_budget_manager` singleton) and a `rollover_forfeiture_threshold: float = 0.5` parameter, matching the hardcoded-default convention every other threshold in this module already follows (`over_budget_departments(threshold=0.9)`, `recommend_actions(over_threshold=0.85, under_threshold=0.3)` - none of them read from `config.json` either). For each department, only its *most recent* rollover (via `rollover_history()`, already newest-first) is considered - an old rollover either already prompted a reallocation or didn't, so re-flagging it on every call would just accumulate noise for a period long since closed. The forfeited ratio is computed against `spent_in_period + unused_forfeited` - the period's own known total - rather than the department's *current* `allocated`, which can have changed (re-`allocate()`d) since the reported period actually ran. Crossing the threshold appends a `"rollover_underspend"` recommendation, department-keyed (`{"type", "department", "issue", "action"}`) rather than agent-keyed like every recommendation type before it.
2. **`performance.py`**: `generate_report()`'s call site now passes `budgets=budgets` through (the method's own already-existing parameter) instead of calling `get_recommendations()` bare.
3. **`web_server.py`**: `build_report_payload()`'s call site now passes `budgets=budget_manager`, matching the line directly below it (`get_resource_summary(budgets=budget_manager, ...)`) instead of silently relying on the same default the CLI falls back to.
4. **Found while wiring step 2, not something step 1 could have been validated without**: `generate_report()`'s own "Recommendations" text section printed `rec['agent']` unconditionally - true of every recommendation type that existed before this one, so nothing had ever hit it, but the new department-keyed type has no `"agent"` key. Confirmed live: calling `generate_report()` with a real forfeited rollover crashed with `KeyError: 'agent'` instead of printing a report - exactly the kind of half-formed-answer-as-conclusion failure CLAUDE.md's "Never report unfinished work as finished" calls out. Fixed with the same `rec.get('agent') or rec.get('department')` fallback `static/dashboard.html`'s `loadReport()` already uses to merge agent-keyed and department-keyed recommendation lists into one `#recs-list` - one piece of code doesn't get to assume every entry's shape anymore.

### 🧪 Validation

New `tests/test_rollover_recommendation.py`, 5 tests: a 95%-forfeited rollover is flagged (exact department, percentage, and dollar amount in `issue`); a 30%-forfeited one (below the 0.5 threshold) is not; omitting `budgets` entirely still runs without raising (falls back to the shared singleton); a department with two rollovers on file is only judged on its latest one (first 95% forfeited, second only 10% - recommendation absent); and `generate_report()` prints the new entry instead of crashing on `KeyError('agent')`.

Ran `tests/test_rollover_recommendation.py` alone, then the full suite twice back-to-back (`for f in tests/test_*.py; do python3 "$f"; done`) - all green both times, including every pre-existing `get_recommendations()` consumer (`test_performance.py`, `test_effort_metrics.py`, `test_quality_trend_recommendation.py`, `test_performance_zero_average_crash.py`), none of which assert an exact-length recommendations list, so the new entry type couldn't silently break any of them even when the real `_default_budget_manager` singleton picks up a stale `data/budgets.json` left on disk - confirmed that file doesn't exist at session start, so these tests see an empty rollover history by default. `python3 -m py_compile` clean on every tracked `.py` file. Beyond the unit tests: ran the real `main_v2.py serve` dashboard server against a live, seeded `data/budgets.json` with a genuinely overdue, 95%-forfeited department and `curl`'d `/api/report`, confirming the `rollover_underspend` entry appears in the real JSON payload and the dashboard's `/` route still returns `200` rather than erroring on the new shape. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed afterward, including the ad-hoc live checks against real, non-test data files.

### Behavior change: yes, scoped

`get_recommendations()`'s and `generate_report()`'s "Recommendations" output can now include a new `rollover_underspend` entry - visible over the CLI, `/api/report`, and the dashboard's `#recs-list` - but *only* once a real department has actually rolled over a period having forfeited at least half of it. A system where no department has ever hit a period boundary, or where every rollover spent most of its allocation, sees no change in output shape or content. The `KeyError('agent')` fix is a pure crash fix with no behavior change for any recommendation type that existed before this one.

### 📝 Next Steps

- **`rollover_forfeiture_threshold`'s default of 0.5 is this session's own guess**, matching the hardcoded-default convention already used for `over_budget_departments`/`recommend_actions`, not read from `config.json`. Not flagged as a new gap on its own (no threshold in this codebase is config-driven yet), but if the owner ever decides thresholds *should* move into `config.json`, this one should move with them rather than being special-cased.
- **`agent_decisions.py:57`'s `needs_approval_over_50k`/`high_budget` task-id mismatch** - unchanged, still open, per checkpoints 76-78. Policy question for the owner (what real signal "high budget" should key off).
- **`agent_state.py`'s `PerformanceMetrics.customer_satisfaction`** - unchanged, still open, per checkpoints 75-78. Policy question for the owner.
- **`core.py`'s `BaseAgent.supports_managed_tool_fallback`** - unchanged, still open, per checkpoints 75-78. Owner call: build the fallback it implies, or delete the attribute.
- **`WorkflowStep.input_schema` has zero production consumers** - unchanged, still open, per checkpoint 69. Policy question for the owner.
- **`AgentProfile.capabilities` has zero production consumers** - unchanged, still open, per checkpoint 68. Policy question for the owner.
- **`ceo`'s `must_approve_over_100k` constraint has no implementation attempt at all** - unchanged, still open, per checkpoint 68. Design question for the owner.
- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66. Policy question for the owner.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-78. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`**, and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-78. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **`main_v2.run_agent()` has no injection point for its budget/capacity managers or tasks file** - unchanged, still open, per checkpoint 71.
- **`core.py`'s `EventBus.subscribe()`/callback dispatch has zero registered subscribers anywhere** - unchanged, still open, per checkpoint 74.
- The dashboard's `#recs-list` rendering (`static/dashboard.html`'s `loadReport()`) still does not call `escapeHtml()` on any recommendation field (`issue`, `action`, `agent`/`department`) the way other dynamic panels on that page do - every recommendation today is server-generated from department/agent names already validated elsewhere, so there is no live XSS path, but it's an inconsistency with the page's own convention. Non-policy, narrower than today's fix - left for a session of its own.
- The next session should either get an owner decision on one of the policy questions above, or take the non-policy lead directly above, or look for a new gap the way checkpoints 45-79 each did.

---

# Daily Progress Report - October 26, 2026

## 🔁 CHECKPOINT 78: `rollover_log` WAS RECORDED SINCE CHECKPOINT 77, READ BY NOTHING

**Session opened with `HEAD` detached three commits ahead of `main`/`origin/main`** - `git status` was clean, but `HEAD` sat at `bad541f` (checkpoint 77's own commit) while the local `main` ref and `origin/main` were both still at `a0c2453` (checkpoint 74's commit) - checkpoints 75, 76, and 77 existed on disk and in `DAILY_PROGRESS.md` but had never been fast-forwarded onto `main` or confirmed against the remote, the same stale-local-ref family of quirks checkpoints 53-77 have hit repeatedly. `git merge-base --is-ancestor main bad541f` confirmed a clean fast-forward before touching anything; `git checkout main && git merge --ff-only bad541f && git push origin main` recovered it (the push reported "Everything up-to-date" - `origin/main` already carried `bad541f`, only the local branch ref was stale). Nothing was at risk. Recorded per the project's own convention for this recurring quirk.

### Took checkpoint 77's own named non-policy lead

Checkpoint 77's Next Steps named one concrete, non-policy gap in its own words: "`rollover_log` has no CLI/web surface of its own yet... today's fix surfaces the *upcoming* countdown (`days_until_rollover`) in `status`/`/api/status`/the dashboard, but a rollover that already happened is only visible by reading `budget_manager.rollover_log` directly or the persisted `rollovers` array in `data/budgets.json` - there is no `budget history <dept>` CLI command or `/api/budget-rollovers` route yet." Self-contained (one new read accessor plus its CLI/API/dashboard consumers, no policy call needed - "show what already happened" has an obvious meaning), unlike the policy-question backlog carried since checkpoints 42-77 (token-cost rate, placeholder department heads, `OrganizationDecisionMaker`, `must_approve_over_100k`, etc.), none of which a session can settle unilaterally.

### 🐛 Proven live before touching anything

```
$ python3 main_v2.py status
💰 Budget & Capacity:
  Engineering     [████████░░] 2500/10000      engineering period resets in -1.9d  ← overdue, about to roll
...
$ grep -n "rollover_log" main_v2.py web_server.py
(no output - zero CLI or web consumers of the field BudgetManager has
persisted to data/budgets.json's "rollovers" array since checkpoint 77)
```

`BudgetManager.rollover_log` fires and persists a real `PeriodRollover` (department, period, when the old period started, what it spent, what unused allocation was forfeited) every time `_roll_if_due()` actually triggers - proven by backdating a real department's `period_start` and watching the record appear in `data/budgets.json` - but nothing in `main_v2.py` or `web_server.py` ever read it back. A human (or an operator checking `budget history` after the fact) had no way to see *what* rolled over and *when*, only the forward-looking countdown to the *next* one.

### 🔧 Fix

1. **`budgets.py`** gains `BudgetManager.rollover_history(department=None)` - the read side of `_roll_if_due()`'s write side. Calls `_roll_all_due()` first (the same "every real access path routes through the check" rule `get_budget()`/`organization_summary()` already follow), then returns matching `PeriodRollover` records sorted newest-first by `rolled_at` - the same ordering convention `WorkflowEngine.list_instances()` already uses for the same reason (operators care about the most recent event, not insertion order).
2. **`main_v2.py`** gains `budget_history(department=None)` and a new `budget history [department]` CLI command, wired into `main()`'s dispatch and usage text exactly like the existing `workflow <sub>` commands.
3. **`web_server.py`** gains `build_budget_rollovers_payload(department=None)` and a new `GET /api/budget-rollovers` route (optional `?department=` query param, via `parse_qs`), calling straight into the same `rollover_history()` the CLI command uses - so the two consumers can never disagree about what rolled over.
4. **`static/dashboard.html`** gains a "Budget Rollover History" panel (`loadBudgetRollovers()`), following the exact hidden-until-nonempty convention the Strategic Reallocation panel already established - most days nothing has rolled over yet, so the panel stays out of the way rather than showing an empty list.

### 🧪 Validation

`tests/test_budgets.py` gains a 10th test (`test_rollover_history_reads_back_recorded_rollovers`): two departments with overdue periods, neither touched yet (`rollover_log == []`), then confirms `rollover_history()` itself drives both rollovers, returns them newest-first (not insertion order), scopes correctly by department, and returns `[]` for a department that was never allocated. `tests/test_web_server.py` gains two new tests (renumbering sections 19-31 to 21-33 to keep the file's own sequential section numbering intact): one drives a real rollover through the live `BudgetManager` singleton and confirms `/api/budget-rollovers` reports it both org-wide and department-scoped; one pins the dashboard's HTML/JS wiring (panel visibility, `escapeHtml()` on every dynamic field, `loadBudgetRollovers()` wired into `refreshAll()`) the same way `test_dashboard_html_wires_up_the_strategy_panel` already does for its own panel.

Ran `tests/test_budgets.py` and `tests/test_web_server.py` (which already runs its whole suite twice back-to-back internally) with zero failures. Full 67-file suite run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Beyond the unit tests: drove a real `python3 main_v2.py budget history` and `budget history engineering` against a backdated, live-rolled department before writing any test; started the real `main_v2.py serve` dashboard server and `curl`'d `/api/budget-rollovers` (bare and `?department=engineering`) and confirmed the served HTML carries `id="rollover-panel" hidden`. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed after every run, including the ad-hoc live CLI/server checks against real, non-test data files.

### Behavior change: none

This is a pure read-addition - a new accessor, a new CLI command, a new GET route, a new dashboard panel. No existing return value, status field, persisted schema, or CLI/API output changed shape; `rollover_history()` is read-only aside from the same `_roll_all_due()` side effect `get_budget()`/`organization_summary()` already perform on every call.

### 📝 Next Steps

- **`agent_decisions.py:57`'s `needs_approval_over_50k`/`high_budget` task-id mismatch** - unchanged, still open, per checkpoints 76-77. Policy question for the owner (what real signal "high budget" should key off).
- **`agent_state.py`'s `PerformanceMetrics.customer_satisfaction`** - unchanged, still open, per checkpoints 75-77. Policy question for the owner.
- **`core.py`'s `BaseAgent.supports_managed_tool_fallback`** - unchanged, still open, per checkpoints 75-77. Owner call: build the fallback it implies, or delete the attribute.
- **`WorkflowStep.input_schema` has zero production consumers** - unchanged, still open, per checkpoint 69. Policy question for the owner.
- **`AgentProfile.capabilities` has zero production consumers** - unchanged, still open, per checkpoint 68. Policy question for the owner.
- **`ceo`'s `must_approve_over_100k` constraint has no implementation attempt at all** - unchanged, still open, per checkpoint 68. Design question for the owner.
- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66. Policy question for the owner.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-77. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`**, and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-77. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **`main_v2.run_agent()` has no injection point for its budget/capacity managers or tasks file** - unchanged, still open, per checkpoint 71.
- **`core.py`'s `EventBus.subscribe()`/callback dispatch has zero registered subscribers anywhere** - unchanged, still open, per checkpoint 74.
- **`rollover_log` now has a read surface (`budget history`, `/api/budget-rollovers`), but no automated alerting** - today's fix is pull-only (an operator has to go look); there is still no push-side signal (e.g. a recommendation in `analytics.get_recommendations()`) when a rollover forfeits a large unused amount, the same gap shape `over_budget_departments()` closes for utilization but rollovers don't yet have for themselves. Non-policy, narrower than today's fix - left for a session of its own.
- The next session should either get an owner decision on one of the policy questions above, or take the non-policy lead directly above, or look for a new gap the way checkpoints 45-78 each did.

---

# Daily Progress Report - October 25, 2026

## 🔄 CHECKPOINT 77: `DepartmentBudget.period` WAS RECORDED AND ROUND-TRIPPED, WITH NOTHING TO MEASURE IT AGAINST

**Session opened with `HEAD` detached two commits ahead of `main`/`origin/main`** - `git status` was clean, but `HEAD` sat at `e3d0845` (checkpoint 76's own commit) while the local `main` ref and `origin/main` were both still at `a0c2453` (checkpoint 74's commit) - checkpoints 75 and 76 existed on disk and in `DAILY_PROGRESS.md` but had never been fast-forwarded onto `main` or confirmed against the remote, the same stale-local-ref family of quirks checkpoints 53-76 have hit repeatedly. `git merge-base --is-ancestor main e3d0845` confirmed a clean fast-forward before touching anything; `git checkout main && git merge --ff-only e3d0845 && git push origin main` recovered it (the push reported "Everything up-to-date" - `origin/main` already carried `e3d0845`, only the local branch ref was stale). Nothing was at risk. Recorded per the project's own convention for this recurring quirk.

### Took one of checkpoint 76's own two non-policy leads, as it invited

Checkpoint 76's Next Steps named two concrete, non-policy gaps "left for a session of its own" rather than bolted onto that session's own change: `agent_decisions.py:57`'s `needs_approval_over_50k`/`high_budget` task-id mismatch (bordering on the still-open token-cost-rate policy question), and `budgets.py`'s `DepartmentBudget.period` - declared, set by every `allocate()`/`ensure_allocated()` call, read by nothing, despite `ensure_allocated()`'s own docstring describing rollover behavior the field never triggers. This session took the second: self-contained (one file's own unused field, no policy call needed on *what* a period should mean - "monthly" already has an obvious meaning), unlike the first which still needs an owner decision on what signal "high budget" should key off.

### 🐛 Proven live before touching anything

```
>>> b = BudgetManager(data_file='data/test_period_repro.json')
>>> budget = b.allocate('engineering', 10000, period='monthly')
>>> b.request_expense('engineering', 9500, category='labor', description='big sprint')
>>> budget.period, budget.spent
('monthly', 9500.0)
>>> # Raw persisted record: {"department": "engineering", "allocated": 10000,
>>> #  "period": "monthly", "spent": 9500.0, "reserved": {}}
>>> # Reloading a fresh BudgetManager against the same file, simulating the
>>> # next run 90 days later in the real world:
>>> b2 = BudgetManager(data_file='data/test_period_repro.json')
>>> b2.get_budget('engineering').spent
9500.0   # still carries last period's full spend, 90 days later
```

`period` had no companion timestamp recording when the current period began, so there was nothing even in principle to compare "now" against - the field could never have fired a rollover no matter how it was read, which is why no amount of searching found a reader for it.

### 🔧 Fix

1. **`budgets.py`** gains `PERIOD_LENGTHS_DAYS` (`daily`/`weekly`/`monthly`/`quarterly`/`annual` mapped to fixed day-counts - this project is standard-library only per `CLAUDE.md`, so real calendar-month arithmetic would need a dependency; documented as an approximation rather than hidden). `DepartmentBudget` gains `period_start` (defaults to allocation time) and two methods: `period_elapsed()` and `days_until_rollover()`. An unrecognized `period` string never elapses - the same absence-means-never-computed rule `earliest_relief()` already follows - rather than guessing a length for it.
2. **`BudgetManager._roll_if_due(budget)`** is the single lazy rollover checkpoint: once a budget's period has elapsed, it zeroes `spent`, advances `period_start` to now, and appends a new `PeriodRollover` record (department, period, the period that just ended, what it spent, and what unused allocation was forfeited) to a new persisted `rollover_log` - visible and auditable rather than `spent` silently resetting with no trace, per this project's "never report unfinished work as finished" spirit applied to the opposite direction (never erase *finished* work's record either). **`reserved` funds are deliberately left untouched** - they represent in-flight approvals a caller still expects to find by `reference_id` via `confirm_reservation()`/`cancel_reservation()`; clearing them at a period boundary would silently orphan a pending approval mid-flight. If more than one full period elapsed with nothing touching the budget (the system was down), this still only rolls once, into a period starting now - it does not replay each missed period - an honest, documented limitation of a lazy check with no background scheduler, not a hidden one.
3. **Every real access path now routes through the check**: `get_budget()` calls `_roll_if_due()` before returning; `request_expense()`, `reserve_funds()`, `confirm_reservation()`, and `cancel_reservation()` now call `self.get_budget()` instead of indexing `self.budgets` directly; `organization_summary()` and `over_budget_departments()` (which read the whole `self.budgets` dict at once) call a new `_roll_all_due()` first. There is no background scheduler anywhere in this project, so a lazy check on every real touch is the only point that will ever notice a period boundary passing between runs.
4. **`main_v2.py`'s `show_status()`** and **`web_server.py`'s `build_status_payload()`** both now surface `period`/`days_until_rollover` next to each department's existing budget bar/JSON (CLI and API read the exact same `DepartmentBudget` fields, so neither can drift from the other). **`static/dashboard.html`**'s department cards show the same countdown line under the existing Budget bar.

### 🧪 Validation

`tests/test_budgets.py` gains 4 new tests (sections 6-9, 9 total, each on its own isolated `data/test_budgets_*.json` file so one test's `rollover_log`/org-wide totals can't leak into another's assertions - unlike this file's first five tests, which already shared one file but only ever asserted on their own department's numbers): a real rollover fires once a backdated `period_start` crosses the period length, resets `spent` to 0, leaves a live reservation both present *and* still resolvable afterward through `confirm_reservation()`, leaves `allocated` untouched, and logs the exact `spent_in_period`/`unused_forfeited` amounts; the same rollover persists to disk and does not fire a second time on a second reload of the same file; a `period` name outside `PERIOD_LENGTHS_DAYS` never rolls even with a decade-old `period_start`; and `organization_summary()`/`over_budget_departments()` pick up an overdue rollover on a department they were never asked about by name via `get_budget()`.

Ran `tests/test_budgets.py` twice back-to-back with zero failures. Full 67-file suite run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. The CLI (`python3 main_v2.py status`) and the real running dashboard server (`curl`/a direct HTTP client against `/api/status`) were both driven live to confirm `period`/`days_until_rollover` actually appear in real output before any test was written, not just in the new unit tests. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed after every run (including the ad-hoc live CLI/API checks against real, non-test data files).

### ⚠️ Behavior change, called out per this project's own rule

Any department budget whose period has elapsed now resets `spent` to 0 (and its `period_start`) the next time anything touches it, instead of accumulating spend forever. In today's actual `data/budgets.json` this changes nothing yet (every `period_start` defaults to "now" on first allocation, and no real period has had 30+ days to elapse since this project started tracking budgets) - this is a forward-looking behavior change, not a retroactive one, and nothing in today's real data triggered a rollover during validation. `reserved` funds, `allocated` amounts, and every other budget/capacity/decision code path are untouched.

### 📝 Next Steps

- **`agent_decisions.py:57`'s `needs_approval_over_50k`/`high_budget` task-id mismatch** - unchanged, still open, per checkpoint 76. Policy question for the owner (what real signal "high budget" should key off).
- **`agent_state.py`'s `PerformanceMetrics.customer_satisfaction`** - unchanged, still open, per checkpoints 75-76. Policy question for the owner.
- **`core.py`'s `BaseAgent.supports_managed_tool_fallback`** - unchanged, still open, per checkpoints 75-76. Owner call: build the fallback it implies, or delete the attribute.
- **`WorkflowStep.input_schema` has zero production consumers** - unchanged, still open, per checkpoint 69. Policy question for the owner.
- **`AgentProfile.capabilities` has zero production consumers** - unchanged, still open, per checkpoint 68. Policy question for the owner.
- **`ceo`'s `must_approve_over_100k` constraint has no implementation attempt at all** - unchanged, still open, per checkpoint 68. Design question for the owner.
- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66. Policy question for the owner.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-76. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`**, and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-76. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **`main_v2.run_agent()` has no injection point for its budget/capacity managers or tasks file** - unchanged, still open, per checkpoint 71.
- **`core.py`'s `EventBus.subscribe()`/callback dispatch has zero registered subscribers anywhere** - unchanged, still open, per checkpoint 74.
- **`rollover_log` has no CLI/web surface of its own yet** (not a policy question, a narrower non-policy lead): today's fix surfaces the *upcoming* countdown (`days_until_rollover`) in `status`/`/api/status`/the dashboard, but a rollover that already happened is only visible by reading `budget_manager.rollover_log` directly or the persisted `rollovers` array in `data/budgets.json` - there is no `budget history <dept>` CLI command or `/api/budget-rollovers` route yet. Left for a session of its own since it's a new read surface (plus tests) rather than a one-line addition to an existing one.
- The next session should either get an owner decision on one of the policy questions above, or take the non-policy lead directly above, or look for a new gap the way checkpoints 45-77 each did.

---

# Daily Progress Report - October 24, 2026

## 🔁 CHECKPOINT 76: WORKFLOWS COULD BE WATCHED FROM THE DASHBOARD BUT NEVER DRIVEN FROM IT

**Session opened with `HEAD` detached one commit behind `main`/`origin/main`** - `git status` was clean, but `HEAD` sat at `a0c2453` (checkpoint 73's commit) while both the local `main` ref and `origin/main` were already at `e06d4e7` (checkpoint 75's own commit, the most recent). Recovered with `git checkout main && git pull origin main`, a plain fast-forward - nothing was at risk, just another instance of the stale-local-ref family of quirks checkpoints 53-74 hit repeatedly (checkpoint 72 had one clean session in between). Recorded per that convention, in case it resurfaces again.

### Swept for the gap shape that has paid off before: a read route with no matching write route

Checkpoint 75's Next Steps repeated the same policy-question backlog carried since checkpoints 42-75 (owner decisions on `WorkflowStep.input_schema`, `AgentProfile.capabilities`, `must_approve_over_100k`, the token-cost rate, placeholder department heads, `OrganizationDecisionMaker`, dead-code in `departments.py`, `WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`, a weekly-hours accumulator, `run_agent()`'s missing injection point, and `EventBus.subscribe()`'s zero subscribers) plus two concrete non-policy leads from checkpoint 75 itself (`PerformanceMetrics.customer_satisfaction` has no signal to compute it from; `BaseAgent.supports_managed_tool_fallback` gates a mechanism that was never built) - neither a unilateral call for an unattended run, same as checkpoint 75 judged them. Rather than re-opening either, this session widened the CLI/web-parity sweep checkpoint 75 ran for `agent-run` to cover every remaining CLI command: `grep -n "^def \|add_parser" main_v2.py` against `web_server.py`'s routing table. `workflow list/instances/status` (read) already had a web counterpart via `/api/workflows` (checkpoint 19/20-era). But `workflow start/next/complete/approve/retry` - the only way to actually *drive* a multi-step process (feature request, bug fix) forward, including clearing an approval gate or retrying a budget-blocked step - had none. `grep -n "self.path ==" web_server.py`'s `do_POST` body confirmed only `/api/submit`, `/api/process`, and `/api/agent-run` existed.

### 🐛 Proven live before touching anything

```
$ python3 main_v2.py workflow start bug_fix
✓ Started 'Bug Fix Workflow' -> instance bug_fix_1792850926_4464
$ curl -s -X POST http://127.0.0.1:18765/api/workflow/next -d '{"instance_id":"bug_fix_1792850926_4464"}'
{"error": "no such route: POST /api/workflow/next"}
```

A human watching the dashboard's existing (read-only) Workflows panel could see an instance was `awaiting_approval` or `escalated` and had no way to clear it without dropping to a terminal - the exact asymmetry checkpoint 75 found for `agent-run`, now found for every workflow-mutating command at once.

### 🔧 Fix

1. **`main_v2.py`'s `workflow_start()`** now returns the new instance's `instance_id` (`None` on an unknown template) instead of implicitly returning nothing - the one CLI function in this group whose caller needed a value back rather than just its printed side effects, since a web caller has to report back *which* instance it just created. The CLI's own call site (`workflow_start(sys.argv[3], sys.argv[4:])`) already discarded the return value, so this is additive - `python main_v2.py workflow start ...`'s own output is byte-for-byte unchanged.
2. **`web_server.py`** gains five new `POST` routes - `/api/workflow/start`, `/api/workflow/next`, `/api/workflow/complete`, `/api/workflow/approve`, `/api/workflow/retry` - plus one new `GET /api/workflow-templates` (template_id/name/step-count, the data `workflow list` already prints, needed so a caller can know which `template_id`s are even valid before calling `start`). Every handler follows the exact `_handle_submit`/`_handle_process`/`_handle_agent_run` shape: validate, call straight into `main_v2.workflow_*()` under the existing `_write_lock`/`_run_capturing_stdout`, then return that function's own printed log plus a fresh `workflow_engine.get_status()` - so a web caller sees exactly what the CLI would print and exactly what `workflow status <id>` would show afterward, never a reimplemented summary that could drift from either.
3. **`static/dashboard.html`**'s Workflows panel gains a "Start a workflow" form (template dropdown populated from the new `/api/workflow-templates` route, a free-text `key=value, key=value` input mapped to the same `input_pairs` shape the CLI's own `workflow start <id> key=value ...` parses) and, on every instance card, Next Step/Retry/Complete Step/Approve/Reject controls. The panel itself is no longer hidden until an instance exists - a human needs to see the start form *before* the first instance, not only after - replaced by a separate `#workflow-empty` placeholder that behaves the way the whole panel used to.

### 🐛 A second bug, found building the fix's own UI, before it reached a human

Proven live with Playwright against the real running server: clicking "Complete Step" called `/api/workflow/complete`, got back the real success log, wrote it into the card's `.wf-log` element - and then the very next `loadWorkflows()` call (fired by that same click handler, to refresh the card's new status) rebuilt `#workflow-list`'s `innerHTML` from scratch, replacing the node that log text had just been written to with a fresh, empty one. The result a human would actually see: the log line flashes for a moment and then vanishes, the moment the action that produced it finishes - this project's "truncated/missing result reaches a human" bug shape (checkpoint 74), self-inflicted in new code rather than inherited. Fixed by keeping each card's last action result in a small `wfLogs` object keyed by `instance_id`, read back into the freshly rendered card's `.wf-log` div on every `loadWorkflows()` call instead of left to default to empty - the same "state survives the next render" fix shape, applied before this ever shipped to `main`.

### 🧪 Validation

`tests/test_web_server.py` gains 8 new sections (21-28, renumbering the prior 21-23 agent-run sections to 29-31; 31 sections total, up from 23): `GET /api/workflow-templates` reflects `main_v2.WORKFLOW_TEMPLATES` itself, not a hand-typed copy; `POST /api/workflow/start` creates a real instance (visible immediately via the pre-existing `/api/workflows`) and rejects a missing/unknown `template_id` with the CLI's own message; `POST /api/workflow/next` advances a real instance and 404s a real-looking but nonexistent one; `POST /api/workflow/complete` actually executes the real `support` department's "triage" step (not a placeholder result) and 400s a missing `step_id`; `POST /api/workflow/approve` is proven on both sides of `_approver_qualifies()` - an unregistered/unqualified approver is rejected with the engine's own reason, and a real `tech_lead` agent (registered the same way `tests/test_workflow_approval_role.py` already proves `approve_step()` itself requires) actually clears the gate, committing the step's `$500` to real spend; `POST /api/workflow/retry` reports the engine's own "No blocked step to retry" on the always-reachable non-blocked case; and a dashboard-HTML test pins the new form/button wiring plus the exact `wfLogs[w.instance_id]` / `wfLogs[instanceId] = result.log` lines that are the second bug's fix, so a future refactor can't silently drop it. The pre-existing workflow-panel test's `'id="workflow-panel" hidden'` assertion was updated to match the panel's new always-visible behavior (see below) rather than left to rot.

Ran the file twice back-to-back with zero failures. Full 67-file suite (same file count as checkpoint 75 - this extended `test_web_server.py` rather than adding a new file, matching that file's own convention for new `web_server.py` routes) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. The dashboard UI itself was driven end-to-end with a real Chromium instance (Playwright) against a real running server before any test was written, including the sequence that exposed the second bug above. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed after every run.

### ⚠️ Behavior change, called out per this project's own rule

The Workflows panel is no longer hidden when no workflow instance exists - it now always shows the Start-a-workflow form, with a separate empty-state message in place of the list. This is a deliberate, visible UI change (not just a reporting change): previously a dashboard user with zero workflow instances saw no trace of the feature at all. No CLI output changed, no API response shape changed for any pre-existing route, and no decision/budget/capacity/delegation logic changed - `WorkflowEngine`, `TaskExecutor`, and every other `workflow_*()` function's actual behavior are untouched; this is new routes plus new UI calling existing functions exactly as the CLI already did.

### 📝 Next Steps

- **`agent_state.py`'s `PerformanceMetrics.customer_satisfaction`** - unchanged, still open, per checkpoint 75. Policy question for the owner (no realistic signal to compute it from in this simulation).
- **`core.py`'s `BaseAgent.supports_managed_tool_fallback`** - unchanged, still open, per checkpoint 75. Owner call: build the fallback it implies, or delete the attribute.
- **`WorkflowStep.input_schema` has zero production consumers** - unchanged, still open, per checkpoint 69. Policy question for the owner.
- **`AgentProfile.capabilities` has zero production consumers** - unchanged, still open, per checkpoint 68. Policy question for the owner.
- **`ceo`'s `must_approve_over_100k` constraint has no implementation attempt at all** - unchanged, still open, per checkpoint 68. Design question for the owner.
- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66. Policy question for the owner.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-75. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`**, and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-75. Policy question for the owner. (This session's own `tech_lead` approval test registers that agent only inside an isolated test process - it does not make `tech_lead` reachable in a real run.)
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **`main_v2.run_agent()` has no injection point for its budget/capacity managers or tasks file** - unchanged, still open, per checkpoint 71.
- **`core.py`'s `EventBus.subscribe()`/callback dispatch has zero registered subscribers anywhere** - unchanged, still open, per checkpoint 74.
- **A found-but-deliberately-unfixed mechanical bug** (not a policy question): `agent_decisions.py:57`'s `needs_approval_over_50k` constraint (declared for `sales_head` in `config.json`) checks `context.task_id.startswith("high_budget")`, but every real task_id main_v2.py ever generates is a zero-padded number (`submit_task()`'s `str(len(tasks) + 1).zfill(4)`) - the constraint can never fire in a real run, the same shape as the already-fixed `should_execute()`/`is_available()` gaps (checkpoints 84a2453-era), but left for a session of its own since fixing it well means picking what real signal "high budget" should key off (estimated_hours × a rate? a real cost field?), bordering on the same token-cost-rate policy question already open above rather than a pure mechanical rewire.
- **`budgets.py`'s `DepartmentBudget.period`** (declared, set by every `allocate()`/`ensure_allocated()` call, read by nothing) - found as a runner-up candidate this session, left for a session of its own: no code branches on its value and nothing rolls spend over when a period changes, despite `ensure_allocated()`'s own docstring describing period-rollover behavior the field never triggers. Self-contained, but a big enough accounting question (what should a period rollover actually do to `spent`/`reserved`?) to deserve its own increment rather than a bolt-on here.
- The next session should either get an owner decision on one of the policy questions above, or take one of the two non-policy leads directly above, or look for a new gap the way checkpoints 45-76 each did.

---

# Daily Progress Report - October 23, 2026

## 🤖 CHECKPOINT 75: THE AGENT Q&A LOOP HAD A WORKING CLI AND NO WEB ROUTE AT ALL

**Session opened with a clean `git status` and `HEAD` exactly matching `origin/main`** (`a0c2453`) - no detached-HEAD/stale-local-ref quirk this time.

### Swept for the gap shape that has paid off before: a CLI feature with zero web consumers

Checkpoint 74's Next Steps repeated the same policy-question backlog carried since checkpoints 42-74, plus one concrete non-policy lead explicitly scoped out ("not a unilateral call for an unattended run"): `core.py`'s `EventBus.subscribe()` callback dispatch, left for the owner to decide whether to wire or delete. Rather than touch that, this session re-ran the "CLI command, zero web route" sweep that already paid off for `workflows.py` (checkpoint 56-era) and `strategy.py` (checkpoint 8158a61) - `grep -n "add_parser\|^def " main_v2.py` against `web_server.py`'s `do_GET`/`do_POST` routing table. Every CLI command has a web counterpart except one: `main_v2.py`'s `agent-run` (the tool-calling Q&A loop built in `agent_loop.py` - a model that can call `get_department_budget`/`get_department_capacity`/`list_departments`/`list_tasks` mid-reasoning instead of inventing an answer) has existed with zero API route since the dashboard was built. `grep -n "agent-run\|agent_run\|run_agent" web_server.py static/dashboard.html` returned nothing.

### 🐛 Proven live before touching anything

```
$ python3 main_v2.py agent-run "What is engineering's budget?"
🤖 Agent (MOCK (available: mock))
   Tools available: get_department_budget, get_department_capacity, list_departments, list_tasks
   ...
     ✓ get_department_budget(department='engineering')
       -> { "department": "engineering", "allocated": null, ... }
MOCK: answered using get_department_budget
```

Then started the real dashboard server and hit the route a browser's "Ask an Agent" button would have to use:

```
$ curl -s -X POST http://127.0.0.1:18765/api/agent-run -d '{"question":"What is engineering budget?"}'
{"error": "no such route: POST /api/agent-run"}
$ curl -s -X POST http://127.0.0.1:18765/api/submit -d '{"description":"temp probe task","estimated_hours":1}'
{"task": {...}, "log": "..."}
```

Same server, same request shape - one route exists, the other doesn't. (The probe's task got written into the real `data/tasks.json`; reverted with `git checkout -- data/tasks.json` before any other work, per this project's "investigate before deleting/overwriting" rule for anything touching tracked files.)

### 🔧 Fix

1. **`web_server.py`** gains `_handle_agent_run()` and a new `POST /api/agent-run` route, built on the exact same pattern as `_handle_submit`/`_handle_process`: validate (`question` required and non-empty; `max_iterations` must parse as an int >= 1, same messages the CLI's own `--max-iterations` parsing already gives), then call `main_v2.run_agent()` through the existing `_run_capturing_stdout()`/`_write_lock` helper so the dashboard shows the identical trace the CLI prints - tool calls, the real result, any "stopped at iteration limit" warning - rather than a reimplemented summary that could drift from it. Nothing here mutates `data/*.json`: `run_agent()`'s tools are the same read-only registry `build_readonly_registry()` always builds, so no new write-lock exemption or state was needed.
2. **`static/dashboard.html`** gets a new "Ask an Agent" panel (question textarea, max-iterations field, button) between "Submit a Task" and "Tasks", plus `showAgentLog()`/the button's click handler. The response renders via `textContent` (`#agent-log`), same as the existing `#log` for submit/process - this text is a transcript that can embed arbitrary prior tool-result content, so it is never treated as markup.

### 🧪 Validation

`tests/test_web_server.py` gains 3 tests (sections 21-23, now 23 total in that file): a real question against the mock provider reaches `/api/agent-run` and the response log provably contains the actual tool call and its actual result (`get_department_budget(department='engineering')` / `MOCK: answered using get_department_budget`), not a placeholder; empty question, non-numeric `max_iterations`, and `max_iterations=0` each return a clean 400 with the CLI's own wording rather than a 500; and the dashboard HTML wiring test pins the panel's element IDs, the fetch call, and that `showAgentLog()` uses `textContent`, never `innerHTML`.

Ran the file twice back-to-back with zero failures. Full 75-file suite (74 existing + 0 new files, since this extended `test_web_server.py` rather than adding a new one, matching that file's own convention of one test-per-endpoint rather than one-file-per-endpoint) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed after every run.

### ⚠️ Not a behavior change

No decision, delegation, budget, or workflow logic changed, and no existing route's shape changed. `run_agent_loop()`, `run_agent()`, and `build_readonly_registry()` are untouched - this is purely a new, additive route plus a new, additive dashboard panel. The CLI's `agent-run` command is unaffected.

### 🔍 Found, not fixed (left for an owner call, per this project's "leave policy questions to the owner" rule)

- **`agent_state.py`'s `PerformanceMetrics.customer_satisfaction`** (declared since the first commit, default `0.0`) has no producer anywhere in the codebase and no realistic one to build from this simulation's current inputs - there is no customer-facing concept here at all; tasks come from a CLI/API submitter, not an external customer who could rate anything. Unlike `quality_score` (an honest, if limited, proxy computed from real execution signals - documented in `CLAUDE.md`), this field has *no* signal to compute from, so wiring it up now would mean fabricating a number, exactly the "convenient fiction" this project's conventions warn against. It is currently harmless only because nothing reads it either. Needs an owner decision: invent a proxy signal (and document what it actually measures), or formally retire the field.
- **`core.py`'s `BaseAgent.supports_managed_tool_fallback`** (class attribute, default `False`, present since the first commit) is never read anywhere, never overridden by `DepartmentHeadAgent` (the only real subclass), and doesn't correspond to any mechanism in `llm_provider.py` or `agent_loop.py` today - no "managed tool fallback" concept exists elsewhere in the code for it to gate. Looks like scaffolding for a feature that was never built rather than a wired flag with a missing reader. Needs an owner call: build the fallback it implies, or delete the attribute.

### 📝 Next Steps

- The two findings directly above are new leads for a future session - neither is a unilateral call for an unattended run.
- **`WorkflowStep.input_schema` has zero production consumers and no existing subject to check it against** - unchanged, still open, per checkpoint 69. Policy question for the owner.
- **`AgentProfile.capabilities` has zero production consumers** - unchanged, still open, per checkpoint 68. Policy question for the owner.
- **`ceo`'s `must_approve_over_100k` constraint has no implementation attempt at all** - unchanged, still open, per checkpoint 68. Design question (what signal represents cost) for the owner.
- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66. Policy question for the owner.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-72. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-72. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **`main_v2.run_agent()` has no injection point for its budget/capacity managers or tasks file**, unlike `build_readonly_registry()` which accepts them - unchanged, still open, per checkpoint 71.
- **`core.py`'s `EventBus.subscribe()`/callback dispatch has zero registered subscribers anywhere in the codebase** - unchanged, still open, per checkpoint 74.
- The next session should either get an owner decision on one of the policy questions above, or look for a new gap the way checkpoints 45-75 each did.

---

# Daily Progress Report - October 22, 2026

## ✂️ CHECKPOINT 74: A TRUNCATED TOOL RESULT READ AS A COMPLETE ONE, WITH NO SIGN ANYTHING WAS MISSING

**Session opened with `HEAD` detached one commit ahead of `main`/`origin/main`** - checkpoint 73's own commit (`0dc929b`) existed on disk but neither the local `main` branch nor (so a stale local ref suggested) `origin/main` pointed at it. Before touching anything else: `git checkout main && git merge --ff-only 0dc929b` fast-forwarded the local branch, and `git push origin main` reported "Everything up-to-date" - a fresh `git fetch origin main` then showed `origin/main` was already at `0dc929b` all along, so nothing was actually at risk; the detached `HEAD` was only a stale local ref, the same recovery checkpoints 53-71 hit repeatedly (and checkpoint 72's own note flagged as "in case it resurfaces"). Recorded here since it did resurface, not because anything needed saving this time.

### Swept files the gap-sweep hadn't named together before

Checkpoint 73's Next Steps repeated the same policy-question backlog carried since checkpoints 42-73, with no new non-policy lead. This session widened the sweep to `agent_loop.py` crossed against its one real caller, `task_executor_v2.py`, and its one direct human-facing consumer, `main_v2.py`'s `run_agent()` (the `agent-run` CLI command) - rather than re-running the dataclass-field sweep over files already covered twice. `AgentRunResult.messages` (`agent_loop.py:55`) is built on every run (populated at lines 114 and 147) and is the full conversation transcript: the original prompt, every assistant turn, and - critically - every tool's complete, untruncated result content fed back to the model. `grep -rn "\.messages\b" --include=*.py --include=*.html web_server.py static/dashboard.html main_v2.py task_executor_v2.py` and the same grep over `tests/*.py` both came back empty - the only field on `AgentRunResult` with zero references anywhere outside its own construction, not even a "was it set" test assertion.

### 🐛 Proven live before touching anything

`ToolCallRecord.result_preview` (same file, used by `main_v2.run_agent()` since checkpoint-era fix in `tests/test_agent_run_tool_result_visibility.py`) is sliced to `RESULT_PREVIEW_CHARS` (200) at the moment it's built - the rest of the string is gone by the time it reaches the CLI's print loop, and nothing in that loop ever said so. Seeded 8 tasks with long descriptions into a real `data/tasks.json` and ran the actual `agent-run` path:

```
$ python3 main_v2.py agent-run "What tasks has engineering worked on recently?"
     ✓ list_tasks()
       -> { "total_matching": 8, "showing": 8, "tasks": [ { "id": "0001", "description": "Task number 0: a reasonably long description so the JSON blob grows past two hundred characters wh
```

That line ends mid-word, with no closing brace and no ellipsis - indistinguishable, to a human reading it, from a tool that returned malformed JSON. The model that answered the question saw the complete 8-task list (confirmed via `result.messages`' matching "tool"-role entry); the human watching the same transcript saw strictly less than the model did, with no indication anything had been cut.

### 🔧 Fix

1. **`main_v2.py`'s `run_agent()`** now pulls the matching `"tool"`-role entry from `result.messages` for each `ToolCallRecord` (built in the same loop, same order, one per call including failed ones, so a plain `zip()` lines them up correctly) and, when that full content is longer than `RESULT_PREVIEW_CHARS`, prints `(truncated - re-run with --full-output to see all of it)` under the existing collapsed preview - the preview itself is unchanged for the common case where nothing was cut.
2. **New `--full-output` flag** on the `agent-run` command (`main_v2.py`'s argument parsing and usage/help text) passes `full_output=True` into `run_agent()`, which then prints the real, complete tool content instead of the truncated preview.
3. No change to `agent_loop.py`, `task_executor_v2.py`, `tools.py`, or any decision/budget/workflow logic - this is purely a CLI-output fix, reading a field the loop already produced.

### 🧪 Validation

New `tests/test_agent_run_full_output.py` (4 tests): a result seeded past 200 chars is marked truncated in the default view; `--full-output` (called directly and through `main_v2.main()`'s real `sys.argv` parsing) prints the complete content, provably including a task description that only appears past character 200 of the raw JSON, and never also claims to be truncated; a genuinely short result (`list_departments`) is never falsely marked truncated. Ran the new file twice back-to-back with zero failures. Full 74-file suite (73 existing + 1 new) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed after every run, per this project's documented suite-pollution caveat.

### ⚠️ Not a behavior change

No decision, delegation, budget, or workflow logic changed, and the default `agent-run` output is unchanged except for the new truncation marker appearing only when content was actually cut (verified it never appears for a short result). `--full-output` is strictly opt-in. No other command's output, and no API response shape, changes.

### 📝 Next Steps

- **`WorkflowStep.input_schema` has zero production consumers and no existing subject to check it against** - unchanged, still open, per checkpoint 69. Policy question for the owner.
- **`AgentProfile.capabilities` has zero production consumers** - unchanged, still open, per checkpoint 68. Policy question for the owner.
- **`ceo`'s `must_approve_over_100k` constraint has no implementation attempt at all** - unchanged, still open, per checkpoint 68. Design question (what signal represents cost) for the owner.
- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66. Policy question for the owner.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-72. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-72. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **`main_v2.run_agent()` has no injection point for its budget/capacity managers or tasks file**, unlike `build_readonly_registry()` which accepts them - unchanged, still open, per checkpoint 71.
- **`core.py`'s `EventBus.subscribe()`/callback dispatch has zero registered subscribers anywhere in the codebase** - found as a runner-up candidate this session and deliberately left for a session of its own: `emit()`'s callback loop (core.py:54-58) is permanently a no-op, distinct from the trace-file logging `emit()` also does (which main_v2.py's `print_trace()` does consume). Needs an owner call on whether to wire a real live listener (e.g. a budget-threshold callback) or delete the dead mechanism - not a unilateral call for an unattended run.
- The next session should either get an owner decision on one of the policy questions above, or look for a new gap the way checkpoints 45-74 each did.

---

# Daily Progress Report - October 21, 2026

## 🤝 CHECKPOINT 73: A DELEGATION'S OWN REASONING NEVER REACHED A HUMAN READING THE RESULT

**Session opened with a clean `git status` and `HEAD` exactly matching `origin/main`** - second session running with no detached-HEAD/stale-local-ref quirk, after seventeen straight occurrences at checkpoints 53-71 and the first clean session at checkpoint 72. Nothing to fix here; noted in case it resurfaces.

### Took the lead checkpoint 72 left on file

Checkpoint 72's own Next Steps repeated the same backlog of policy/design questions this project has carried since checkpoints 42-72, plus one concrete, non-policy lead found as a "runner-up candidate" during that session's sweep but deliberately left for a session of its own: `result["delegated_from"]`/`result["delegation_reasoning"]` (`task_executor_v2.py:361,363`) have zero production readers, the same shape of gap checkpoint 72 had just fixed for `result["metrics"]`. `grep -rn "delegated_from\|delegation_reasoning"` confirmed this was still exactly true - both fields appear only at their declaration (`task_executor_v2.py:361,363`) and inside `tests/test_delegation.py`/`tests/test_delegate_to_tool.py`'s own "was it set on the result dict" assertions. Neither `main_v2.py` nor `static/dashboard.html` reads either field, even though both already print the closely related `delegation_chain` (the full hand-off path) from the very same result dict, one key away.

### 🐛 Proven live before touching anything

Ran a real, two-department delegation through the actual production code path - `DepartmentHeadAgent.run()` -> `AgentDecisionEngine.find_best_delegate()` -> `DepartmentHeadAgent.delegate_task()` - using the same isolated-registry pattern `tests/test_delegation.py` already uses (engineering strongly dislikes its own work, design is the better candidate):

```
agent_id (executed by): design_head
delegated_from: engineering_head
delegation_chain: ['engineering_head']
delegation_reasoning: Delegating to Design Head who has higher affinity (0.9 difference)
```

Fed that exact result into a real `data/tasks.json` and called `main_v2.show_task()` with stdout captured:

```
  Delegation Chain: engineering_head
```

No `Delegated From` line, and critically, no trace of the reasoning sentence anywhere in the output - the one piece of this that explains *why* the hand-off happened had no surface at all, CLI or dashboard. (For this single-hop case, `delegation_chain`'s one entry happens to be the same string as `delegated_from` - that's a coincidence of a one-hop chain, not the field being surfaced; a longer chain's `delegated_from` is the *immediate* delegator, not necessarily the chain's only or final entry, and the reasoning text was never printed regardless of chain length.)

### 🔧 Fix

1. **`main_v2.py`'s `show_task()`** (~line 242) gains two new `.get()`-guarded lines, `Delegated From` and `Delegation Reasoning`, placed directly after the existing `Delegation Chain` line - same convention every other optional field in this function already follows.
2. **`static/dashboard.html`'s task-detail renderer** gets the matching two `if (result.x)` blocks in the same position, each passed through `escapeHtml()` - unlike checkpoint 72's `metrics` fields (plain numbers the system itself computed), `delegation_reasoning` is a free-text sentence built from a department's config-declared display name, so it gets the same escaping every other text field (tool errors, `delegation_declined`) already uses.
3. **`web_server.py`'s `GET /api/tasks/<id>`** needed no change - confirmed again (same as checkpoint 72 found for `metrics`) that this route returns the task dict unmodified with no field allowlist, so both fields were already reaching any API consumer.

### 🧪 Validation

New `tests/test_delegation_detail_visibility.py` (4 tests): a real delegation's `show_task()` output contains both the exact delegating agent's id and the exact reasoning sentence (not just the string "Delegated From"); a task that actually ran through `main_v2.submit_task()`/`process_tasks()` without delegating has neither line, with an explicit assertion that the result truly carries no `delegated_from` key so the negative check isn't vacuous; `static/dashboard.html`'s source contains both guards, both labels, and both `escapeHtml()` calls; and a live `GET /api/tasks/<id>` against the real `ThreadingHTTPServer` returns both fields intact, pinning the one place this checkpoint found already correct.

Ran the new file twice back-to-back with zero failures. Full 66-file suite (65 existing + 1 new) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed after every run, per this project's documented suite-pollution caveat.

### ⚠️ Not a behavior change

No decision, delegation, budget, or workflow logic changed - `AgentDecisionEngine.find_best_delegate()`, `DepartmentHeadAgent.delegate_task()`, and `TaskExecutor.execute()` are untouched. This is purely additive presentation: two new lines in the CLI's `show` output and two new entries in the dashboard's task-detail view, both shown only when a task was actually delegated and already had this data computed. No other command's output, and no API response shape, changes.

### 📝 Next Steps

- **`WorkflowStep.input_schema` has zero production consumers and no existing subject to check it against** - unchanged, still open, per checkpoint 69. Policy question for the owner.
- **`AgentProfile.capabilities` has zero production consumers** - unchanged, still open, per checkpoint 68. Policy question for the owner.
- **`ceo`'s `must_approve_over_100k` constraint has no implementation attempt at all** - unchanged, still open, per checkpoint 68. Design question (what signal represents cost) for the owner.
- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66. Policy question for the owner.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-72. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-72. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **`main_v2.run_agent()` has no injection point for its budget/capacity managers or tasks file**, unlike `build_readonly_registry()` which accepts them - unchanged, still open, per checkpoint 71. The same is true of `main_v2.process_tasks()` itself (confirmed again this session, working around it the same way checkpoint 71 did: isolating the delegation scenario's own executor explicitly, then injecting its real result into an isolated `tasks.json` rather than routing through `process_tasks()`'s shared global singletons).
- The next session should either get an owner decision on one of the policy questions above, or look for a new gap the way checkpoints 45-73 each did.

---

# Daily Progress Report - October 20, 2026

## 📈 CHECKPOINT 72: A TASK'S OWN AGENT METRICS WERE PERSISTED TO DISK AND NEVER SHOWN TO A HUMAN

**Session opened with a clean `git status` and `HEAD` exactly matching `origin/main`** - no detached-HEAD/stale-local-ref quirk this time, breaking the seventeen-session-long streak (checkpoints 53-71) of that same recovery. Nothing to fix here; noted in case it resurfaces.

### Swept files no prior sweep had named

Checkpoint 71's Next Steps repeated the same backlog of policy/design questions this project has carried since checkpoints 42-71, plus one scoping note (`main_v2.run_agent()`'s missing injection point) explicitly called out of scope for a single increment - none a unilateral call for an unattended run, per this project's "leave policy questions to the owner" rule. Rather than re-running the dataclass-field sweep already done twice over `agent_state.py`, `agent_decisions.py`, `budgets.py`, `performance.py`, `workflows.py`, `tools.py`, `strategy.py`, `core.py`, and (checkpoint 71) `agent_loop.py`, this pass widened the net to files no prior checkpoint had named for that sweep: `llm_provider.py`, `task_executor_v2.py`, `web_server.py`, `main_v2.py`, `visualization.py`, `departments.py`, and `static/dashboard.html`.

`DepartmentHeadAgent.run()`'s `"completed"` return (`task_executor_v2.py:770-774`) builds a real `metrics` dict - `avg_quality` (the agent's running average quality score), `tasks_completed`, and `error_rate` - straight off `self.agent_state.metrics`, not a placeholder. `grep -rn '"metrics"\|\.get(.metrics' --include=*.py .` across the whole tree turns up exactly two other hits outside that declaration: `agent_state.py:206` (an unrelated, differently-shaped `agent_data["metrics"]` key on disk) and `tests/test_executor_result_fields.py:109`, which only asserts `isinstance(result.get("metrics"), dict) and "avg_quality" in result["metrics"]` - a "was it set" check, not a consumer. `main_v2.show_task()` and `static/dashboard.html`'s task-detail renderer both print `Summary`/`Analysis`/`LLM Provider`/`Tokens Used`/`Quality Score`/`Tool Calls`/`Delegation Chain`/`Staff Contributions` from the same `result` object - and both silently skip `metrics`, sitting right next to `quality_score` in the dict the whole time.

### 🐛 Proven live before touching anything

```
$ python3 main_v2.py submit "Quick typo fix in docs" --hours 1
$ python3 main_v2.py process --sequential
$ python3 -c "import json; t=json.loads(open('data/tasks.json').read())[0]; print(t['result']['metrics'])"
{'avg_quality': 4.0, 'tasks_completed': 1, 'error_rate': 0.0}
$ python3 main_v2.py show 0001
...
  LLM Provider: mock
  Tokens Used: 122 ($0.00122)
  Quality Score: 4.0
  Tool Calls: 1 (0 failed)
  Staff Contributions: ...
```

A real, non-zero, already-persisted `metrics` dict - and no "Metrics" line anywhere in the CLI's own `show` output. `grep -n "result\." static/dashboard.html` confirmed the dashboard's JS renderer mirrors the exact same gap field-for-field.

### 🔧 Fix

1. **`main_v2.py`'s `show_task()`** (~line 232) prints one new line, `Agent Metrics: avg_quality=X.XX, tasks_completed=N, error_rate=X.X%`, right after `Quality Score` - same `result.get('metrics')` guard every other optional field in this function already uses, so a never-executed task (queued, or escalated before execution) shows nothing new.
2. **`static/dashboard.html`'s task-detail renderer** gets the matching `if (result.metrics)` block in the same position, formatting `avg_quality` to two decimals and `error_rate` as a percentage in plain text (no user-controlled strings here, so no `escapeHtml()` call is needed - unlike the adjacent tool-error and delegation fields, every value in this block is a number the system itself computed).
3. **`web_server.py`'s `GET /api/tasks/<id>`** needed no change - it already returns the task dict unmodified (no field allowlist), so API consumers have had `metrics` since that route shipped. Confirmed this explicitly rather than assuming it, since `/api/tasks` (the list view, via `_task_summary()`) *does* allowlist fields and would have been the wrong place to add this.

### 🧪 Validation

New `tests/test_task_metrics_visibility.py` (4 tests): a real processed task's `show_task()` output contains the exact `avg_quality`/`tasks_completed`/`error_rate` values read back from `data/tasks.json` (not just the string "Agent Metrics"); a queued, never-run task's output has no such line; `static/dashboard.html`'s source contains the matching `result.metrics` guard and label; and a live `GET /api/tasks/<id>` against the real `ThreadingHTTPServer` (same pattern as `tests/test_web_server.py`) returns the task with `result.metrics` intact, pinning the one place this checkpoint found already correct so a future field-allowlist refactor there doesn't quietly reintroduce the same gap.

Ran the new file twice back-to-back with zero failures. Full 65-file suite (64 existing + 1 new) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed after every run, per this project's documented suite-pollution caveat.

### ⚠️ Not a behavior change

No decision, delegation, budget, or workflow logic changed - `DepartmentHeadAgent.run()`, `TaskExecutor.execute()`, and `PerformanceMetrics` are untouched. This is purely additive presentation: one new line in the CLI's `show` output and one new block in the dashboard's task-detail view, both shown only when a task actually ran and already had this data computed. No other command's output, and no API response shape, changes.

### 📝 Next Steps

- **`WorkflowStep.input_schema` has zero production consumers and no existing subject to check it against** - unchanged, still open, per checkpoint 69. Policy question for the owner.
- **`AgentProfile.capabilities` has zero production consumers** - unchanged, still open, per checkpoint 68. Policy question for the owner.
- **`ceo`'s `must_approve_over_100k` constraint has no implementation attempt at all** - unchanged, still open, per checkpoint 68. Design question (what signal represents cost) for the owner.
- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66. Policy question for the owner.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-71. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-71. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **`result["delegated_from"]`/`result["delegation_reasoning"]` (`task_executor_v2.py:361,363`) have zero production readers**, same shape as this checkpoint's own fix - found as a runner-up candidate this session and ruled out only because the closely related `delegation_chain` field is *already* surfaced in both `main_v2.py` and the dashboard, so fixing this one well means deciding how much delegation detail those views should carry (a presentation call, not a pure wiring fix). Worth a session of its own.
- **`main_v2.run_agent()` has no injection point for its budget/capacity managers or tasks file**, unlike `build_readonly_registry()` which accepts them - unchanged, still open, per checkpoint 71.
- The next session should either get an owner decision on one of the policy questions above, or take the `delegated_from`/`delegation_reasoning` lead this session left on file, or look for a new gap the way checkpoints 45-72 each did.

---

# Daily Progress Report - October 19, 2026

## 🔍 CHECKPOINT 71: A SUCCESSFUL TOOL CALL'S REAL RESULT NEVER REACHED A HUMAN READING `AGENT-RUN`

**Session opened with the same git-state quirk flagged for the seventeenth session running (checkpoints 53-70)** - `git status` showed a clean tree, but `HEAD` was detached, this time two commits ahead of the local `main` ref (checkpoints 69 and 70's own commits). `git fetch origin main` confirmed `origin/main` already matched `HEAD` exactly - both prior checkpoints' commits had reached the remote; only the local `main` ref and cached `remotes/origin/main` were stale. Recovered with `git checkout -B main origin/main` (equivalent fast-forward, since `HEAD` was already `origin/main`'s commit). Seventeenth occurrence in a row - still worth someone with container-level access looking into.

### Looked for a new gap the way checkpoints 45-70 each did

Checkpoint 70's own Next Steps repeated the same backlog of policy questions this project has carried since checkpoints 42-70 - none a unilateral call for an unattended run - and noted "no single most-promising lead is on file this time," so this sweep started cold, the same way checkpoint 66's did.

Rather than re-running checkpoint 70's exact sweep (dataclass fields across `agent_state.py`, `agent_decisions.py`, `budgets.py`, `performance.py`, `workflows.py`, `tools.py`, `strategy.py`, `core.py` - already swept clean twice), this pass widened the net to `agent_loop.py` - the multi-turn tool-calling loop added recently and not named in any prior sweep's file list - and its one consumer, `main_v2.py`'s `run_agent()` (the `agent-run` CLI command). `grep -rn "result_preview"` turned up exactly two lines in the whole tree: the field's declaration on `ToolCallRecord` (`agent_loop.py:41`) and its one write site (`agent_loop.py:126`) - no reader anywhere, not in `main_v2.py`, not in `task_executor_v2.py`, not in any test. The field's own docstring states its purpose directly: "this is only for humans reading a summary, where a 20KB JSON blob per call is noise" - built for a reader that never got wired up.

### 🐛 Proven live before touching anything

Ran the real CLI end-to-end in an isolated temp directory with a copy of `config.json`:

```
$ python3 main_v2.py agent-run "What is the engineering department's budget status?"
🤖 Agent (MOCK (available: mock))
   Tools available: get_department_budget, get_department_capacity, list_departments, list_tasks
   Question: What is the engineering department's budget status?

   Tool calls:
     ✓ get_department_budget(department='engineering')

MOCK: answered using get_department_budget

   [2 iteration(s), 1/1 tool calls ok, ~30 tokens]
```

A checkmark and the call's arguments - nothing about what the tool actually returned. Confirmed the real value was there all along, just never printed, with a direct call into the loop:

```
>>> result = run_agent_loop("What is the engineering department's budget status?", provider, registry)
>>> result.tool_calls[0].result_preview
'{\n  "department": "engineering",\n  "allocated": null,\n  "note": "No budget has been allocated for this department yet."\n}'
```

The model used that JSON to answer; a human watching the same transcript had no way to know whether a budget existed at all, let alone its number - for every tool, on every `agent-run` call, since the loop shipped.

### 🔧 Fix

`main_v2.py`'s `run_agent()` per-call print loop (`run_agent`, ~line 490) now prints `result_preview` on a second line under each *successful* call, collapsed to one line with `" ".join(call.result_preview.split())` - `result_preview` is pretty-printed JSON for some tools, and a human scanning a list of calls needs a scan, not a reformatted document dropped into the middle of it. Failed calls are untouched: their `error` code already prints in the same line as before, and their `content` is the same descriptive text duplicated, so a second preview line there would just be noise.

```
     ✓ get_department_budget(department='engineering')
       -> { "department": "engineering", "allocated": null, "note": "No budget has been allocated for this department yet." }
```

### 🧪 Validation

New `tests/test_agent_run_tool_result_visibility.py` (3 tests, run through the real `main_v2.run_agent()` CLI function with stdout captured, same `IsolatedCwd` pattern as `tests/test_main_cli_core.py`): a successful call's real result reaches the printed output; a multi-line JSON preview collapses to exactly one `->` line with no embedded newline; a second, different tool (`list_departments`) also gets its real result shown, proving the fix is general rather than special-cased to the budget tool. The first test asserts on the response's JSON *keys* (`"department"`, `"allocated"`) rather than their values - a first pass asserting the literal "no budget allocated" message passed alone but failed when run second in the full suite, because `main_v2.run_agent()` binds the shared `budgets.budget_manager` singleton with no injection point, and that singleton loads at import time from whatever `data/budgets.json` happens to exist in the repo root at that moment - including the real file this project's own `CLAUDE.md` documents the suite leaving behind. Rewrote to assert the shape the tool always returns instead of one branch's content, then confirmed both branches pass: ran the file fresh (no budget file present) and again after allocating a real `engineering` budget in the repo root first (simulating exactly the suite-pollution scenario that broke the first version).

Ran the new file twice back-to-back with zero failures. Full 64-file suite (63 existing + 1 new) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. `data/agent_states.json`/`data/performance_metrics.json` restored and `data/budgets.json`/`data/workflows.json` removed after every run, per this project's own documented suite-pollution caveat - the same caveat this checkpoint's test had to be rewritten around.

### ⚠️ Not a behavior change

No decision, delegation, budget, or workflow logic changed - `get_department_budget`, `get_department_capacity`, `list_departments`, `list_tasks`, and `run_agent_loop()` itself are untouched. This is purely additive CLI output: two new lines per successful tool call in `agent-run`'s transcript, printed only when `agent-run` is actually invoked. No other command's output changes.

### 📝 Next Steps

- **`WorkflowStep.input_schema` has zero production consumers and no existing subject to check it against** - unchanged, still open, per checkpoint 69. Policy question for the owner.
- **`AgentProfile.capabilities` has zero production consumers** - unchanged, still open, per checkpoint 68. Policy question for the owner.
- **`ceo`'s `must_approve_over_100k` constraint has no implementation attempt at all** - unchanged, still open, per checkpoint 68. Design question (what signal represents cost) for the owner.
- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66. Policy question for the owner.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-70. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-70. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **The repeated git-state quirk at session start** - seventeenth session in a row - still worth someone with container-level access looking into.
- **`main_v2.run_agent()` has no injection point for its budget/capacity managers or tasks file**, unlike `build_readonly_registry()` which accepts them - the global-singleton coupling this checkpoint's own test had to work around. Not fixed here (would mean threading parameters through the CLI dispatch, out of scope for today's one-increment rule) - worth a session of its own if `agent-run` grows more tests that need isolated state.
- The next session should either get an owner decision on one of the policy questions above, or look for a new gap the way checkpoints 45-71 each did.

---

# Daily Progress Report - October 18, 2026

## 🤝 CHECKPOINT 70: COLLABORATION_COUNT AND LAST_COLLABORATION WERE WRITTEN ON EVERY REAL DELEGATION, READ BY NOTHING

**Session opened with the same git-state quirk flagged for the sixteenth session running (checkpoints 53-69)** - `git status` showed a clean tree, but `HEAD` was detached one commit ahead of the local `main` ref (checkpoint 69's own commit, `59a9331`). `git fetch origin main` confirmed `origin/main` already matched `HEAD` exactly - checkpoint 69's commit had reached the remote; only the local `main` ref and cached `remotes/origin/main` were stale. Recovered the same way as every prior occurrence: `git checkout main && git merge --ff-only origin/main` - a clean fast-forward. Sixteenth occurrence in a row - still worth someone with container-level access looking into.

### Looked for a new gap the way checkpoints 45-69 each did

Checkpoint 69's own Next Steps repeated the same six policy questions this project has carried since checkpoints 42-68 (the token-cost placeholder, `core.py`'s dead registries, `product_head`/`finance_head` placeholders, `OrganizationDecisionMaker`, `create_department()`/`list_departments()`, `WorkflowStep`'s unused retry fields, a real weekly-hours accumulator) plus `input_schema`'s own data-flow design question - none a unilateral call for an unattended run, per this project's "leave policy questions to the owner" rule.

Swept every dataclass field across `agent_state.py`, `agent_decisions.py`, `budgets.py`, `performance.py`, `workflows.py`, `tools.py`, `strategy.py`, and `core.py` for this project's signature shape - a real, computed value with zero production readers - the same sweep checkpoint 66 ran, repeated because checkpoint 68's `expense_breakdown()` fix proved a prior "all clean" sweep can still miss one. `RelationshipScore.collaboration_count`/`last_collaboration` (`agent_state.py:85-86`) is where it turned up this time: both fields are written unconditionally inside `update_trust_with_agent()` right alongside `trust_score`, but `grep -rn "collaboration_count\|last_collaboration" --include=*.py .` outside that one write site and their own declaration turns up only `tests/test_delegation_trust_feedback.py` reading `collaboration_count` in an assertion - no report, no dashboard, no decision path. `trust_score` itself is fully wired (checkpoint 61 made `find_best_delegate()`'s `rank_candidate()` actually read it) - but the two fields sitting right next to it in the same dataclass, populated by the same method call, never got a consumer of their own.

### 🐛 Proven live before touching anything

Built two agents and ran ten real delegations' worth of trust feedback between them:

```
trust_score: 1
collaboration_count: 10
last_collaboration: 2026-10-18T14:04:31.996030
mentions collaboration/trust in report: False
```

Ten real, recorded collaborations - and `generate_report()`'s output was byte-identical to what a system with zero delegations ever having happened would produce. `grep -rn "relationships" --include=*.py .` outside `agent_state.py`/`agent_decisions.py`/`task_executor_v2.py` and their tests confirmed it: nothing in `performance.py`, `web_server.py`, or `static/dashboard.html` ever looked at an `AgentState.relationships` dict at all.

### ✅ Fix

1. **`agent_state.py` gains `AgentRegistry.collaboration_summary() -> List[Dict[str, Any]]`**: flattens every agent's `relationships` dict into one list of `{from_agent, to_agent, trust_score, collaboration_count, last_collaboration}` records - no new computation, just reading data this system has recorded since delegation feedback (checkpoint 61) existed. Kept directional rather than deduplicated into pairs: `update_trust_with_agent()` is only ever called on the delegator's own `AgentState` (`task_executor_v2.py:350`), never the reverse, so an A→B entry and a B→A entry are two different agents' independent histories, not two halves of one relationship.
2. **`performance.py` gains `PerformanceAnalytics.get_collaboration_summary(registry=None)`**: same registry-injection shape `get_resource_summary()` already uses for `budgets`/`capacity` (defaults to the shared global `agent_registry` singleton, the same one `task_executor_v2.py`/`budgets.py`/`workflows.py` all draw from). Sorts by `collaboration_count` descending - the pairs with the most real history lead, not registration order.
3. **`generate_report()`** prints a new `Agent Trust & Collaboration:` bar-chart section, same treatment as `Spend By Category` right above it in the function, only when at least one relationship exists - a fresh system shows nothing here, same convention as every other optional section in this report.
4. **`web_server.py`'s `build_report_payload()`** adds a `"collaboration"` key carrying the same list to `/api/report`, and **`static/dashboard.html`** gains a matching `Agent Trust & Collaboration` panel (hidden entirely with zero relationships, same as the Resource Overview/Workflows/Strategy panels), reading `report.collaboration` and rendering each entry as a trust-score bar - agent ids run through `escapeHtml()` per this file's "every dynamic field gets escaped" rule.
5. **Singular/plural caught before it shipped**: `"1 collaborations"` is the kind of small wrongness this project's reports have shipped before (and been called out for) - added the same `'s' if count != 1 else ''` guard both in `performance.py`'s Python f-string and the dashboard's JS template, and pinned both with a dedicated test rather than assuming the obvious string worked.

### 🧪 Validation

New `tests/test_collaboration_summary.py` (8 tests): `collaboration_summary()` returns `[]` with no relationships, reads back a real `update_trust_with_agent()` history correctly (10 calls → `collaboration_count == 10`, `trust_score` matching the live object, `last_collaboration` set), confirms directionality (A→B and B→A are two separate entries, not a deduplicated pair), `get_collaboration_summary()` ranks by `collaboration_count` descending, `generate_report()` prints the new section with real numbers and omits it with zero relationships, the singular/plural guard (`"1 collaboration)"` never `"1 collaborations)"`), and both `performance.py`/`web_server.py`/`dashboard.html` contain the new wiring (escaped, keyed correctly).

Ran the new file twice back-to-back - byte-identical output except for one `set` iteration-order line in the directionality test (`{('a','b'), ('b','a')}` printed in different order between runs, a Python set-ordering artifact, not a behavior difference - the test's actual assertion compares the pair *set*, not its print order, so this doesn't affect pass/fail). Full 63-file suite (62 existing + 1 new) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI end-to-end in an isolated temp directory with a copy of `config.json`: `submit "Delegate a tricky deployment bug" --hours 3 --department engineering` → `process --sequential` → `report` - the task executed directly with no delegation in this run, so (correctly) no `Agent Trust & Collaboration` section appeared, confirming the fix stays silent exactly when it should; separately confirmed via a direct `build_report_payload()` call against an isolated registry seeded with one real `update_trust_with_agent()` call that `/api/report`'s `collaboration` key carries the record end-to-end. The underlying production write path itself (a real delegation really calling `update_trust_with_agent()`) is the exact scenario `tests/test_delegation_trust_feedback.py` (checkpoint 61) already exercises end-to-end through `task_executor_v2.py` - this checkpoint only adds a read path on top of writes already proven real.

### ⚠️ Not a behavior change

No delegation, trust update, or ranking decision changes - `update_trust_with_agent()`, `find_best_delegate()`'s `rank_candidate()`, and every caller of either are untouched. This is purely additive: a new read path over `AgentState.relationships`, surfaced in the two reports that already exist, invisible until a real relationship exists to show.

### 📝 Next Steps

- **`WorkflowStep.input_schema` has zero production consumers and no existing subject to check it against** - unchanged, still open, per checkpoint 69. Policy question for the owner.
- **`AgentProfile.capabilities` has zero production consumers** - unchanged, still open, per checkpoint 68. Policy question for the owner.
- **`ceo`'s `must_approve_over_100k` constraint has no implementation attempt at all** - unchanged, still open, per checkpoint 68. Design question (what signal represents cost) for the owner.
- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66. Policy question for the owner.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-69. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-69. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **The repeated git-state quirk at session start** - sixteenth session in a row - still worth someone with container-level access looking into.
- The next session should either get an owner decision on one of the policy questions above, or look for a new gap the way checkpoints 45-70 each did - no single most-promising lead is on file this time (unlike checkpoints 68/69), so the next sweep starts cold, the same way checkpoint 66's did.

---

# Daily Progress Report - October 17, 2026

## 📐 CHECKPOINT 69: A STEP'S OUTPUT_SCHEMA WAS DECLARED SINCE COMMIT ONE, NEVER CHECKED AGAINST A REAL RESULT

**Session opened with the same git-state quirk flagged for the fifteenth session running (checkpoints 53-68)** - `git status` showed a clean tree, but `HEAD` was detached one commit ahead of the local `main` ref (checkpoint 68's own commit). `git fetch origin main` confirmed `origin/main` already matched `HEAD` exactly - checkpoint 68's commit had reached the remote; only the local `main` ref and cached `remotes/origin/main` were stale. Recovered the same way as every prior occurrence: `git checkout main && git merge --ff-only origin/main` - a clean fast-forward, gap back down to one (the smallest short of zero). Fifteenth occurrence in a row - still worth someone with container-level access looking into.

### Took checkpoint 68's own named lead instead of sweeping for a new one

Checkpoint 68's Next Steps named `workflows.py`'s `WorkflowStep.input_schema`/`output_schema` as "the most promising lead already on file" but left it uninvestigated - "not investigated deeply enough this session to say whether it's a quick producer+consumer fix or a real design question." This session did that investigation first.

`grep -rn "input_schema\|output_schema" --include=*.py --include=*.html --include=*.json .` (repo-wide, not just `workflows.py`) turns up exactly two lines, both the fields' own declarations in `WorkflowStep` (`workflows.py:46-47`), both defaulted to `{}`. Neither of the two shipped templates (`create_feature_request_workflow()`, `create_bug_fix_workflow()`) sets either field on any of their 11 combined steps, and nothing anywhere reads them - not `complete_step()`, not `execute_step()`, not a test. Exactly this project's signature shape: a real, typed field, round-tripped through every `WorkflowStep` construction, with zero consumers.

The two fields aren't symmetric, though, and splitting them mattered. `output_schema` has an obvious, already-existing subject to check against: the `result` dict `execute_step()`'s executor returns and `complete_step()` persists to `step_results[step_id]` - the same dict `main_v2.py`'s `workflow complete` and the dashboard already print. `input_schema` does not: this engine has no notion of a step's "input" today at all - `execute_step()` builds its executor call from only `step.name`/`step.description`, never from the workflow's own `input_data` or an upstream step's `step_results`. Giving `input_schema` a real consumer would mean first inventing a data-flow model (is a step's input the workflow's `input_data` if it has no `depends_on`, the merged output of its dependencies otherwise, both?) that doesn't exist in any form yet - exactly the kind of unwritten business-logic guess checkpoint 68's own `AgentProfile.capabilities` dead end warned against, not a "quick fix." Scoped this checkpoint to `output_schema` alone for that reason, and recorded `input_schema` as a design question below rather than silently dropping it.

### 🐛 Proven live before touching anything

Built a step whose `output_schema` declares `{"severity": "str"}`, then ran it twice - once through `execute_step()` with a real department executor returning a result that forgot `severity`, once with one that included it:

```
result missing 'severity': complete_step() returned True, step_status == COMPLETED
result including 'severity': complete_step() returned True, step_status == COMPLETED
Distinguishable by output_schema today: False
```

Both calls succeeded identically - the declared schema had no effect on either outcome. A step's real output could be any shape, missing any field the schema names, and nothing in this engine, the CLI, or the dashboard would ever notice or say so.

### ✅ Fix

1. **`workflows.py` gains `WorkflowStep.validate_output(result) -> List[str]`**: for each `field_name: type_name` pair in `output_schema`, returns a human-readable violation if the field is missing or its value doesn't match the declared type (`str`, `int`, `float`, `number` for int-or-float, `bool`, `list`, `dict`). An unrecognized type name (a schema typo) falls back to presence-only checking rather than rejecting every real call on a name the validator can't interpret. `isinstance(True, int)` is `True` in plain Python, so booleans get a deliberate carve-out - a `bool` value never satisfies a declared `"int"`/`"number"` field, checked via a small `_matches_schema_type()` helper rather than relying on `isinstance` alone. Returns `[]` whenever `output_schema` itself is `{}` - the default every built-in template leaves it at - so a step with no declared schema is accepted exactly as before.
2. **`WorkflowEngine.complete_step()`** calls `step.validate_output(result)` right alongside its existing `depends_on` check (the one place every caller - `execute_step()`, or a direct `complete_step()` call from a test or future API use - ends up, per that method's own "authoritative state transition, for any caller" docstring). A violation sets `instance.error` and returns `False` without touching `step_status` - the step stays wherever it was (typically `IN_PROGRESS`), never advanced to `COMPLETED`/`AWAITING_APPROVAL`, the same "don't mark unfinished work done" shape `complete_step()`'s unmet-`depends_on` guard already established.
3. **No CLI or dashboard change needed** - `main_v2.py`'s `workflow complete` already prints `instance.error` on any `ok=False` result (the existing `depends_on`-violation path uses the identical mechanism), so a schema violation surfaces through the exact same `⚠ Step '{step_id}' blocked, not completed: {instance.error}` line with no new code.

### 🧪 Validation

New `tests/test_workflow_output_schema.py` (10 tests): `validate_output()` in isolation - a no-op on an empty schema (both `{}` and a schema checked against an arbitrary value), a missing field, a wrong-type field, a `bool` correctly rejected as `int`/accepted as `bool`, `"number"` accepting both `int` and `float`, and an unrecognized type name falling back to presence-only; `complete_step()` rejecting a schema-failing result (step stays `IN_PROGRESS`, `instance.error` names the missing field, no unrelated leakage) and accepting a schema-satisfying one (completes normally, and - being the workflow's last step - the whole instance reaches `COMPLETED` too, confirming `check_complete()`'s existing cascade still fires); `execute_step()` end-to-end through a fake executor, blocking on a schema-violating real result exactly like the direct `complete_step()` case; and a direct read of both shipped templates confirming every one of their 11 steps still declares `output_schema == {}` and so stays fully dormant under this fix.

Ran the new file twice back-to-back with byte-identical output. Full 62-file suite (61 existing + 1 new) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI end-to-end in an isolated temp directory with a copy of `config.json`: `workflow start bug_fix severity=low` → `workflow next <id>` → `workflow complete <id> triage` → `workflow status <id>` - `triage` (no declared `output_schema`, like every step in both shipped templates) completes and prints exactly as every prior checkpoint's CLI drive, confirming the fix is additive and silent on the ordinary path.

### ⚠️ Not a behavior change

Neither shipped template (`feature_request`, `bug_fix`) declares an `output_schema` on any step, so no existing workflow instance, CLI command, or dashboard view changes behavior today. This only takes effect for a step a future template - or a test - explicitly opts into by setting `output_schema`; every other code path (`get_next_step()`, `approve_step()`, budget reservation/release, `check_complete()`) is untouched.

### 📝 Next Steps

- **`WorkflowStep.input_schema` has zero production consumers and, unlike `output_schema`, no existing subject to check it against** (this checkpoint's scoping decision, above) - this engine has no data-flow model for a step's "input" today: `execute_step()` never passes a prior step's `step_results` or the workflow's own `input_data` into the next step's executor call. A real consumer needs an owner decision on what a step's input actually is (workflow-level `input_data` for entry steps? merged `step_results` of `depends_on`? both?) before `input_schema` can check anything meaningful - not something to invent unilaterally. Policy question for the owner.
- **`AgentProfile.capabilities` has zero production consumers** - unchanged, still open, per checkpoint 68. Policy question for the owner.
- **`ceo`'s `must_approve_over_100k` constraint has no implementation attempt at all** - unchanged, still open, per checkpoint 68. Design question (what signal represents cost) for the owner.
- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66. Policy question for the owner.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-68. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-68. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **The repeated git-state quirk at session start** - fifteenth session in a row, gap back down to one commit - still worth someone with container-level access looking into.
- The next session should either get an owner decision on one of the policy questions above, or look for a new gap the way checkpoints 45-69 each did - `input_schema`'s data-flow design question (above) is the most promising lead already on file, once an owner has weighed in on what a step's "input" should mean.

---

# Daily Progress Report - October 16, 2026

## 💰 CHECKPOINT 68: A DEPARTMENT'S SPEND WAS LOGGED BY CATEGORY, NEVER SUMMED BACK UP

**Session opened with the same git-state quirk flagged for the fourteenth session running (checkpoints 53-67)** - `git status` showed a clean tree, but `HEAD` was detached two commits ahead of the local `main` ref (checkpoint 67's own commit, plus the one before it). `git ls-remote origin` confirmed the real `origin/main` already matched `HEAD` exactly - both prior checkpoints' commits had reached the remote; only the local `main` ref and the cached `remotes/origin/main` were stale. Recovered the same way as every prior occurrence: `git fetch origin main` followed by `git checkout main && git merge --ff-only origin/main` - a clean fast-forward, gap back down from the growth seen in a couple of recent sessions. Fourteenth occurrence in a row - still worth someone with container-level access looking into.

### Looked for a new gap the way checkpoints 45-67 each did

Checkpoint 67's own Next Steps repeated the same seven policy questions this project has carried since checkpoints 42-66 (the token-cost placeholder, `core.py`'s dead registries, `product_head`/`finance_head` placeholders, `OrganizationDecisionMaker`, `create_department()`/`list_departments()`, `WorkflowStep`'s unused retry fields, a real weekly-hours accumulator) - none a unilateral call for an unattended run, per this project's "leave policy questions to the owner" rule.

Chased one promising lead to a dead end before finding today's real fix, and it's worth recording why (per this project's "document deliberate non-fixes" convention): `AgentProfile.capabilities` (`agent_state.py`) is declared, populated from `config.json`'s `"agents"` section, and persisted to `data/agent_states.json` - but `grep -rn "\.capabilities" --include=*.py .` outside its own declaration and construction turns up only test assertions on the value, never a real decision that reads it. Checkpoint ~30-something's own history even says it was added "for compensation and decision-making purposes" - but compensation (`hourly_rate()`) only ever used `agent_type`/`skill_level`, and decision-making never used it at all. The obvious candidate fix - gate `find_best_delegate()` on `"delegation" in self.agent.profile.capabilities`, since every built-in department head's capabilities list includes `"delegation"` while `tech_lead`/`product_coordinator`/`ceo` conspicuously don't - turned out to be wrong: `tests/test_delegate_coverage_ranking.py` and several siblings construct the *delegating* agent itself with `capabilities=[]` and still correctly expect delegation to succeed, proving the field was never meant to gate delegation at all. Enforcing it would have been guessing at intended business logic the original author never wrote down, exactly the trap checkpoint ~30-something's own `needs_approval_over_50k` finding already named. Left alone, recorded here so the next session doesn't have to rediscover the same dead end.

Swept the remaining files for this project's other common shape instead - a real, computed value logged or persisted with zero production reader. `budgets.py`'s `BudgetManager.expense_log`/`ExpenseRecord` is where it turned up.

### 🐛 Proven live before touching anything

Every real spend this system makes - the labor charge in `decide_on_task()`'s budget check, the token charge after an LLM run, a workflow step's committed reservation - already tags itself with a real `category` (`"labor"`, `"llm_tokens"`, `"workflow_step"` - confirmed via `grep -n 'category="' task_executor_v2.py workflows.py budgets.py`) and appends an `ExpenseRecord` to `expense_log`, which `save()`/`load()` round-trip through `data/budgets.json` on every run. `grep -rn "expense_log" --include=*.py .` turns up exactly five lines, all inside `budgets.py` itself (declare, load, save, two appends) - every other hit is a test reading the list directly. `organization_summary()`, the one place this system already reports on spend, only ever answers "how much" per department - never "on what": a department that spent $50,000 entirely on `llm_tokens` and one that spent it entirely on `labor` produce byte-identical `Resource Overview` output, CLI or dashboard, because nothing anywhere ever grouped `expense_log` by `category`.

### ✅ Fix

1. **`budgets.py` gains `BudgetManager.expense_breakdown(department=None) -> Dict[str, float]`**: sums already-logged `expense_log` amounts by `category`, org-wide or scoped to one department - no new computation, just finally reading data this system has recorded since the budget layer existed. Returns `{}` rather than a fabricated zero-valued category when nothing's been spent, matching this file's own absence-means-never-spent convention.
2. **`performance.py`'s `get_resource_summary()`** adds `"expense_breakdown"` alongside the existing budget totals - automatically reaching both `generate_report()`'s CLI output and `web_server.build_report_payload()`'s `/api/report` response, since both already call this one method.
3. **`generate_report()`** prints a new `Spend By Category:` bar-chart section, same treatment as the `Budget Utilization By Department` section right above it, only when at least one expense has been logged.
4. **`static/dashboard.html`**'s Resource Overview panel gains a matching `#resource-breakdown` block, reading `resources.expense_breakdown` off the same `/api/report` payload the panel already fetches - category names (a fixed set of code-level literals, not model- or user-supplied text) are still run through `escapeHtml()`, following this file's "every dynamic field gets escaped" rule rather than carving out an exception for a string that happens to be safe today.
5. **Caught before it shipped, not after**: the `llm_tokens` category totals a few thousandths of a dollar at this system's placeholder `$0.00001/token` rate, and the obvious `${amount:,.2f}` formatting rounds that to `$0.00` - indistinguishable from no spend at all, the exact "convenient fiction" this project's conventions warn against. `main_v2.py`'s own per-task token-cost line already solved this with 5-decimal precision (checkpoint 46/47); added a small `_format_amount()` helper in `performance.py` and matched it in `dashboard.html` (`moneyPrecise()` below $1, `money()` at or above) so the new section inherits the same honesty instead of reintroducing the bug fresh.

### 🧪 Validation

New `tests/test_expense_breakdown.py` (7 tests): `expense_breakdown()` sums real logged expenses by category org-wide and scoped to one department, returns `{}` with nothing spent, `get_resource_summary()` carries it through, `generate_report()` prints real numbers and omits the section entirely with no expenses, a sub-$1 `llm_tokens` total still shows as `$0.00240` rather than a misleading `$0.00`, and both `performance.py`'s report and `dashboard.html`'s panel source contain the new wiring (escaped, 5-decimal-aware). Extended `tests/test_web_server.py` with two more: `/api/report`'s `resources` key carries a real nonzero `labor` breakdown after a real task runs over the actual HTTP server, and the dashboard's served HTML contains the new panel wiring, `escapeHtml(c)`, and `moneyPrecise(breakdown[c])`.

Full 63-file suite (61 existing + 2 new assertions-only changes to an existing file, +1 new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI end-to-end in an isolated temp directory with a copy of `config.json`: `submit "Fix a backend deployment bug" --hours 3 --department engineering` → `process --sequential` → `report` prints a real `Spend By Category:` section (`labor $630.00 (100%)`, `llm_tokens $0.00122 (0%)` - the exact sub-$1 case the precision fix targets, not rounded away).

### ⚠️ Not a behavior change

No task's decision, execution, approval, or budget check changes - `request_expense()`, `confirm_reservation()`, and every caller that was already tagging a real `category` are untouched. This is purely additive detail on data this system was already recording: a new read path over `expense_log`, surfaced in the two reports that already existed.

### 📝 Next Steps

- **`AgentProfile.capabilities` has zero production consumers** (this checkpoint's dead end, above) - unlike this project's usual "wire it up" fixes, the data itself doesn't support an obvious correct consumer: multiple tests deliberately construct delegating agents with `capabilities=[]` and still expect delegation to succeed. A real consumer here means either (a) an owner decision on what capabilities should actually gate, with existing tests updated to match, or (b) removing the field as aspirational scaffolding that was never finished. Policy question for the owner.
- **`ceo`'s `must_approve_over_100k` constraint has no implementation attempt at all** - found while re-confirming `needs_approval_over_50k`'s already-documented dead `task_id.startswith("high_budget")` check (checkpoints ~30-something, still open per every checkpoint since): `AgentDecisionEngine.can_execute()`'s constraint loop special-cases exactly two string values, and `must_approve_over_100k` isn't one of them, so a CEO-executed task of any dollar amount sails through with no approval gate. Fixing either constraint for real means deciding what dollar figure to compare against (the task's `estimated_hours * cost_per_hour` is available at decision time but isn't threaded into `DecisionContext` today) - the same "what signal represents cost" design question already on file for `needs_approval_over_50k`, so recorded here rather than fixed unilaterally.
- **`workflows.py`'s `WorkflowStep.input_schema`/`output_schema`** - noticed in passing while sweeping for this checkpoint's fix: declared, defaulted to `{}`, never set by either workflow template (`create_feature_request_workflow`/`create_bug_fix_workflow`) and never read by anything. Looks like scaffolding for step input/output validation that was never built on either side. Not investigated deeply enough this session to say whether it's a quick producer+consumer fix or a real design question - worth a closer look next.
- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-67. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-67. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **The repeated git-state quirk at session start** - fourteenth session in a row - still worth someone with container-level access looking into.
- The next session should either get an owner decision on one of the policy questions above, or look for a new gap the way checkpoints 45-68 each did - `workflows.py`'s `input_schema`/`output_schema` (above) is the most promising lead already on file.

---

# Daily Progress Report - October 15, 2026

## 👥 CHECKPOINT 67: staff_range HAS EXISTED SINCE THE FIRST COMMIT, READ BY NOTHING

**Session opened with the same git-state quirk flagged for the thirteenth session running (checkpoints 53-66)** - `git status` showed a clean tree, but `HEAD` was detached at `b0c9b69` (checkpoint 66's own commit) while the local `main` ref sat one commit behind. `git fetch origin main` confirmed `origin/main` already matched `HEAD` exactly - checkpoint 66's commit had reached the remote; only the local `main` ref and checkout were stale. Recovered the same way as every prior occurrence: confirmed `main` is a strict ancestor of `HEAD`, then `git checkout main && git merge --ff-only origin/main` - a clean fast-forward. Thirteenth occurrence in a row - still worth someone with container-level access looking into, but no longer growing (gap back down to one, the smallest since checkpoint 53).

### Looked for a new gap the way checkpoints 45-66 each did

Checkpoint 66's own Next Steps named five policy questions (`core.py`'s dead `agent_registry`/`skill_registry`, the token-cost placeholder, `product_head`/`finance_head` placeholders, `OrganizationDecisionMaker`, `departments.py`'s `create_department()`/`list_departments()`) and two design questions (`WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`, a real weekly-hours accumulator) - none a unilateral call for an unattended run, per this project's "leave policy questions to the owner" rule. Swept `budgets.py`, `workflows.py`, `performance.py`, `agent_decisions.py`, `agent_state.py`, `core.py`, `strategy.py`, and `tools.py` for a new instance of this project's own signature bug instead - a declared field or parameter nothing real ever reads. All eight came back clean (every public method traced to a real caller in `main_v2.py`, `web_server.py`, or another module - the two thin accessors with only test callers, `performance.py`'s `get_department_metrics()` and `core.py`'s `Registry.get()`, are the same harmless shape as `tools.py`'s already-noted `ToolRegistry.get()`, not this bug family).

`config.json` itself turned up the gap: every built-in department head's entry (`engineering_head`, `design_head`, `research_head`, `support_head`, `sales_head`, `product_head`, `finance_head`) declares a `staff_range` - e.g. `"staff_range": [5, 15]` for engineering. `git log --all -S "staff_range" --oneline -- "*.py"` returns **nothing at all** - unlike this project's more common "wired but dead" shape, this field has never had a single line of Python reference it, in any commit, since `d894e20` (Phase 1's very first commit). `grep -rn "staff_range" --include=*.py --include=*.html .` confirms the same for the current tree: zero matches outside `config.json`'s own JSON.

### 🐛 Proven live before touching anything

`departments.py`'s `get_staff_count(department)` is the one place `DepartmentHeadAgent` learns how many staff to show as having contributed to a completed task (`task_executor_v2.py`'s `staff_contributions` list, which becomes `execution_steps`/`staff_count` once `TaskExecutor.execute()` wraps it - the exact keys `main_v2.py`'s `show_task()` and `static/dashboard.html`'s task detail view already render). It reads only `departments.<dept>.staff`, a flat number - never `staff_range`. Confirmed live: the same freshly-registered engineering department, run once idle (0% utilization) and once at 90% utilization, produced the identical `staff_contributions` count both times:

```
idle run staff_contributions: 5
90%-utilization run staff_contributions: 5
Identical regardless of load: True
```

despite `engineering_head`'s own config declaring a `[5, 15]` staffing band for exactly this kind of signal.

### ✅ Fix (a producer and a consumer, same shape checkpoints 61/62/64/65 established for this kind of gap)

1. **`departments.py` gains `get_staff_range(department) -> Optional[Tuple[int, int]]`**: looks up the matching `"{department}_head"` agents entry (the same convention `get_agent_config()`'s own docstring already names) and returns its declared `staff_range`, or `None` when no such entry or key exists - never a fabricated `[0, 0]`. A custom department created via `create_department()`, or a built-in one missing an `agents` entry, correctly gets `None`.
2. **`task_executor_v2.py`'s `DepartmentHeadAgent` gains `_effective_staff_count(capacity)`**: the flat `get_staff_count()` baseline stays the pivot - at exactly 50% utilization this returns precisely what the flat number always was, so a department at its "normal" load looks the same as before. Above or below that midpoint, it scales proportionally toward the declared ceiling or floor, clamped so it can never leave the band `staff_range` itself declares. A department with no declared range falls back to the flat baseline unchanged, same as before this fix existed. The utilization input is the exact `CapacitySnapshot` already computed earlier in `_run_locked()` for the `capacity_check` trace - no second, independent capacity read.
3. **`_run_locked()`'s staff_count line** now calls `self._effective_staff_count(capacity)` instead of `DepartmentManager.get_staff_count(self.department)` directly.

This is deliberately a simulation knob, not a literal headcount prediction - documented in `_effective_staff_count()`'s own docstring with the same honest-projection caveat `active_hours`/`availability_until` already carry for their own corner of this system.

### 🧪 Validation

New `tests/test_staff_range_wiring.py` (4 tests): `get_staff_range()` reads the real declared band for engineering (`(5, 15)`) and returns `None` for an undeclared department; `_effective_staff_count()` in isolation (hand-built `CapacitySnapshot`s, no LLM run needed) confirms the no-declared-range fallback, the exact-50%-reproduces-baseline pivot, and clamping to the floor/ceiling at 0%/100% utilization; a real `DepartmentHeadAgent.run()` through engineering shows a different `staff_contributions` count idle vs. at 90% utilization, bounded by the declared range in both directions - the exact repro this checkpoint's fix closes; and `TaskExecutor.execute()`'s `staff_count`/`execution_steps` keys (what the CLI and dashboard actually read) carry the same scaled count through automatically, with no separate wiring needed.

One test-isolation trap surfaced and got fixed while writing these: an early draft registered a second, idle agent in the *shared* module-level registry just to test the "no declared range" fallback. Once engineering was later driven to 90% utilization in a different test, `should_execute()`'s near-full-and-urgent branch correctly wanted to delegate, and `find_best_delegate()` found that leftover idle agent as a candidate - silently routing the task to the WRONG department and invalidating the test's premise (the symptom looked identical to the original bug: an unchanged staff count). Fixed by giving that one sub-test its own fully isolated registry/budget/capacity instances, per this project's own "tests inject isolated managers" convention - not by special-casing the production delegation logic, which was behaving correctly throughout.

Full 60-file suite (59 existing + this session's new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI end-to-end in an isolated temp directory with a copy of `config.json`: `submit "Fix a small typo in the README" --hours 1 --department engineering"` → `process --sequential` → `show 0001` - a fresh, idle engineering department prints exactly 5 "Staff Contributions" lines, byte-for-byte the same as every prior checkpoint's CLI drive, confirming the ordinary (0% utilization) path is unaffected.

### ⚠️ Behavior change, flagged per project convention

This **does** change what an ordinary task reports, not just how it's computed - any department with a declared `staff_range` (all seven built-in heads) now shows a `staff_contributions`/`execution_steps` count that varies with that department's real registered-agent workload instead of a frozen constant, the moment utilization moves away from exactly 50%. A department sitting idle with a baseline above its own declared floor (e.g. design: baseline 5, range `[3, 8]`) now reports as low as 3 staff at 0% utilization, where it always reported 5 before. No other field, decision, execution, or escalation path changes - `is_available()`, `should_execute()`, `find_best_delegate()`, budget/capacity checks are all untouched; this is additive detail on one already-computed, already-rendered signal.

### 📝 Next Steps

- **`core.py`'s `agent_registry`/`skill_registry`** - unchanged, still open, per checkpoint 66. Policy question for the owner.
- **A real per-provider token-cost rate** - unchanged, still open, per checkpoints 42-66. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-66. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - unchanged, still open, per checkpoint 61.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`workflows.py`'s `WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - unchanged, still open, per checkpoints 62-64.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **The repeated git-state quirk at session start** - thirteenth session in a row, though the gap stopped growing this time (one commit, down from checkpoint 66's own record of seven) - still worth someone with container-level access looking into.
- The next session should either get an owner decision on one of the policy questions above, or look for a new gap the way checkpoints 45-67 each did.

---

# Daily Progress Report - October 14, 2026

## 🧰 CHECKPOINT 66: A FAILED TOOL CALL WAS COUNTED, NEVER NAMED

**Session opened with a clean git state** - `git status` clean, `HEAD` attached to `main`, `main` matching `origin/main` exactly (`b8223a4`, checkpoint 65's own pushed commit). No recovery step needed, unlike the twelve-session-long quirk checkpoints 53-65 each flagged.

### Swept the files checkpoint 58 named as not yet having had the CLI/web-consumer parity pass applied

Checkpoint 58's own Next Steps named three files for this specific audit - "a real, computed value with zero consumers, the same bug family as `get_quality_trend`" - and left two of them unswept: `tools.py`, `llm_provider.py`, and `agent_loop.py`. Reading `agent_loop.py` first (the smallest of the three, and the one `task_executor_v2.py` actually calls into on every real task) is what turned up this checkpoint's bug. Along the way, `core.py` also turned up a *different*-shaped gap - `agent_registry`/`skill_registry` (a class-registration `Registry`, distinct from `agent_state.py`'s same-named `AgentRegistry`) has a real consumer (`task_executor_v2.get_agent_for_department()`'s override check) but **zero** producers anywhere in the repo, including every test file - `grep -rn "@agent_registry.register\|@skill_registry.register"` returns nothing at all. That's checkpoint 58's *other* bucket - dead code with no computation behind it, not "real value, no consumer" - so, per that same checkpoint's precedent (`departments.py`'s `create_department()`/`list_departments()`), it's recorded below as a policy question rather than unilaterally fixed or deleted.

### 🐛 Proven live before touching anything

`agent_loop.py`'s `run_agent_loop()` builds a full `ToolCallRecord` (`name`, `arguments`, `ok`, `error`) for every tool call a model makes - including failed ones, by design: the module's own docstring says a tool the model asked for three times that doesn't exist "is exactly the signal that tells you a tool's description is wrong, and it's invisible if only successes are kept." But `task_executor_v2.py`'s `_run_locked()` reduced that whole list down to two bare integers (`tool_calls`, `tool_calls_failed`) before any of it left the method - the per-call detail was real, computed, and then discarded.

Confirmed live with a direct repro before writing any fix - a scripted provider that asks for `get_quarterly_forecast` (a plausible-sounding tool name that doesn't exist), then answers from the registry's own error message fed back to it:

```
status: completed
tool_calls: 1  failed: 1
result keys: [... 'tool_calls', 'tool_calls_failed', ... ]   <- no field names the tool, or the reason
Is there ANY field saying which tool failed or why? -> False
```

The task completes, the dashboard would show "Tool Calls: 1 (1 failed)", and that is the entire signal available anywhere - CLI, dashboard, or `tasks.json` - for which tool, and why. Exactly the invisibility `agent_loop.py`'s own docstring warned about, still live.

### ✅ Fix

1. **`task_executor_v2.py`**: alongside the existing `tool_calls_failed = tool_calls_made - run.successful_tool_calls()` computation, a new `tool_call_errors = [{"tool": call.name, "error": call.error} for call in run.tool_calls if not call.ok]` - same loop, same data, just kept instead of reduced away. Added to **both** result dicts that can carry tool-call information: the `completed` return, and the `escalated` return used when the agent runs out of iterations mid-loop (a run can fail some tool calls and *still* never finish - both are real signals). The pre-execution escalation paths (decision-engine escalation, budget denial) are untouched and still return their minimal dict with no tool-related keys at all - same absence-means-never-ran contract `used_tools`/`tool_calls` already established (checkpoint 46/47).
2. **`main_v2.py`**'s `show_task()` prints one `✗ {tool}: {error}` line per failure, right under the existing `Tool Calls: N (M failed)` line - inert (prints nothing extra) when the list is empty, which is every task today except one deliberately constructed to fail.
3. **`static/dashboard.html`**'s task detail view adds a `Tool Errors` row under the same `Tool Calls` block, only when the list is non-empty - each tool name and error code passed through `escapeHtml()`, same as every other dynamic field this view renders (a tool name here is model-generated text that reaches `innerHTML`, not a trusted constant, so this follows `test_dashboard_html_wires_up_the_task_detail_view_safely()`'s existing rule rather than being a new exception to it).

### 🧪 Validation

New `tests/test_tool_call_errors_surfaced.py` (5 tests, self-contained per project convention - its own `ScriptedToolProvider`/`AlwaysWantsToolsProvider` doubles rather than importing another test file's): the repro above now diverging (`tool_call_errors == [{"tool": "get_quarterly_forecast", "error": "unknown_tool"}]`); an all-successful run gets `tool_call_errors == []` - present and empty, not absent, matching how `tool_calls_failed` itself is always present once `used_tools` is True; a task escalated before any LLM call (budget denial, zero allocated budget) carries none of `used_tools`/`tool_calls`/`tool_calls_failed`/`tool_call_errors` at all; a run that exhausts `AGENT_MAX_ITERATIONS` asking for a nonexistent tool the whole time still reports every one of those failures in the escalated result, even though the task itself never completed; and a direct read of `main_v2.py`/`static/dashboard.html`'s source confirming both new interpolations exist and the dashboard one is escaped.

Full 59-file suite (58 existing + this session's new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI end-to-end in an isolated temp directory with a copy of `config.json`: `submit "Review a small config change" --hours 2 --department engineering"` → `process --sequential` → `show 0001` - the ordinary, no-failure path prints the exact same `Tool Calls: 1 (0 failed)` line as every prior checkpoint, with no new `✗` line, confirming the fix is additive and silent until a real failure exists.

### ⚠️ Not a behavior change for task execution or decisions

Nothing about whether a task executes, completes, or escalates changes, and no existing field's value changes - this is purely additive detail on an already-computed signal. The only prior consumer of `run.tool_calls` beyond the two counts (the reversed-scan for a `delegate_to` call, `task_executor_v2.py`'s own `allow_delegation` branch) is untouched.

### 📝 Next Steps

- **`core.py`'s `agent_registry`/`skill_registry`** (the class-registration `Registry`, not `agent_state.py`'s same-named instance) - found while reading `core.py` for this checkpoint's fix. `task_executor_v2.get_agent_for_department()` genuinely checks it (`"Uses a registered override if one exists"`) and falls back to the generic `DepartmentHeadAgent` when it finds nothing - but nothing anywhere, including every test file, ever calls `.register()` on it, so the override branch is permanently dead and `skill_registry` has no consumer at all. Same shape as checkpoint 58's `departments.py` finding, not this project's "real value, no consumer" bug family: a policy decision for the owner (build a real specialized-subclass use case for it, or remove the unused registries and the dead branch) rather than a unilateral fix.
- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open, per checkpoints 42-65. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-65. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - confirmed superseded (checkpoint 61). Owner decision still needed: wire `resolve_conflict()` into a real multi-decision scenario, or remove both methods and their dedicated test coverage.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`workflows.py`'s `WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - still open, per checkpoints 62-64. Still needs a real design decision.
- **A real weekly-hours accumulator** - unchanged, still open, per checkpoint 65.
- **The CLI/web-consumer parity sweep checkpoint 58 proposed is now fully done** for `tools.py`, `llm_provider.py`, and `agent_loop.py` - `agent_loop.py` is what turned up this checkpoint's bug. `llm_provider.py` came back clean (every public method has a real caller; `_mock_tool_response()`'s `flush_results()` is a local closure, not a dead method). `tools.py`'s only unused surface is `ToolRegistry.get(name)` - a thin accessor with no computation behind it (parallel to `core.py`'s own `Registry.get()`), not this bug family either.
- The next session should either get an owner decision on one of the policy questions above, or look for a new gap the way checkpoints 45-66 each did.

---

# Daily Progress Report - October 13, 2026

## 🕐 CHECKPOINT 65: AVAILABILITY_UNTIL GETS A PRODUCER AND A CONSUMER

**Session opened with the same git-state quirk flagged for the twelfth session running (checkpoints 53-64)** - `git status` showed a clean tree, but `HEAD` was detached at `f6b0488` (checkpoint 64's own commit) while the local `main` ref sat seven commits behind at `8158a61` - the widest gap yet (checkpoint 64 itself was the previous record, at six). `git fetch origin main` confirmed `origin/main` already matched `HEAD` exactly - checkpoint 64's commit had reached the remote; only the local `main` ref and checkout were stale. Recovered the same way as every prior occurrence: confirmed `main` is a strict ancestor of `HEAD` (`git merge-base --is-ancestor`), then `git checkout main && git merge --ff-only origin/main` - a clean fast-forward, no conflict possible, nothing lost. Twelfth occurrence in a row, gap still growing - still worth someone with container-level access looking into.

### Took checkpoint 64's own named candidate

Checkpoint 64 flagged `agent_state.py`'s `AgentState.availability_until` while reading that file for an unrelated fix: declared since Phase 1, documented as "ISO timestamp when current tasks complete," round-tripped through `AgentRegistry.load()`/`save()` the whole time - but unlike this project's more common "wired but dead" bug shape, confirmed to have *no producer and no consumer at all*. `grep -rn "availability_until" --include=*.py .` turns up exactly three lines: the field's own declaration, and the two lines inside `load()`/`save()` that pass it through unchanged. Nothing anywhere ever assigns it, and nothing anywhere ever reads it for a decision. Checkpoint 64 named this "a reasonable, scoped candidate for a future session" rather than a policy question, so it didn't need an owner decision the way most of the other open items do.

### 🐛 Proven live before touching anything

Confirmed live with a direct repro: a brand-new `AgentState`, given real work through `add_task()` repeatedly (the same call `task_executor_v2.py` already makes on every real task), never moves `availability_until` off its `None` default - regardless of how much backlog the agent is carrying:

```
fresh agent:                       availability_until = None
after add_task(10.0):              availability_until = None   <- should reflect ~10h of backlog
after add_task(5.0) more (15h):    availability_until = None   <- still None
```

A second check: `budgets.py`'s `CapacityManager`, the one place in the codebase that already reports on department-wide staffing pressure (`is_over_capacity()`, `recommend_actions()`), has no way to say *when* an over-capacity department might have room again - every agent in a stretched-thin department could be carrying wildly different amounts of committed work, and nothing surfaced that difference anywhere.

### ✅ Fix (producer and consumer, same two-part shape checkpoints 61/62/64 already established for this kind of gap)

1. **`agent_state.py`'s `add_task()`/`remove_task()`** now call a new private `_refresh_availability_until()` after updating `active_hours`: `now + active_hours` (ISO-formatted) whenever there's an active backlog, `None` the instant `active_hours` drops back to `0.0` - mirroring `active_hours`' own floor in `remove_task()` exactly. This is a live projection recomputed fresh on every call, not a true calendar-aware ETA (nothing in this system timestamps *when* in the week a task actually started, the same honest limitation `active_hours` itself already documents) - the field's own comment states this plainly, per this project's "prefer an honest limitation to a convenient fiction" convention.
2. **`budgets.py`'s `CapacityManager` gains `earliest_relief(department)`**: the minimum `availability_until` among that department's agents that actually have one set, or `None` if nobody does (either genuinely idle, or simply never routed a task through `add_task()` with real hours). **`recommend_actions()`**'s `hiring_needed` entries now include an `earliest_relief_at` key - but only when `earliest_relief()` returns something real; omitted, not guessed or zeroed, when it can't, following the same absence-means-never-computed convention `web_server.py`'s own task-summary comment already names for this exact reason (checkpoint 46/47).
3. **`static/dashboard.html`**'s recommendations list renders `earliest_relief_at` as a formatted local time next to a `hiring_needed` row, when present - so the one new reporting signal this checkpoint adds is actually visible somewhere a person looks, not just reachable through a JSON endpoint nothing renders.

### 🧪 Validation

New `tests/test_availability_until.py` (5 tests): the repro above now diverging - `add_task()` sets `availability_until` to within a few seconds of `now + active_hours` (checked against the *cumulative* total across two calls, not just the latest call's own hours), and `remove_task()` floors it back to `None` exactly when `active_hours` reaches `0.0`, not before; a `save()`/`load()` round-trip now carries a real, non-`None` value (the existing plumbing was already correct - this just exercises it with real data for the first time); `earliest_relief()` returns `None` for a department that's over capacity by slot count alone but has no agent with real backlog data, and `recommend_actions()` omits `earliest_relief_at` entirely in that case rather than fabricating one; `earliest_relief()` picks the *minimum* across two agents with deliberately different backlogs (2h vs. 20h) and `recommend_actions()` carries that exact value through; and an end-to-end run through a real `DepartmentHeadAgent.run()` - not a hand-built `AgentState` - showing a real task sets `availability_until` while in flight and clears it back to `None` once `_run_locked()`'s own `remove_task()` releases the hours it reserved, on both the success and escalation exit paths.

Full 59-file suite (58 existing + this session's new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI end-to-end in an isolated temp directory with a copy of `config.json`: `submit "Review a small config change" --hours 2` followed by `process --sequential` and `status` - output is byte-for-byte the same shape as every prior checkpoint's CLI drive, confirming the ordinary path (no department over capacity) is completely unaffected, since `recommend_actions()` and its new field are reached only through `/api/report`, which this drive doesn't call.

### ⚠️ Not a behavior change for task execution or decisions

Nothing about whether a task executes, delegates, or escalates changes - `availability_until` has no reader anywhere in the decision path (`is_available()`, `should_execute()`, `find_best_delegate()` are all untouched). This is purely a new, additive reporting signal: a field that silently did nothing now populates itself and shows up as an optional key on one recommendation type, visible on the dashboard, with no existing caller's output shape altered when the new field doesn't apply (every hand-rolled dict checkpoints 55-64 ever asserted on gains at most one new optional key, never loses or renames one).

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open, per checkpoints 42-64. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-64. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - confirmed superseded (checkpoint 61). Owner decision still needed: wire `resolve_conflict()` into a real multi-decision scenario, or remove both methods and their dedicated test coverage.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`workflows.py`'s `WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - still open, per checkpoints 62-64. Still needs a real design decision (what a retry means operationally, what a timeout means with no wall-clock tracking on `WorkflowInstance` today).
- **A real weekly-hours accumulator** - `active_hours` (checkpoint 64) and now `availability_until` both track in-flight committed hours correctly, but neither is a true calendar-week total (nothing resets on a period boundary, because nothing timestamps *when* in the week a task ran). Same design-question shape as the items above.
- **The repeated git-state quirk at session start** - now twelve sessions in a row, gap still growing (seven commits this time) - still worth someone with container-level access looking into.
- The next session should either get an owner decision on one of the policy questions above, or look for a new gap the way checkpoints 45-65 each did.

---

# Daily Progress Report - October 12, 2026

## ✅ CHECKPOINT 64: is_available() ACCEPTED task_hours AND NEVER LOOKED AT IT

**Session opened with the same git-state quirk flagged for the eleventh session running (checkpoints 53-63)** - `git status` showed a clean tree, but `HEAD` was detached at `0c2101f` (checkpoint 63's own commit) while the local `main` ref sat six commits behind at `8158a61` - the widest gap yet (checkpoint 63 itself was the previous record, at five). `git fetch origin main` confirmed `origin/main` already matched `HEAD` exactly - checkpoint 63's commit had reached the remote; only the local `main` ref and checkout were stale. Recovered the same way as every prior occurrence: confirmed `main` is a strict ancestor of `HEAD` (`git merge-base --is-ancestor`), then `git checkout main && git merge --ff-only origin/main` - a clean fast-forward, no conflict possible, nothing lost. Eleventh occurrence in a row, gap still growing - still worth someone with container-level access looking into.

### Looked for a new gap the way checkpoints 45-63 each did

Checkpoint 63's own Next Steps named three candidates for this session: `WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries` (needs a real design decision about what a retry/timeout means operationally - not a one-line fix), a real per-provider token-cost rate (policy question for the owner), and `departments.py`'s `create_department()`/`list_departments()` dead-code question (explicitly flagged at checkpoint 58 as a policy call - "either give the CLI/dashboard a real add-a-department path... or remove the dead functions... this project's 'leave policy questions to the owner' rule argues against guessing which"). None of those are a unilateral call for an unattended run to make, so this session swept the rest of the codebase for a new instance of the project's own signature bug family instead - a declared field or parameter that nothing real ever reads - the same way checkpoints 45-63 each found theirs.

### 🐛 Proven live before touching anything

`agent_state.py`'s `AgentState.is_available(task_hours: float) -> bool` has taken a `task_hours` parameter, documented as "Check if agent has capacity for new task," since Phase 1. The body never referenced it:

```python
def is_available(self, task_hours: float) -> bool:
    """Check if agent has capacity for new task."""
    if self.current_workload >= self.profile.max_concurrent_tasks:
        return False
    if self.profile.max_hours_per_week <= 0:
        return False
    return True
```

`max_hours_per_week` (a real `AgentProfile` field, default `40.0`, never overridden anywhere in `config.json` or in code - confirmed with `grep -rn "max_hours_per_week"`) sat right there as the field this should have been compared against, and was only ever read as a static on/off switch (`<= 0`), never as an actual cap. `grep -rln "is_available" tests/` turned up nothing - no test had ever exercised this method at all.

Confirmed live with a direct repro before writing any fix: an agent at 1/5 workload (comfortably under `max_concurrent_tasks`), asked about tasks of wildly different sizes:

```
is_available(task_hours=1)           -> True
is_available(task_hours=1000)        -> True
is_available(task_hours=10,000,000)  -> True
```

Identical outcome at every scale - the parameter named for exactly this check could not, by construction, affect the result, because nothing in the method ever looked at it.

### ✅ Fix (two parts, same shape as checkpoint 62's urgency fix - a producer and a consumer, both needed to make this observable outside a hand-built call)

1. **`AgentState` gains `active_hours: float = 0.0`**, incremented by `add_task(hours)` and released by `remove_task(hours)` (both now take an optional `hours` parameter, default `1.0` for backward compatibility - no prior caller passed one). This mirrors `current_workload`'s own lifecycle exactly: a live in-flight total, not a true calendar-week accumulator - nothing resets it on a period boundary, because nothing records *when* in the week a task ran. That is an honest, documented limitation (see the comment on the field in `agent_state.py`), not a bug this checkpoint claims to close; a real weekly accumulator would need period-tracking this system doesn't have, which is itself a design question, not a one-line fix.
2. **`is_available()`** now also rejects a task when `self.active_hours + task_hours > self.profile.max_hours_per_week`. `AgentRegistry.load()`/`save()` persist `active_hours` alongside `current_workload` for the same crash-recovery reason the latter is already persisted.
3. **`task_executor_v2.py`**'s three call sites (`add_task()`/`remove_task()` at the start and end of `_run_locked()`, and the mid-run `remove_task()` on the tool-initiated delegation path) now pass the task's own `estimated_hours` - already in scope at every call site - instead of relying on the new default.

`can_execute()` (the one real caller of `is_available()`, via `agent_decisions.py`) needed no changes: it already called `self.agent.is_available(context.estimated_hours)` correctly - it just handed a check that silently could not fail on hours alone.

### 🧪 Validation

New `tests/test_task_hours_capacity.py` (6 tests): pins the exact repro above now diverging (`is_available(10_000_000)` is `False`) and the boundary (`40.0` fits, `40.01` does not); `add_task()`/`remove_task()` keeping `active_hours` in lockstep, including that `remove_task()` floors at `0.0` the same way `current_workload`'s own `remove_task()` already does; `can_execute()` rejecting a 1000-hour task with the same "Insufficient capacity or workload limits" reason it already used for a workload-based rejection; `decide()` escalating (not silently executing) a 500-hour task for a lone agent with no registered delegate; a regression guard that every size `DepartmentManager.estimate_hours()` can actually produce (up to `HIGH_EFFORT_HOURS = 16.0`, well under the 40-hour default) stays unaffected; and an end-to-end run through the real `DepartmentHeadAgent.run()` - not a hand-built `DecisionContext` - showing a 2-hour task still completes and a 2000-hour task now comes back `escalated`.

Full 58-file suite (57 existing + this session's new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI end-to-end in an isolated temp directory with a copy of `config.json`: `submit "Rebuild the entire platform from scratch" --hours 2000` followed by `submit "Review a small config change" --hours 2`, then `process --sequential` - the 2000-hour task now reads `⚠ Task 0001 [ENGINEERING] escalated: ... Insufficient capacity or workload limits ... no suitable delegates available`, while the 2-hour task reads `✓ Task 0002 [ENGINEERING] completed`, matching the live repro above exactly (pre-fix, both would have completed identically).

### ⚠️ Behavior change, scoped precisely

This changes real behavior for real tasks, not just test-constructed ones. But only when a task's `estimated_hours` alone - or combined with whatever hours an agent already has active - would exceed `max_hours_per_week` (default `40.0`, never configured lower anywhere today). `DepartmentManager.estimate_hours()`'s own auto-estimate never exceeds `16.0`, so this cannot fire for any task that goes through the ordinary, no-`--hours`-flag submission path; it only reaches a real task today via an explicit `--hours`/`estimated_hours` override larger than the weekly cap, which previously executed (or delegated) exactly as if it were a normal-sized task. Outside that intersection, behavior is identical to every prior checkpoint, by construction (the new check is additive - `current_workload`'s own gate is untouched, and the hours gate was previously always-pass).

### 📝 Next Steps

- **A real weekly-hours accumulator** - today's fix makes `active_hours` track in-flight committed hours correctly, but it is not a true calendar-week total (nothing resets it on a period boundary, because nothing timestamps *when* in the week a task ran). Would need the same kind of period-tracking design decision as the token-cost-rate and workflow-retry items below - a reasonable next step, but a design question, not a one-line fix.
- **`workflows.py`'s `WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - still open, per checkpoints 62-63. Still needs a real design decision (what a retry means operationally, what a timeout means with no wall-clock tracking on `WorkflowInstance` today).
- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open, per checkpoints 42-63. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-63.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - confirmed superseded (checkpoint 61). Owner decision still needed: wire `resolve_conflict()` into a real multi-decision scenario, or remove both methods and their dedicated test coverage.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **`agent_state.py`'s `AgentState.availability_until`** - newly noticed while reading this file for today's fix: declared, round-tripped through `load()`/`save()`, and documented as "ISO timestamp when current tasks complete," but nothing anywhere ever assigns it - unlike `is_available()`'s `task_hours`, there is no existing consumer claiming to read it either, so this is a true "never implemented" stub rather than a wired-but-dead signal. Setting it (e.g. in `add_task()`, using the same hours now threaded through) and giving it a real consumer (a delegate-ranking tiebreaker, or a "back in service at" field in reporting) is a reasonable, scoped candidate for a future session.
- **The repeated git-state quirk at session start** - now eleven sessions in a row, gap still growing (six commits this time) - still worth someone with container-level access looking into.
- The next session should either get an owner decision on one of the policy questions above, take the `availability_until` or weekly-accumulator gap just above, or look for a new gap the way checkpoints 45-64 each did.

---

# Daily Progress Report - October 11, 2026

## ✅ CHECKPOINT 63: A WORKFLOW THAT FINISHED EVERY STEP STILL REPORTED "IN_PROGRESS" FOREVER

**Session opened with the same git-state quirk flagged for the tenth session running (checkpoints 53-62)** - `git status` showed a clean tree, but `HEAD` was detached at `84c1f3e` (checkpoint 62's own commit) while the local `main` ref sat five commits behind at `8158a61` - the widest gap yet (checkpoint 62 itself was the previous record, at four). `git fetch origin main` confirmed `origin/main` already matched `HEAD` exactly - checkpoint 62's commit had reached the remote; only the local `main` ref and checkout were stale. Recovered the same way as every prior occurrence: `git checkout main && git merge --ff-only origin/main` (a clean fast-forward, no conflict possible, nothing lost). Tenth occurrence in a row, gap still growing - still worth someone with container-level access looking into.

### Followed up on checkpoint 62's named next step, found something larger underneath it

Checkpoint 62 flagged `workflows.py`'s `WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries` as a good candidate for this session, but also warned it needs real design decisions (what a retry means operationally, what a timeout means with no wall-clock tracking) rather than a single-method wiring fix. Before touching that, this session re-read the whole engine to scope the retry work properly - and ran a direct repro of the ordinary, non-retry, non-escalation path first, as a sanity check. That sanity check is what actually found this checkpoint's bug: it's not a retry-semantics gap, it's that a workflow which finishes cleanly, with no escalation or retry involved at all, never reports itself as finished.

### 🐛 Proven live before touching anything

`WorkflowEngine.check_complete()` is the only code in the entire engine that ever flips `WorkflowInstance.status` from `IN_PROGRESS` to `COMPLETED` (and sets `completed_at`). `grep -rn "check_complete" .` turns up its own definition and six call sites - every one of them inside `tests/`. Not `main_v2.py`'s `workflow complete`/`workflow next`/`workflow status` CLI commands, not `web_server.py`'s `build_workflows_payload()` (which just calls `get_status()` for the dashboard). The one method that performs the transition every other piece of code assumes happens automatically was only ever being called by tests that called it themselves.

Confirmed live with a direct repro before writing any fix, driving a plain two-step workflow (no approval gates, no escalation - the ordinary case) through exactly the calls `workflow next` + `workflow complete` make:

```
step_statuses: {'a': 'completed', 'b': 'completed'}   <- every step genuinely done
instance.status reported: in_progress                <- never flips
completed_at: None                                    <- forever
```

A second, separate entry point had the identical gap for a different reason: `approve_step()`'s `approved=True` branch sets a step straight to `StepStatus.APPROVED` itself - it never calls `complete_step()`, so a workflow whose *last* step is approval-gated (the stock `feature_request` template's `launch`... no, `qa`/`launch`, and `bug_fix`'s `verify`/`deploy` sequence approves mid-chain, but any template ending on an approval step hits this) would never complete either, through a code path with no shared call site to patch once. Confirmed the same way: a workflow with `[plain step] -> [approval-gated final step]`, driven to `AWAITING_APPROVAL` then `approve_step(approved=True)`, stayed `in_progress` with `completed_at` still `None` after approval - the work was done and signed off, and the system still didn't know the workflow was over.

Both gaps were end-to-end, not internal bookkeeping: `web_server.py`'s dashboard reads `get_status()` for exactly this field, so a real feature request or bug fix that finished every one of its steps through the real CLI would show as perpetually "in progress" on the dashboard, with no way to tell it apart from one that was still actually running.

### ✅ Fix

Two call sites, one line each - `check_complete()` already existed and already did the right thing; it just needed to be reached from the two places that can trigger a workflow's last transition:

1. **`complete_step()`** now calls `self.check_complete(instance_id)` right after recording the step's result and clearing any stale error, covering both `execute_step()`'s production path and any direct `complete_step()` caller.
2. **`approve_step()`**'s `approved=True` branch now calls `self.check_complete(instance_id)` right after setting `APPROVED` (and confirming the budget reservation) - covering the one transition `complete_step()`'s own hook can't see. The `approved=False` branch is untouched: rejecting a step `PAUSE`s the instance, which can never be "complete," so there's nothing to check there.

`check_complete()` itself is unchanged - it already correctly refused to complete a workflow with any step still outstanding; it just needed real callers outside of tests.

### 🧪 Validation

New `tests/test_workflow_auto_completion.py` (4 tests): a plain two-step workflow reaches `status == "completed"` with `completed_at` set, driven only through `get_next_step()`/`execute_step()` - the real CLI's own calls, nothing test-only; a regression guard that completing only the *first* of two steps leaves the instance `in_progress` (so the fix can't have made `check_complete()` fire too eagerly); a workflow whose last step requires approval reaches `AWAITING_APPROVAL` after the work is done and *stays* `in_progress` until `approve_step(approved=True)` is called, at which point it auto-completes; and a final test that rejecting an approval-gated last step leaves the instance `paused`, never `completed`.

Full 56-file suite (55 existing + this session's new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI end-to-end in an isolated temp directory with a copy of `config.json`: started a `bug_fix` instance, ran `workflow complete` through `triage`/`fix`/`verify`, approved `verify` as `tech_lead`, ran `workflow complete deploy`, then `workflow status` - output now reads `Status: completed`, `Progress: 100%`, matching the live repro above exactly (pre-fix, the identical sequence left `Status: in_progress` forever). `tech_lead` isn't reachable through ordinary config-driven startup yet (checkpoints 42-62's own open item - see Next Steps), so this drive registered it directly in the temp `AgentRegistry`, the same way `tests/test_workflow_approval_role.py` already does, rather than exercising that separate, already-known gap.

### ⚠️ Behavior change, called out per project convention

Any workflow instance that finishes every one of its steps - through the CLI, the web dashboard's data, or a direct API caller - now actually transitions to `WorkflowStatus.COMPLETED` with a real `completed_at` timestamp, instead of sitting at `in_progress` forever once nothing test-only calls `check_complete()` for it. This is strictly a reporting correction, not a change to what gets executed, billed, or decided: no step runs differently, no budget charge changes, no approval requirement is added or removed. The only user-visible difference is that `workflow status`/the dashboard's `/api/workflows` now say "completed" at the moment a workflow genuinely is - which is what every existing caller (including the tests that already called `check_complete()` manually) already assumed was true.

### 📝 Next Steps

- **`workflows.py`'s `WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - still open, per checkpoint 62. Still needs the same real design decision before it's a single-method fix: what a retry means operationally (re-run via the executor, how many times, on what trigger - today the only way to re-attempt an escalated step is calling `workflow complete` again by hand, which `execute_step()` already permits unconditionally regardless of `retry_on_failure` or `max_retries`), and what a timeout means with no wall-clock tracking on `WorkflowInstance` today. Good candidate for the next session.
- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open, per checkpoints 42-62. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-62; today's CLI validation ran directly into this gap (see Validation above) rather than resolving it.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - confirmed superseded (checkpoint 61). Owner decision still needed: wire `resolve_conflict()` into a real multi-decision scenario, or remove both methods and their dedicated test coverage.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58.
- **The repeated git-state quirk at session start** - now ten sessions in a row, and today's gap was the widest yet (five commits) - still worth someone with container-level access looking into.
- The next session should either get an owner decision on one of the policy questions above, take the `WorkflowStep` retry/timeout gap just above, or look for a new gap the way checkpoints 45-63 each did.

---

# Daily Progress Report - October 10, 2026

## ⏱️ CHECKPOINT 62: SHOULD_EXECUTE() CLAIMED TO READ URGENCY. IT DID NOT.

**Session opened with the same git-state quirk flagged for the ninth session running (checkpoints 53-61)** - `git status` showed a clean tree, but `HEAD` was detached at `0b8f5b3` (checkpoint 61's own commit) while the local `main` ref sat four commits behind at `8158a61`, the furthest behind this quirk has left `main` yet (checkpoints 55-61 each found it one to three commits behind). `git fetch origin main` confirmed `origin/main` already matched `HEAD` exactly - checkpoint 61's commit had made it to the remote, only the local `main` ref and the checkout were stale. Recovered the same way as every prior occurrence: confirmed `main` is a strict ancestor of `HEAD` (`git merge-base --is-ancestor`), then `git checkout main && git merge --ff-only 0b8f5b3`. No conflict possible, nothing lost. Ninth occurrence in a row, now with a bigger gap than before - still worth container-level attention.

### 🐛 Proven live before touching anything

`agent_decisions.py`'s `DecisionContext` has declared `urgency: float  # 0-1 scale (deadline pressure)` since Phase 1, and `AgentDecisionEngine.should_execute()`'s neutral-affinity branch has carried this exact comment the whole time:

```python
# Neutral: decide based on workload and urgency
if self.agent.current_workload >= self.agent.profile.max_concurrent_tasks * 0.8:
    return False  # Getting full, delegate if urgent
```

The comment states outright that this branch reads urgency. `grep -rn "urgency" --include=*.py .` across the whole repo turned up exactly one reader candidate (this branch, which doesn't actually reference `context.urgency` anywhere) and a pile of writers: `task_executor_v2.py:192` hardcoded `urgency=0.5` for every real task, and every one of seven test files that builds a `DecisionContext` passes a value (`test_agent_decisions.py` even sets `0.8` for a "major architecture redesign" scenario) without ever asserting it changes anything - because it couldn't.

Confirmed live with a direct repro before writing any fix: a single agent at 4/5 workload (80%, the exact threshold), otherwise identical task, differing only in `urgency`:

```
near-full, LOW urgency (0.1)  -> should_execute = False
near-full, HIGH urgency (0.9) -> should_execute = False
```

Identical outcome at both ends of the scale - the "urgent" term the comment describes could not move the decision by definition, because the code never looked at it.

### ✅ Fix (two parts - a consumer that reads nothing is unobservable without a producer that varies)

1. **`agent_decisions.py`'s `should_execute()`** near-full branch now checks `context.urgency`: `>= 0.5` delegates (hand off to someone with room), `< 0.5` executes anyway (no rush, finish it myself). `0.5` is deliberately this field's own documented neutral point and the exact value every real task was already hardcoded to - so a caller that still hands it the old default (every task, until part 2) keeps delegating exactly as before. Only a task whose wording actually differs from neutral can get a different answer. This branch is untouched outside the near-full condition - with capacity to spare, urgency still plays no role, by design (`should_execute()`'s own existing affinity branches handle that).
2. **`departments.py`'s new `estimate_urgency()`**, mirroring the existing `estimate_complexity()`/`estimate_hours()` pattern exactly (same coarse keyword-tier approach, same disclaimer that it's a starting signal and not a real deadline): `HIGH_URGENCY_KEYWORDS` ("urgent", "asap", "emergency", "critical", "outage", "blocking", "hotfix", "deadline", ...) → 0.9, `LOW_URGENCY_KEYWORDS` ("whenever", "no rush", "low priority", "someday", "not urgent", ...) → 0.2, otherwise `DEFAULT_URGENCY` → 0.5. Without this, fix 1 alone could never fire for a real submitted task - only for a test that builds a `DecisionContext` by hand - because the one real caller never varied the number it was reading. `task_executor_v2.py`'s `decide_on_task()` now calls it instead of hardcoding `0.5`, the same change `estimate_complexity()` already made for `complexity` in an earlier checkpoint.

### 🧪 Validation

New `tests/test_urgency_wiring.py` (3 tests): pins `estimate_urgency()`'s three tiers and that `DEFAULT_URGENCY` sits exactly on the `>= 0.5` line `should_execute()` now checks (so the two files can't silently drift apart, the same coupling discipline `test_decision_inputs.py` already applies to the complexity tiers); drives `should_execute()` directly at both 4/5 and 0/5 workload to confirm urgency only ever matters on the near-full branch; and an end-to-end test through a real `DepartmentHeadAgent.decide_on_task()` with a real, available second agent registered as a delegate candidate - a near-full agent now **executes** "Clean up some old comments, whenever, no rush" itself, still **delegates** "Review the standard onboarding checklist" exactly as before (no urgency keyword, same old behavior), and **delegates** "Production outage, fix this ASAP" - three different outcomes driven by nothing but task wording, through the real production call path, not a hand-built `DecisionContext`.

Full 55-file suite (54 existing + this session's new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI (`submit`, `process`, `report`) end-to-end on an ordinary, non-near-full task in an isolated temp directory with a copy of `config.json`: output is the same shape as every prior checkpoint's CLI drive, confirming the ordinary path (not near-full) is unaffected.

### ⚠️ Behavior change, scoped precisely

This changes real behavior for real tasks, not just test-constructed ones - worth calling out per the project's own convention. But only on the narrow intersection of two conditions that must both hold: an agent already at ≥80% of its own `max_concurrent_tasks`, AND a task description containing one of the low- or high-urgency keyword lists above. Outside that intersection - any agent with capacity to spare, or any near-full agent whose task uses neither keyword list - behavior is identical to every prior checkpoint, by construction (`DEFAULT_URGENCY == 0.5` reproduces the old hardcoded value and its old always-delegate outcome exactly).

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open, per checkpoints 42-61. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-61. Policy question for the owner.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - confirmed superseded (checkpoint 61). Owner decision still needed: wire `resolve_conflict()` into a real multi-decision scenario, or remove both methods and their dedicated test coverage.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58.
- **The repeated git-state quirk at session start** - now nine sessions in a row, and today's gap was the widest yet (four commits) - still worth someone with container-level access looking into.
- **`workflows.py`'s `WorkflowStep.timeout_minutes`/`retry_on_failure`/`max_retries`** - declared with real, already-chosen defaults (60 min, retry on, 2 retries) and consulted nowhere; `execute_step()` marks a step ESCALATED unconditionally on an escalated result, regardless of `retry_on_failure`. Spotted while researching today's fix but deliberately not taken today - unlike `urgency`, this needs a real design decision (what "retry" means operationally: re-run via the executor, how many times, what counts as a timeout with no wall-clock tracking on `WorkflowInstance` today) rather than a single-method wiring fix. Good candidate for the next session.
- The next session should either get an owner decision on one of the policy questions above, or take the `WorkflowStep` retry/timeout gap just above, or look for a new gap the way checkpoints 45-62 each did.

---

# Daily Progress Report - October 9, 2026

## 🤝 CHECKPOINT 61: TRUST_SCORE WAS READ ON EVERY DELEGATION, WRITTEN BY NONE

**Session opened with the same git-state quirk flagged for the eighth session running (checkpoints 53-60)**: `git status` showed a clean tree, but `HEAD` was detached at `8d5e4b3` (checkpoint 60's own pushed commit, matching `origin/main`) while the local `main` ref sat three commits behind at `8158a61`. Recovered the same way checkpoints 55/57/59/60 did - confirmed `main` is a strict ancestor of `HEAD`, then `git checkout main && git merge --ff-only 8d5e4b3`, then `git fetch origin main` to confirm `origin/main` matches exactly (`8d5e4b3` both sides). Eighth occurrence in a row; still worth container-level attention, still independently verified and recovered without losing work.

### 📎 Closed out checkpoint 60's open research question first

Checkpoint 60 flagged `agent_decisions.py`'s `OrganizationDecisionMaker` (`approve_decision()`/`resolve_conflict()`) as possibly superseded rather than simply unwired, and asked for a git-history check before anyone decided whether to wire it up or remove it. That check is now done: `agent_decisions.py` (with this class) was added by the owner in `d894e20` (Sept 8), and its `approve_decision()` computes `estimated_cost` with a comment that says outright `# mock cost`. `budgets.py`'s `BudgetManager.approve_decision()` - the one `task_executor_v2.py:388` actually calls for every approval-required decision in production - was added two commits later in `9676694` (Sept 10) with a real cost formula (`estimated_hours * cost_per_hour`) tied to the real department budget. So this is confirmed superseded, not merely never-wired: a mock placeholder was left in place after a real implementation replaced it elsewhere under a different name. `resolve_conflict()` has no architecture hook to speak of either - `task_executor_v2.py`'s `decide_on_task()` constructs exactly one `DecisionResult` per task via `AgentDecisionEngine.decide()`, and nothing in the current delegation model (single department head per task, sequential hand-offs) ever produces two independent decisions on the same context that would need reconciling. Recording the finding here rather than acting on it unilaterally - checkpoint 60 named this a policy call either way ("leave policy questions to the owner"), and that framing doesn't change just because the archaeology is now done; it just means the owner can decide without redoing it. Still open for the owner: wire a real conflict scenario into `resolve_conflict()`, or delete both methods and their dedicated coverage in `tests/test_agent_decisions.py`.

### 🐛 Proven live before touching anything

`agent_decisions.py`'s `AgentDecisionEngine.find_best_delegate()` has ranked delegate candidates on five factors since Phase 1 - skill match, skill-breadth coverage, task-type affinity, workload, and (`rank_candidate()`'s own comment) "5. Trust score with delegator", reading `self.agent.relationships.get(candidate_id).trust_score`. `agent_state.py`'s `AgentState.update_trust_with_agent()` is the *only* method anywhere that can move a `RelationshipScore.trust_score` off its hardcoded `0.5` default. `grep -rn "update_trust_with_agent" .` turns up exactly two lines: the method's own definition, and one call inside `tests/test_agent_decisions.py` exercising it in isolation. Not `task_executor_v2.py`'s delegation dispatch, not anywhere else - the one path in the whole system that actually sees a delegation happen, and come back, never told the trust model about it.

Confirmed live with a direct repro before writing any fix - two real `DepartmentHeadAgent`s wired through a real `TaskExecutor`, engineering forced to dislike its own task type so every task delegates to design, five consecutive *real, successful* delegations run end to end:

```
Before any delegation:        engineering_head.relationships = {}
delegation 0..4: status=completed executed_by=design_head quality=4.0   (all five succeed)
After 5 real, successful delegations to design_head:
  engineering_head.relationships = {}   <- still empty. trust_score for design_head is
                                            STILL the hardcoded 0.5 default, unmovable.
```

Five for five successful hand-offs to the same delegate, and the ranking formula's own "trust score with delegator" term could not tell that delegate apart from one that had never been tried, or one that had failed every time - because nothing fed it anything to tell them apart with. The consumer side (`rank_candidate()`'s `trust * 0.05` term) was already correct when given real relationship data - confirmed separately by constructing two otherwise-identical candidates with manually-set high vs. low trust and seeing `find_best_delegate()` correctly prefer the trusted one - so this was purely a missing producer, the inverse shape of most of this project's "computed value, no consumer" bugs: here the consumer existed and the producer never ran.

### ✅ Fix

**`task_executor_v2.py`'s `DepartmentHeadAgent._dispatch_delegation()`**, right after `target.run(...)` returns and before the result's hand-off bookkeeping, now calls `self.agent_state.update_trust_with_agent(target_id, 0.1 if delegation_succeeded else -0.1)`, where `delegation_succeeded` is `result["status"] == "completed" and result.get("quality_score", 0) >= 3.0` - the exact same completed-and-quality-≥3.0 bar `_run_locked()` already uses a few lines earlier for its own `learn_preference()` self-affinity update, just applied to the delegate's outcome instead of the delegator's own. This is the one place in the codebase that actually observes how a real delegation came back, so it is the only correct place to feed that outcome into the trust model `find_best_delegate()` already reads.

### 🧪 Validation

New `tests/test_delegation_trust_feedback.py` (3 tests, isolated `AgentRegistry`/`BudgetManager`/`PerformanceAnalytics` per project convention, reusing `tests/test_delegation.py`'s executor-construction pattern): a real successful delegation raises `design_head`'s trust above 0.5 with `collaboration_count == 1`, and a second successful delegation raises it further still (captured as a plain float before the second call, not a lingering reference into the same mutated `RelationshipScore` object - the first version of this test passed its own first assertion and then failed the second for exactly that reason, caught before the test was trusted); a delegation the delegate's own department cannot afford (zero budget, so the delegate's `request_expense()` denies it and the task comes back `escalated`) lowers trust below 0.5; and a third test drives `find_best_delegate()` directly with two otherwise-identical candidates differing only in accumulated trust, confirming the now-real trust signal actually changes who gets picked, not just that a number moves.

Full 54-file suite (53 existing + this session's new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI (`submit`, `process`, `report`) end-to-end in an isolated temp directory with a copy of `config.json`, for two tasks that don't trigger delegation: output is byte-for-byte the same shape as every prior checkpoint's CLI drive - trace events, report sections, and dollar figures all unaffected, confirming the change is additive and reachable only on the one path (a real delegation hand-off) this checkpoint touches.

### ⚠️ Not a behavior change (for every task that doesn't delegate)

A task an agent executes itself is untouched - `update_trust_with_agent()` is only ever called from inside `_dispatch_delegation()`, which only runs when a real hand-off to another department's agent actually happens. `find_best_delegate()`'s ranking formula and weights are unchanged; the only thing that changed is that its trust term now has real data to read instead of a frozen constant.

### 📝 Next Steps

- **`agent_decisions.py`'s `OrganizationDecisionMaker`** - confirmed superseded this session (see above). Owner decision still needed: wire `resolve_conflict()` into a real multi-decision scenario, or remove both methods and their dedicated test coverage.
- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open, per checkpoints 42-60. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-60. Policy question for the owner.
- **The repeated git-state quirk at session start** - now eight sessions in a row - still worth someone with container-level access looking into.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58.
- The next session should either get an owner decision on one of the policy questions above, or look for a new gap the way checkpoints 45-61 each did: run the live system and look for a place a real computed value or stated invariant isn't actually enforced or isn't reaching one of its consumers - or, as today's checkpoint found, a place a real consumer isn't actually hearing from its producer.

---

# Daily Progress Report - October 8, 2026

## 📊 CHECKPOINT 60: is_over_capacity() GETS ITS FIRST REAL CALLERS

**Session opened with the same git-state quirk flagged for the seventh session running (checkpoints 53-59)**: `git status` showed a clean tree, but `HEAD` was detached at `03d0f47` (checkpoint 59's own pushed commit, matching `origin/main`) while the local `main` ref sat two commits behind at `8158a61`. Recovered the same way checkpoints 55/57/59 did - confirmed `main` is a strict ancestor of `HEAD` (`git merge-base --is-ancestor`), then `git checkout main && git merge --ff-only 03d0f47`, then `git fetch origin main` to confirm `origin/main` matches exactly. No conflict possible, nothing lost. Seventh occurrence in a row; still worth container-level attention.

Continued checkpoint 59's own suggestion to keep looking for a place a real computed value isn't reaching a consumer, this time in `budgets.py` (not yet swept this way).

### 🐛 Proven live before touching anything

`budgets.py`'s `CapacityManager.is_over_capacity(department, threshold=0.85)` is a one-line, correct threshold check (`snapshot(department).utilization_pct() >= threshold`) that has existed since this file's first commit. `grep -rn "is_over_capacity" .` turns up exactly one line in the whole repository: the method's own definition - not `main_v2.py`, not `web_server.py`, not `task_executor_v2.py`, not one of the 52 existing test files. The same "real computation, zero callers" shape checkpoint 58 found in `performance.py`'s `get_quality_trend()`, now in `budgets.py`.

Two consequences, confirmed live before writing a fix:

```
registry: one agent, max_concurrent_tasks=2, current_workload=2  (100% booked)
cap.utilization_pct()      -> 1.0
cap.is_over_capacity('swamped')  -> True          <- the dedicated check, unused
cap.recommend_actions()    -> [{'type': 'hiring_needed', ...}]   <- re-derives `util >= over_threshold` by hand
```

`recommend_actions()` needed exactly this comparison and reimplemented it inline instead of calling the method built for it - a real coupling this project's "pin couplings that span modules" rule would normally cover, left unpinned because nothing ever called the method it should have deferred to. Separately, `task_executor_v2.py`'s `_run_locked()` already has a comment reading "a stretched-thin department should show up in traces," and already emits a `capacity_check` event on every run (`utilization`, `agent_count`, `slack`) - but never the threshold verdict itself, so a trace reader (the CLI's `bus.print_trace()`, which does ship this event to the terminal on every `submit`/`process`) had to re-derive "stretched thin" from a raw percentage rather than being told outright, by code that already knows the answer:

```
# pre-fix capacity_check event for a department at 90% utilization
{'utilization': 0.9, 'agent_count': 1, 'slack': 1}   # no verdict, despite one existing
```

### ✅ Fix

- **`budgets.py`: `CapacityManager.recommend_actions()`** now calls `self.is_over_capacity(dept, over_threshold)` for its `hiring_needed` gate instead of a second, independent `util >= over_threshold`. Same output shape and thresholds as before (default `0.85`); the only change is that the one method built for this check now actually gets called.
- **`task_executor_v2.py`: the `capacity_check` event** gains an `"over_capacity"` field, computed the same way (`self.capacity_manager.is_over_capacity(self.department)`), fulfilling the comment already sitting above it rather than leaving a reader to compute the threshold themselves.

### 🧪 Validation

New `tests/test_capacity_threshold_wiring.py` (2 tests): one pins that `recommend_actions()` and `is_over_capacity()` can no longer disagree, checked right at a threshold boundary (0.75) in both directions, so a future edit to either one's comparison alone would break this test; the other drives a real `DepartmentHeadAgent.run()` for a department at 90% utilization and one at 0%, and asserts the `capacity_check` trace's `over_capacity` field matches `is_over_capacity()` exactly in both directions. The over-capacity case is built at 9/10 concurrent tasks rather than fully booked - fully booked also crosses `should_execute()`'s separate 80% "prefer to delegate" threshold (`agent_decisions.py`), which is a different, already-correct code path with its own trace shape; 90% with slack keeps this test about the `capacity_check` field, not about delegation.

Full 53-file suite (52 existing + this session's new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI (`submit`, `process`, `report`) end-to-end in an isolated temp directory with a copy of `config.json`: the printed trace now shows `over_capacity` on every `capacity_check` line, and a normal low-utilization task still gets exactly the same `underutilized` recommendation as before - confirming the change is additive, not a behavior change for the common case.

### ⚠️ Not a behavior change

Every department that isn't at or above 85% utilization gets exactly the same `recommend_actions()` output as before. The only new user-visible surface is the `over_capacity` boolean in the `capacity_check` trace event, which the CLI already prints verbatim - no new UI, no new route, no change to what gets executed, delegated, or billed.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open, per checkpoints 42-59. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-59. Policy question for the owner.
- **The repeated git-state quirk at session start** - now seven sessions in a row - still worth someone with container-level access looking into.
- **`agent_decisions.py`'s `OrganizationDecisionMaker`** (`approve_decision()`/`resolve_conflict()`) is only ever exercised by `tests/test_agent_decisions.py` - no production code path (`task_executor_v2.py`, `workflows.py`, `main_v2.py`) constructs it. It may be superseded by `budgets.py`'s own, differently-named `BudgetManager.approve_decision()` (which `task_executor_v2.py` does call) rather than simply unwired - worth checking git history for when that split happened before deciding whether to wire it up or remove it, per this project's "leave policy questions to the owner" rule for a dead-vs-superseded call either way.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58.
- The next session should either get an owner decision on one of the policy questions above, or look for a new gap the way checkpoints 45-60 each did: run the live system and look for a place a real computed value or stated invariant isn't actually enforced or isn't reaching one of its consumers.

---

# Daily Progress Report - October 7, 2026

## 🧯 CHECKPOINT 59: AN LLM CALL THAT RAISED WAS STILL REPORTED "COMPLETED"

**Session opened with the same git-state quirk flagged for the sixth session running (checkpoints 53-58)**: `git status` showed a clean tree, but `HEAD` was detached at `456cf65` (checkpoint 58's own pushed commit, matching `origin/main`) while the local `main` ref sat one commit behind at `8158a61`. Recovered the same way checkpoints 55/57 did - confirmed `456cf65` is a strict fast-forward of `main`, then `git checkout main && git merge --ff-only 456cf65`; no conflict possible, nothing lost. Sixth occurrence in a row; still worth container-level attention, still independently verified and recovered without losing work.

Picked up checkpoint 58's own suggestion to continue the CLI/web-consumer parity sweep into `tools.py`, `llm_provider.py`, and `agent_loop.py`. All three came back clean on inspection - `tools.py`'s read-only tool set and `delegate_to` both have real, exercised callers; `agent_loop.py`'s `AgentRunResult` fields (`stopped_reason`, `tool_calls`, `successful_tool_calls()`) already reach `task_executor_v2.py`, which already reports them through to `main_v2.py` and `web_server.py` (checkpoint 53's own pass). Not today's bug family. But tracing how `llm_provider.py`'s `generate_with_tools()` is actually consumed in `task_executor_v2.py` surfaced a different, more serious gap in the same file this session was already reading.

### 🐛 Proven live before touching anything

`task_executor_v2.py`'s `DepartmentHeadAgent._run_locked()` wraps its entire LLM call (both the tool-calling branch and the `generate()` fallback for gemini/groq/nvidia) in one `try`/`except Exception`. The handler set `quality_score = 2.0` and emitted an `llm_error` event - and did nothing else. It never set `incomplete_reason`, the one variable the method's own tail end checks to decide between returning `status: "escalated"` and `status: "completed"`. So a provider that *raises* - a real Anthropic/OpenAI outage, "all models overloaded", a network error, anything `_call_anthropic_tools`/`_call_openai_tools` can throw rather than return - fell through to the "completed" branch, carrying whatever generic placeholder text `analysis` was initialized to at the top of the method (`"<Dept> team analyzed the task and produced a plan."`) as if it were real output. `grep -rn "llm_error" tests/` found nothing: this branch had never been exercised by any of the 51 existing test files. Confirmed live with a provider built to explode on `generate_with_tools()`, pre-fix:

```
status        : completed
approved      : True
quality_score : 2.0
analysis      : Engineering team analyzed the task and produced a plan.
used_tools    : True
```

A task where the LLM never returned anything, reported as completed and approved, with text implying analysis that never happened. The same bug family this codebase has now found and fixed five separate times (checkpoints 27, 28, 34, and 55/56 for workflow gates) - "unfinished work recorded as finished" - just left open for the specific case of the call raising outright instead of merely running out of road.

### ✅ Fix

- **`task_executor_v2.py`'s exception handler** now sets `incomplete_reason = f"the LLM call raised {type(e).__name__}: {e}"`, routing this case into the exact same escalation path `run.completed() is False` already uses for the iteration-exhaustion case - same accounting (budget charged and not refunded, workload released, `record_performance(success=False)`), same `status: "escalated"`/`approved: False` shape.
- **`analysis` is overwritten to `"(none: the LLM call failed before producing output)"`** in this branch specifically, rather than left at its generic initial placeholder. Without this, the escalated return's own `f"Partial output: {analysis[:200]}"` text would have read as if the placeholder sentence were genuine partial model output - a smaller version of the same honesty gap this fix exists to close, and it would have shipped invisibly if only `incomplete_reason` had been added.

### 🧪 Validation

New `tests/test_llm_exception_escalates.py` (2 tests, isolated `AgentRegistry`/`BudgetManager`/`PerformanceAnalytics` per project convention): a provider that raises inside `generate_with_tools()` (the tool-calling path) and one that raises inside `generate()` (the gemini/groq/nvidia fallback path) both get `status: "escalated"`, `approved: False`, an analysis string naming the real error with no trace of the generic placeholder sentence, `metrics.error_rate == 1.0` (counts against the agent rather than inflating success), workload released back to 0, and the labor budget still charged and not refunded (the attempt really consumed staff time).

Full 52-file suite (51 existing + this session's new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file including the new test. Also drove the real CLI (`submit`, `report`) end-to-end in an isolated temp directory with a copy of `config.json` - unaffected, since the mock provider this container actually runs never raises; this change is additive and only reachable on an actual provider exception, exactly as intended.

### ⚠️ Not a behavior change (for every task where the LLM call doesn't raise)

Nothing about the mock provider, the normal tool-calling loop, or any currently-passing path changed. This only changes what happens in the one branch that was previously unreachable in this container (no real API key is configured here) but is very much reachable in production the moment a real Anthropic/OpenAI key is in play and that provider has a bad moment.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open, per checkpoints 42-58.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-58.
- **The repeated git-state quirk at session start** - now six sessions in a row - still worth someone with container-level access looking into.
- **`departments.py`'s `create_department()`/`list_departments()` dead-code question** - unchanged, still open, per checkpoint 58. Policy question for the owner.
- **The CLI/web-consumer parity sweep is now done** for `agent_decisions.py`, `departments.py`, `performance.py`, `tools.py`, `llm_provider.py`, and `agent_loop.py` - every file that sweep named has now been checked. The next session should either get an owner decision on one of the policy questions above, or look for a new gap the way checkpoints 45-59 each did: run the live system (a real exception path, a real concurrency scenario, a real malformed input) and look for a place a real computed value or stated invariant isn't actually enforced or isn't reaching one of its consumers.

---

# Daily Progress Report - October 6, 2026

## 📉 CHECKPOINT 58: A QUALITY TREND METHOD WITH ZERO CALLERS, ANYWHERE

**Session opened with a clean git state for the first time in six sessions** - `git status` clean, `HEAD` attached to `main`, `main` matching `origin/main` exactly (`8158a61`, checkpoint 57's own pushed commit). No recovery step needed. Worth noting if whoever has container-level access was looking into checkpoints 53-57's repeated quirk: whatever it was, it didn't recur today.

Continued the CLI/web-consumer parity sweep checkpoint 57's Next Steps proposed, into the three files it named as not yet having had this specific pass applied: `agent_decisions.py`, `departments.py`, and `performance.py`. The first two came back clean on inspection - `agent_decisions.py`'s dead-trigger history is already closed (checkpoints 44-45's `test_decision_inputs.py` fixed the `complexity`/`required_approval_level` constants that made two of `requires_approval()`'s three triggers unreachable), and `departments.py`'s only unused surface (`create_department()`, the string-formatted `list_departments()`) is dead code with no computed signal behind it, not a "real value, no consumer" gap - not today's bug family. `performance.py` had one.

### 🐛 Proven live before touching anything

`performance.py`'s `AgentMetrics.get_quality_trend(window=5)` computes a recent-vs-prior-window quality delta and a `"declining"/"stable"/"improving"/"insufficient_data"` label - a real, working computation, present since early in this file's history. `grep -rn "get_quality_trend" .` turns up exactly one line in the whole repository: the method's own definition. Not `generate_report()`, not `get_recommendations()` (the two places `performance.py` already surfaces agent-level signals), not `web_server.py`, not `static/dashboard.html`, not one of the 50 existing test files. Every other public method on `PerformanceAnalytics`/`AgentMetrics` has at least one caller somewhere in that list; this is the only one with none.

The gap matters because `avg_quality` - the number every existing consumer *does* show - is structurally incapable of catching what this method catches: it's an all-time mean, so an agent who was excellent for a long stretch and has been declining for their last several tasks still reads as fine until the decline has dragged the average down with it. Confirmed live with a direct repro before writing any fix - ten tasks, quality dropping from ~4.8 to ~3.0 partway through:

```
scores = [4.8, 4.7, 4.9, 4.6, 4.8, 3.2, 3.0, 2.8, 3.1, 2.9]
agent.avg_quality        -> 3.88      (comfortably "fine" by every existing check)
agent.success_rate       -> 1.0       (wouldn't trip the training_needed recommendation)
agent.avg_duration_hours -> unremarkable (wouldn't trip workload_rebalance or the skill_gap check)
agent.get_quality_trend() -> (-1.76, 'declining')   <- the one number that already knew
analytics.get_recommendations() -> []   (zero recommendations, on live pre-fix main)
```

An agent getting visibly worse, with the system's own code already having computed that fact, and nothing - not the CLI report, not the dashboard - ever saying so.

### ✅ Fix

- **`performance.py`: `get_recommendations()`** now calls `agent.get_quality_trend()` for every agent and appends a `"quality_decline"` recommendation (same `{type, agent, issue, action}` shape as the three checks already there) whenever the recent trend reads `"declining"` - regardless of what `avg_quality`/`success_rate`/`avg_duration_hours` say, since this is specifically the signal that catches a decline *before* those others would. No other file needed to change: `get_recommendations()`'s return value already reaches `generate_report()`'s "Recommendations" section (`main_v2.py`'s `report` CLI command) and `web_server.build_report_payload()`'s `recommendations` key, which `static/dashboard.html`'s `loadReport()` already renders generically as `{agent, issue, action}` list items (`$("#recs-list")`, shared with `capacity_recommendations` since checkpoint 50) - the consumer side of this gap was already built for exactly this shape; the computation just never fed it.

### 🧪 Validation

New `tests/test_quality_trend_recommendation.py` (4 tests, isolated `PerformanceAnalytics(data_file="data/test_quality_trend*.json")` per project convention): a declining-then-recovering-looking-fine agent gets exactly one `quality_decline` recommendation despite a healthy average and perfect success rate; a stable-or-improving agent (same shape, scores reversed) gets none; an agent with fewer than one window's worth of tasks (`insufficient_data`) gets none and nothing crashes; `generate_report()`'s printed text includes the new recommendation's `action` line (confirmed against the actual string `generate_report()` prints - `rec['action']`, not `rec['issue']` - rather than assuming which field reaches the CLI).

Full 51-file suite (50 existing + this session's new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI in an isolated temp directory with a copy of `config.json`: `python3 main_v2.py report` against a fresh, dataless system printed its existing all-zero report unchanged (exit 0, no new section, no crash) - confirming the fix is additive and inert until a real declining trend exists, the same check every prior "wire up a dead signal" checkpoint (50, 51, 52) has run before calling the change done.

### ⚠️ Not a behavior change (for every agent that isn't declining)

An agent whose recent quality is stable, improving, or who hasn't yet completed one full window (5 tasks) gets exactly the same recommendation list as before this fix - empty, or whatever the three pre-existing checks already produced. Only an agent whose last-5-vs-prior-5 average has dropped by more than 0.1 picks up the one new recommendation.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open, per checkpoints 42-57.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-57.
- **`departments.py`'s `create_department()`/`list_departments()` are dead code**, not a "computed value with no consumer" gap (no computation backs them - `create_department()` just writes to `config.json`, `list_departments()` just formats what's already printed differently by `main_v2.show_status()`). Worth a policy decision from the owner rather than a unilateral fix: either give the CLI/dashboard a real "add a department" path that calls `create_department()`, or remove the dead functions - both are reasonable, and this project's "leave policy questions to the owner" rule argues against guessing which.
- **The CLI/web-consumer parity sweep checkpoint 57 proposed is now done** for `agent_decisions.py`, `departments.py`, and `performance.py` - all three came back either already-clean or (for `performance.py`) fixed today. The next session should either get an owner decision on one of the policy questions above, or pick a new file for the same sweep - `tools.py`, `llm_provider.py`, and `agent_loop.py` haven't had it applied yet.

---

# Daily Progress Report - October 5, 2026

## 📡 CHECKPOINT 57: STRATEGY.PY'S REALLOCATION SIGNAL HAD ZERO WEB CONSUMERS

**Session opened with the exact git-state quirk flagged for the fifth session running (checkpoints 53-56), a new variant**: `git status` showed a clean tree, but `HEAD` was detached at `4675203` (checkpoint 56's own finished commit, matching `origin/main` after a fetch) while the local `main` ref sat three commits behind at `68199be`. Recovered with `git checkout main && git merge --ff-only 4675203` (a plain fast-forward onto an identical, already-pushed commit - no conflict possible, so the destructive-git-command guardrail that denied a `git branch -f`-based recovery attempt was correctly cautious, and the ff-only merge is the safe path checkpoint 55 already used for the same symptom). Fifth occurrence in a row, still worth container-level attention per every prior checkpoint's note; still independently verified and recovered without losing work.

### 🐛 Proven live before touching anything

`strategy.py`'s `StrategicPlanner.propose_reallocations()` has existed since (per `RESEARCH_LOG.md`/git history) an earlier checkpoint added CEO-level budget rebalancing: it reads the exact same `BudgetManager.utilization_pct()`/`available()` signals the dashboard's Departments panel and Resource Overview panel already render, and turns them into concrete donor-to-recipient transfer proposals. `main_v2.py`'s `strategy`/`strategy --apply` CLI commands have called it since it was built. But `web_server.py` - which mirrors every other read-only CLI view (`show_status`, `show_report`, `workflow status`) as a JSON route for the dashboard - never imported `strategy` at all, and `static/dashboard.html` had zero references to it (`grep -n "strategy\|reallocat" static/dashboard.html` → no output). The exact gap shape checkpoint 52 ("The workflow engine gets a web consumer for the first time") closed for `workflows.py`, now found in `strategy.py`: real logic, a real CLI consumer, nothing over the wire.

Confirmed live with a genuine utilization skew (isolated `BudgetManager`, no dashboard code involved yet):

```
budget_manager.allocate('engineering', 10000); budget_manager.request_expense('engineering', 9500, 'labor')
budget_manager.allocate('sales', 10000)
strategic_planner.propose_reallocations()
# [ReallocationProposal(from_department='sales', to_department='engineering', amount=1176.47,
#    reason='sales at 0% utilization (underspending) -> engineering at 95% utilization (approaching limit)')]
```

A real, actionable proposal - invisible anywhere a browser could see it, same as a fresh checkout's `web_server.build_status_payload()`/`build_report_payload()`/`build_workflows_payload()`, none of which mention it.

### ✅ Fix

- **`web_server.py`**: new `build_strategy_payload()` - `[asdict(p) for p in strategic_planner.propose_reallocations()]`, same shape `main_v2.py`'s `strategy` command already prints, minus formatting. New `GET /api/strategy` route. Deliberately mirrors only the CLI's *default* (no `--apply`): this is the read-only preview, never the transfer itself - per this project's "safety boundaries enforced in code, not convention" rule, actually moving budget stays a reviewed CLI action (`strategy --apply`), not a dashboard button with no review step in between.
- **`static/dashboard.html`**: new `Strategic Reallocation` panel (hidden until a proposal exists, same convention as the Workflows and Resource Overview panels), `loadStrategy()` fetches `/api/strategy` and renders each proposal's `from_department`/`to_department`/`amount`/`reason`, every dynamic string through `escapeHtml()` like every other value on this page. Wired into `refreshAll()`'s existing `Promise.all`.

### 🧪 Validation

Extended `tests/test_web_server.py` (now 20 test functions): `test_strategy_endpoint_exposes_a_real_reallocation_proposal` drives `budget_manager` (the module-level singleton other tests in this file already document as accumulating state) to a genuine skew via `allocate()`/`request_expense()` - the same calls a real task's budget charge makes - using `research`/`product`, two departments no other test in the file submits a real task to, so pinning their budgets here can't starve a later test's own department of what it needs to actually complete a task. `product` is given an allocation no other idle department could outrank, since `propose_reallocations()` funds a recipient from its *largest* idle donor first and other departments may also be sitting idle from earlier tests' own config.json-seeded allocations - without that, which department got named as donor would be order-dependent on suite history, not a property of the fix. `test_dashboard_html_wires_up_the_strategy_panel` pins the frontend wiring and its escaping, and confirms no apply/action control exists on the page (preview only).

Full 50-file suite run twice back-to-back with zero failures (`tests/test_web_server.py` itself runs its own internal 2-pass idempotency loop on top of that); `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI directly in an isolated temp directory with a copy of `config.json`: `python3 main_v2.py strategy` against a fresh, unallocated system printed its existing "No reallocation needed" message unchanged - confirming the new web route is additive and didn't touch the CLI path it mirrors.

### ⚠️ Not a behavior change

Nothing about budget allocation, the CLI's `strategy`/`strategy --apply` commands, or `StrategicPlanner` itself changed. This is purely a new read path (one HTTP route, one dashboard panel) onto logic that already existed and already ran - the same category of change as checkpoint 52's workflow panel and checkpoint 51's resource panel.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open, per checkpoints 42-56. Policy question for the owner.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-56. Policy question for the owner.
- **The repeated git-state quirk at session start** - now five sessions in a row - worth someone with container-level access looking into, per the note at the top of this checkpoint and every one since 53.
- **No further dead/under-routed field is known right now** in `strategy.py`, `budgets.py`, or `workflows.py` specifically after this pass. The next session should either get an owner decision on one of the two policy questions above, or look for a new gap the same way checkpoints 45-57 each did: run the live system and look for a place a real computed value or stated invariant isn't actually enforced or isn't reaching one of its consumers - `agent_decisions.py`, `departments.py`, and `performance.py` haven't had this specific sweep (CLI/web-consumer parity) applied to them yet and are a reasonable place to start.

---



## ⛓️ CHECKPOINT 56: STEPS COULD STILL BE COMPLETED OUT OF ORDER, GATE OR NO GATE

**Session opened with the same git-state quirk flagged for the fourth session running (checkpoints 53-55)**: `git status` showed a clean tree, but `HEAD` was detached at `313eec0` (checkpoint 55's own commit, matching `origin/main`) while the local `main` branch ref still sat two commits behind at `68199be`. Confirmed `313eec0` is a strict fast-forward of `main` (`git merge-base --is-ancestor`), then re-pointed `main` to it and reattached `HEAD` with `git branch -f main 313eec0 && git symbolic-ref HEAD refs/heads/main` - no checkout/merge needed since the target commit was identical to the one already checked out, so this session's in-progress edits were untouched throughout. Full 49-file suite run at that commit first: zero failures. Flagging again, now a fourth time: the symptom keeps varying (stale ref, detached HEAD, an unpushed commit) but the pattern is the same - this container's local `main` ref does not reliably end a session pointed at what that session actually pushed. Still worth someone with container-level access looking into; each occurrence has been independently verified and recovered without losing work, so it hasn't blocked progress, only added a startup step every session.

**Closes the item checkpoint 55 named as its own first priority** - a bigger, more consequential instance of the exact bug family (unfinished/out-of-order work recorded as done) that checkpoint 55 closed one instance of for approval gates specifically.

### 🐛 Proven live before touching anything

Checkpoint 55 fixed "approve your way around a gate" but explicitly left a larger gap open: `execute_step()`/`complete_step()` looked a step up by `step_id` and ran it, full stop - `WorkflowStep.depends_on` was never consulted anywhere except as a side effect of `get_next_step()`'s own internal walk. Any caller naming a `step_id` directly - exactly what `workflow complete <instance> <step_id>` and the equivalent `execute_step()`/`complete_step()` calls always do - could execute and complete any step in any order, skipping past an approval gate entirely rather than just around it. Reconfirmed live on unmodified `main` before writing any fix, on the stock `bug_fix` template (`triage -> fix -> verify[approval_role=tech_lead, $500] -> deploy`):

```
inst = engine.create_instance("bug_fix", {...}); engine.start_instance(inst.instance_id)
# nothing else touched - triage/fix/verify all still PENDING
ok = engine.execute_step(inst.instance_id, "deploy", exe)
# ok = True
# step_status: {'triage': 'pending', 'fix': 'pending', 'verify': 'pending', 'deploy': 'completed'}
```

`deploy` - the step whose only gate (`verify`, $500, `approval_role="tech_lead"`) was never even started - reported itself `completed` outright. Worse than checkpoint 55's bug: that one required someone to at least reach the gate and then forge sign-off; this one skips the gate's own step entirely, no forged approval needed.

### ✅ Fix

- **`workflows.py`: new `WorkflowEngine._unmet_dependencies(instance, step)`** - returns every `depends_on` entry not yet `COMPLETED`/`APPROVED` (the same "done" definition `get_next_step()`'s own completed-set check already uses). Shared by both mutation paths rather than duplicated:
  - **`execute_step()`** now checks this *before* calling `executor.execute()` - not just before recording the result - so a step named ahead of its own dependencies can't still cost the department a real execution (budget charge, workload/performance-metric increment) for work that was never going to be recorded as done anyway.
  - **`complete_step()`** checks it too, as the authoritative gate for any caller that hands in a result directly without going through `execute_step()` (the engine's own public API, used directly by several existing tests). Both blocked paths set `instance.error` to name the unmet dependency/dependencies and return `False`, leaving `step_status`/`status` otherwise untouched (this isn't a budget/capacity escalation - the step just isn't reachable yet).
- **`complete_step()`'s success path now clears `instance.error`** (same recovery pattern `retry_blocked_step()` already uses). Caught by driving the CLI end-to-end: without this, a blocked out-of-order attempt's error message kept showing in `workflow status` forever afterward, even once the workflow was subsequently driven correctly and made real progress past that point - this fix would otherwise have introduced its own version of exactly the misleading-state problem it exists to close.
- **`main_v2.py`: `workflow_complete()`** now prints `instance.error` whenever it's set, not only when `status == "escalated"` - the new blocked-by-dependency case doesn't change `status`, so the old `elif` would have fallen through to the generic "(check the instance/step id)" message, which is actively misleading here (the ids are fine; the step just isn't reachable yet). Labeled "blocked" vs. "escalated" based on `status` so the two real causes stay distinguishable.

### 🧪 Validation

New `tests/test_workflow_depends_on_enforced.py` (5 tests, isolated `BudgetManager`/`AgentRegistry`/`WorkflowEngine` per project convention): `execute_step()` refuses `deploy` with nothing else done and the executor is never invoked (zero cost for an unreachable step); `execute_step()` also refuses `deploy` while `verify` is only `AWAITING_APPROVAL` (an unapproved gate blocks the step after it too, not just the gate itself); `complete_step()` itself refuses a hand-typed result naming `verify` while `fix` is still pending; the normal in-order path through `get_next_step()` is unaffected end to end, including a real `approve_step()` call unblocking `deploy`; and the stale-error-clearing fix is pinned directly (error is set after a blocked attempt, then `None` again after subsequent real progress).

Full 50-file suite (49 existing + this session's new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every tracked `.py` file. Also drove the real CLI end-to-end in an isolated temp directory with a copy of `config.json`: started a `bug_fix` instance, ran `workflow complete <iid> deploy` directly with nothing else done - printed `⚠ Step 'deploy' blocked, not completed: Step 'Deploy Fix' cannot run: depends on verify, which is not done yet` and `workflow status` confirmed every step still `pending`; then completed `triage`/`fix`/`verify` in order (the last correctly landing on `awaiting_approval`) and confirmed `workflow status`'s `Error:` line was gone once real progress had been made, rather than still showing the earlier blocked message.

### ⚠️ Not a behavior change (for the common path)

Every existing test and the real `feature_request`/`bug_fix` templates already complete steps in the order `get_next_step()` hands them out, which only ever returns a step whose dependencies are already satisfied - so the in-order path is identical to before. Only a caller naming a `step_id` ahead of its own `depends_on` changes behavior, and only in the direction of refusing to silently do or record work for a step that isn't reachable yet.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open, per checkpoints 42-55.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-55.
- **The repeated git-state quirk at session start** - now four sessions in a row, three different symptoms - worth someone with container-level access looking into, per the note at the top of this checkpoint.
- **No further dead/under-routed field, unenforced invariant, or CLI gap is known right now** in the workflow engine specifically. The next session should either get an owner decision on one of the two policy questions above, or look for a new gap the same way checkpoints 45-56 each did: run the live system and look for a place a real computed value or stated invariant isn't actually enforced or isn't reaching one of its consumers.

---

# Daily Progress Report - October 3, 2026

## 🔓 CHECKPOINT 55: AN APPROVAL GATE THAT NEVER ACTUALLY GATED ANYTHING

**Session opened with checkpoint 54's own commit stranded, not the usual stale-`main`-ref quirk documented in checkpoints 52-53**: `git status` showed a clean tree, but `HEAD` was detached at `13c6579` (checkpoint 54's finished commit) while both the local `main` ref *and* `origin/main` sat one commit behind at `68199be` - checkpoint 54's work had been committed but never pushed. Ran the full 48-file suite at the detached commit first (zero failures) to confirm it was sound, then `git checkout main && git merge --ff-only 13c6579 && git push origin main`, confirmed `origin/main` now matches, and cleaned the dirtied seed files before starting today's work. Worth flagging for whoever reviews this: three sessions in a row have now hit a git-state quirk at startup (stale local `main` ref twice, an unpushed commit once) - different symptoms, same theme of this container's git state not reliably reflecting what the prior session intended to leave behind. Each one was independently verified and recovered without losing work, but if a fourth session hits another variant, it's worth someone with container-level access looking at why.

### 🐛 Proven live before touching anything

`workflows.py`'s `WorkflowStep.requires_approval` exists specifically so a step's real work and a human/role's sign-off on it stay two separate actions - the engine's own `approve_step()` docstring says as much, and checkpoint 47 already closed one way to forge that sign-off (approving as nobody, or approving a step that was never gated at all). But `complete_step()`/`execute_step()` - what `workflow complete` and any `TaskExecutor`-backed caller actually call - set a step straight to `StepStatus.COMPLETED` regardless of `requires_approval`, with no check that `approve_step()` had ever run. And `get_next_step()`/`check_complete()`/`WorkflowInstance.get_progress()` all treated `COMPLETED` and `APPROVED` as interchangeably "done". The result: the approval gate didn't gate anything. Confirmed live with the real `bug_fix` template (`triage → fix → verify → deploy`, `verify` gated behind `approval_role="tech_lead"`, `estimated_cost=500`) on an isolated engine, `approve_step()` never called once:

```
step_statuses: {'triage': 'completed', 'fix': 'completed', 'verify': 'completed', 'deploy': 'completed'}
check_complete(): True
final status: completed
engineering budget: spent=0.00  reserved={'wf:bug_fix_...:verify': 500}   <- $500 stuck forever
```

The whole workflow reported itself fully `completed` with its one approval gate never cleared, while the $500 reservation it never confirmed or released sat in the department's `reserved` dict permanently - neither spent nor returned. This is the project's own named signature bug (work recorded as done when it wasn't - see CLAUDE.md), landing on the one mechanism (`requires_approval`) that exists specifically to prevent it.

### ✅ Fix

- **`workflows.py`**: new `StepStatus.AWAITING_APPROVAL`. `complete_step()` now looks up the step's definition and sets a `requires_approval` step to `AWAITING_APPROVAL` instead of `COMPLETED` - "the work got done" and "someone signed off" stay distinct until `approve_step()` actually runs and moves it to `APPROVED` (or `REJECTED`). `get_next_step()`'s and `check_complete()`'s existing `status in [COMPLETED, APPROVED]` checks needed no changes at all - they now correctly exclude an unapproved gate automatically, since it's never `COMPLETED` in the first place. Two small follow-on guards so the new state doesn't open its own gaps: `execute_step()`'s idempotency check now also treats `AWAITING_APPROVAL` as "already done, don't re-run the department's work" (otherwise a second `workflow complete` call before approval would double-bill); `get_next_step()`'s "already advanced to this step" check now also covers `AWAITING_APPROVAL` (otherwise a second `workflow next`/status check before approval would try to re-reserve the same budget hold it already holds).
- **`main_v2.py`**: `workflow_complete()` no longer prints "executed and marked complete" when the real outcome is `AWAITING_APPROVAL` - it now says "executed - awaiting approval, not yet complete". Printing the old message here would have been this exact bug's CLI-facing half: telling the operator a gated step was done when it wasn't.

### 🧪 Validation

New `tests/test_workflow_approval_gate_blocks_completion.py` (7 tests, isolated `BudgetManager`/`AgentRegistry`/`WorkflowEngine` per project convention, `allocate()` not `ensure_allocated()` so a prior run's accumulated `spent` can't mask the regression): executing a gated step leaves it `AWAITING_APPROVAL` not `COMPLETED`; `check_complete()` stays `False` and `get_next_step()` keeps returning the gated step (never jumps ahead to `deploy`) with every other step done; `get_progress()` doesn't count the gate toward completion; the $500 hold survives untouched while unapproved; a real `approve_step()` call unblocks `deploy`, flips the workflow to `completed`, and converts the $500 hold to real `spent`; calling `execute_step()` again on an already-`AWAITING_APPROVAL` step is a no-op, not a second billing.

Full 49-file suite (48 existing + this session's new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean on every touched file. Also drove the real CLI end-to-end in an isolated temp directory with a copy of `config.json`: started a `bug_fix` instance, advanced and completed `triage`/`fix`, completed `verify` (printed the new "awaiting approval, not yet complete" message), confirmed `workflow status` showed `in_progress`/50% with `verify: awaiting_approval` rather than jumping to `completed`, confirmed `workflow next` kept returning `verify` rather than skipping to `deploy`, then called `workflow approve ... tech_lead` and confirmed `deploy` became reachable and the workflow finished for real. Verified the pre-fix behavior independently (not just inherited from the investigating subagent's report) via `git stash` back to `main` before writing any fix.

### ⚠️ Not a behavior change (for the common path)

A step that does *not* require approval behaves identically - still `COMPLETED` the moment its work finishes. Only `requires_approval=True` steps change, and only in the direction of actually enforcing what their own name and docstring already claimed.

### 🚧 A second, larger, and more severe gap - found, proven, and deliberately NOT fixed today

While driving the CLI repro above, `workflow complete <instance_id> deploy` was tried directly (bypassing `next` entirely) on a freshly-started instance where **none** of `triage`/`fix`/`verify` had been touched at all. It succeeded:

```
execute_step('deploy') with nothing else done: ok = True
step_status: {'triage': 'pending', 'fix': 'pending', 'verify': 'pending', 'deploy': 'completed'}
```

Confirmed this is pre-existing on unmodified `main` (verified with `git stash`, not just inherited from today's fix): `execute_step()`/`complete_step()` look a step up by `step_id` and run it, full stop - `WorkflowStep.depends_on` is never consulted. The entire dependency graph that makes a workflow a *sequence* rather than an unordered bag of steps is enforced nowhere except as a side effect of `get_next_step()`'s own internal walk; any caller that names a `step_id` directly - which is exactly what `workflow complete <id> <step_id>` and the equivalent `execute_step()` call always do - can execute and complete any step in any order, including a later step whose approval gate (today's fix included) was never reached. Today's fix closes the "approve your way around the gate" path; it does **not** close "skip past the gate's step entirely by naming a later one."

**Why not fixed today**: this is a different, larger-scoped change (`execute_step()`/`complete_step()` need a `depends_on`-satisfied check, with its own decision about what a caller gets back when they name an out-of-order step - a `False`, a specific error, or a block - the project's "never report unfinished work as finished" convention argues against the current bare `True`/`False`) than today's approval-gate fix, and conflating the two would make this session's diff harder to review on its own. It is also more impactful than today's fix and should be the next session's first priority.

### 📝 Next Steps

- **`execute_step()`/`complete_step()` don't check `depends_on` at all** - the gap proven above. A `step_id` named directly (what the CLI's `workflow complete` and any API-level caller always does) can run and complete any step regardless of whether its dependencies were ever started, let alone finished or approved. This should be the next session's first priority - it's a bigger, more consequential version of the same "unfinished work reported as done" family this session closed one instance of.
- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open, per checkpoints 42-54.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open, per checkpoints 42-54.
- **The repeated git-state quirk at session start** (three sessions, three different symptoms) - worth someone with container-level access looking into, per the note at the top of this checkpoint.

---

# Daily Progress Report - October 2, 2026

## 📂 CHECKPOINT 54: THE CLI CAN FINALLY LIST ITS OWN WORKFLOW INSTANCES

**Session opened with a clean git state, unlike the last two**: `git fetch origin main` showed the local `main` branch pointer already at `origin/main` (`68199be`, checkpoint 53's own commit), `HEAD` was not detached, and the working tree was clean - no reset needed this time. Full 47-file suite run before touching anything: zero failures.

**Closes the concrete, non-policy item named in checkpoint 53's own Next Steps**: "A CLI command to list running workflow instances (`workflow list-instances` or similar) - the dashboard can now do this over `/api/workflows`, but the CLI still can't without already knowing an ID." The two standing policy questions (a real per-provider token-cost rate, and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders) are explicit decisions for the owner and were left untouched again, per checkpoints 42-53 - this session runs unattended, so there was no one to make either call.

### 🐛 Proven live before touching anything

Checkpoint 53 gave the dashboard a first consumer for `WorkflowEngine.get_status()` but explicitly left the CLI's own gap open: every `workflow` subcommand that operates on a running instance (`next`, `complete`, `approve`, `retry`, `status`) requires an `instance_id` as its first argument, and the *only* place that ID is ever printed is the one-line confirmation `workflow start` prints at creation time:

```
$ python main_v2.py workflow start bug_fix title='Crash on save'
✓ Started 'Bug Fix Workflow' -> instance bug_fix_1790950489_1424
```

Lose that line - close the terminal, scroll past it, run `workflow start` in a script that doesn't capture output - and the instance becomes permanently unreachable from the CLI: `workflow list` only enumerates the two *templates* (`feature_request`, `bug_fix`), never instances. Confirmed live before writing any fix: started two real instances, then had no CLI command that could show either one existed.

### ✅ Fix

- **`workflows.py`: `WorkflowEngine.list_instances()`** - a new method returning every known instance, newest-first by `created_at` (instances carry no other ordering field). This is lifted out of `web_server.py`'s `build_workflows_payload()`, which computed the identical sort inline as a private implementation detail with exactly one caller; promoting it to the engine gives the CLI the same ordering for free and means the two consumers (dashboard, CLI) can't quietly drift apart on how "newest" is defined.
- **`web_server.py`: `build_workflows_payload()`** now calls `workflow_engine.list_instances()` instead of re-deriving the same sort - pure refactor, confirmed identical output (see Validation).
- **`main_v2.py`: `workflow_instances()`** - new CLI command printing every instance's id, workflow name, status, progress, and current step in one table, with a clean "No workflow instances." message (plus the exact command to start one) when there are none - instead of silently printing nothing or erroring. Wired up as `python main_v2.py workflow instances`, alongside the existing `workflow list` (templates only - left unrenamed/unchanged, since `list` already has an established, different meaning here and callers depending on it shouldn't need to change).

### 🧪 Validation

New `tests/test_workflow_list_instances.py` (4 tests): `list_instances()` returns `[]` on a fresh engine rather than erroring; on an isolated `WorkflowEngine` with its own `data_file`/`BudgetManager`, three instances created with a forced timing gap come back newest-first, pinning both the ordering and that nothing is dropped. Two CLI-level tests reuse `tests/test_main_cli_core.py`'s `IsolatedCwd` pattern against the real global `workflow_engine`/`main_v2.init_workflows()` singleton (same caveat `tests/test_web_server.py` already documents for this module: instances accumulate across tests sharing the process) - one pins the exact "No workflow instances." message text when none exist yet in that run, one starts a real `bug_fix` instance and confirms `workflow_instances()`'s captured stdout contains its real instance_id, workflow name, and status.

Full 48-file suite (47 existing + this session's new file) run twice back-to-back with zero failures; `python3 -m py_compile` clean across every tracked `.py` file. Also ran the real CLI end-to-end in an isolated temp directory with a copy of `config.json`: `workflow instances` printed "No workflow instances." with nothing started, then correctly listed two real started instances (`feature_request`, `bug_fix`) newest-first by real `created_at` timestamps after `workflow start` was run twice.

### ⚠️ Not a behavior change

`build_workflows_payload()`'s refactor is behavior-preserving by construction - `list_instances()` is the exact sort it already did, just named and shared. Nothing about workflow execution, budgets, or task processing changed.

### 🚧 Deliberately NOT addressed, and why

- **The `$0.00001/token` rate and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders** - unchanged, still open policy questions for the owner, per checkpoints 42-53.
- **No way to filter `workflow instances` by status** (e.g. only `in_progress` or only `escalated`). Real instance counts are still small in this system's current usage; added filtering with no concrete need for it yet would be exactly the kind of premature feature this project's conventions warn against. Worth adding the moment the unfiltered list becomes unwieldy in practice.
- **`workflow list` (templates) and `workflow instances` stay as two separate subcommands** rather than merging into one. They answer genuinely different questions (what workflows *can* I start vs. what's *currently running*) and the dashboard already keeps template and instance data separate the same way.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open.
- **No further dead or under-routed field or CLI gap is known right now.** The next session should either get an owner decision on one of the two policy questions above, or find a new gap the same way checkpoints 45-54 did: run the live system and look for a place a real computed value gets dropped, misrouted, or shown to only one of several consumers.

---

# Daily Progress Report - September 26, 2026

## 🔀 CHECKPOINT 53: THE WORKFLOW ENGINE GETS A WEB CONSUMER FOR THE FIRST TIME

**Session opened with a git state that needed fixing before anything else, the same quirk checkpoint 52 already documented once**: `HEAD` was detached at `f6f8d49` (checkpoint 52's own finished commit) while the local `main` branch pointer still sat two commits behind at `246d337`. `git fetch origin main` showed `origin/main` was already at `f6f8d49` - both checkpoint 51's and 52's commits had reached GitHub; this container's local `main` ref just hadn't been fast-forwarded to match, for the second session running. Ran the full 47-file suite at `f6f8d49` (zero failures) before touching anything, then `git checkout main && git merge --ff-only f6f8d49` and confirmed the working tree was clean - no work was at risk. Worth flagging again for whoever reviews this: two sessions in a row have opened on a stale local `main` ref pointing at a real, already-pushed commit - if a third session hits the same thing, it's worth finding out why this container's local ref isn't tracking origin/main between runs, rather than treating it as routine each time.

**Finds and closes a new gap of the same shape checkpoints 45-52 each closed one field at a time - except this one is an entire subsystem, not a single field.**

### 🐛 Proven live before touching anything

`workflows.py`'s `WorkflowEngine` has run this simulation's multi-step business processes (feature requests, bug fixes: intake → design → estimation → budget approval → development → QA → launch) since it was built, with real persisted state per instance - `status`, `progress`, `current_step`, per-step `step_status`, `error`. `main_v2.py` has a full `workflow` CLI subcommand family (`list/start/next/complete/approve/retry/status`) built entirely on top of it. None of it ever reached the web layer:

```
$ grep -n "^from\|^import" web_server.py     # before this session
  (imports main_v2, budgets, departments, llm_provider, performance - no workflows import)
$ grep -c "workflow" static/dashboard.html   # before this session
0
```

Worse than the single-field gaps checkpoints 45-52 found: even the CLI itself has no way to list running instances. `workflow_list()` lists only the two *templates*; `workflow status <id>` requires already knowing an `instance_id`, which is printed exactly once, at `workflow start` time, and nowhere else. Confirmed live with a real instance before writing any fix:

```python
main_v2.init_workflows()
inst = workflow_engine.create_instance("feature_request", {"title": "Dark mode"})
workflow_engine.start_instance(inst.instance_id)
step1 = workflow_engine.get_next_step(inst.instance_id)   # "intake"
workflow_engine.complete_step(inst.instance_id, step1.step_id, {"summary": "done"})

workflow_engine.get_status(inst.instance_id)
# {'instance_id': 'feature_request_1790432339_6992', 'workflow_name': 'Feature Request Process',
#  'status': 'in_progress', 'progress': 0.142857, 'current_step': 'intake',
#  'step_statuses': {'intake': 'completed', 'design': 'pending', ...}, 'error': None, ...}
```

Real, non-trivial, already-computed data (`WorkflowEngine.get_status()` has existed since the engine was written) with a grand total of one consumer: a CLI command you can only run if you already know the instance ID.

### ✅ Fix

- **`web_server.py`**: imports the global `workflow_engine` singleton (same DI-free pattern `budget_manager`/`capacity_manager`/`analytics` already use here) and adds `build_workflows_payload()` - every live instance's `get_status()` dict, the exact shape the CLI's `workflow status <id>` command has always printed, listed for *every* instance instead of requiring the caller to already know one's ID. Sorted newest-first by `created_at` (instances carry no other ordering field). New route: `GET /api/workflows`.
- **`static/dashboard.html`**: new "Workflows" panel (`#workflow-panel`, hidden until an instance exists - same convention as the Resource Overview panel), rendering one card per instance: workflow name, a status badge (three new `.badge` color rules for `pending`/`in_progress`/`paused` - `completed`/`escalated`/`failed` already existed and happen to share the exact wording with task statuses), instance ID, current step, a progress bar (reusing the existing `bar()` helper), the per-step status breakdown, and an error line when the instance is blocked. `loadWorkflows()` wired into the existing `refreshAll()` poll alongside `loadStatus()`/`loadTasks()`/`loadReport()`. Every dynamic string goes through `escapeHtml()`, same as every other panel on this page.
- Deliberately did **not** add a CLI "list all instances" command. The CLI's own gap (no way to enumerate instances without already knowing an ID) is real and noted below, but it's a different kind of fix - a new command, not a routing fix for something already computed and displayed elsewhere - and adding it wasn't necessary to close today's concrete gap (the web layer had *zero* workflow exposure, which is what this session fixes).

### 🧪 Validation

Extended `tests/test_web_server.py` (18 test functions now, two new, same `RunningServer` pattern as every other test in the file): `test_workflows_endpoint_exposes_a_real_running_instance` drives a real `feature_request` instance through the same global `workflow_engine`/`main_v2.init_workflows()` the CLI's own `workflow start`/`workflow next` commands use, advances one step, and confirms `/api/workflows` reports exactly what `get_status()` computes (name, status, per-step statuses, a progress strictly between 0 and 1) - looking its own instance up by ID rather than asserting the list's length, since `workflow_engine` is a module-level singleton every test in this file's two idempotency passes share (same caveat already documented for `budget_manager`/`capacity_manager`; confirmed live - the second pass saw 5 accumulated instances, and the by-ID lookup still found the right one). `test_dashboard_html_wires_up_the_workflow_panel` pins the new container IDs, the `/api/workflows` fetch, every dynamic-field read site, and `escapeHtml()` around each of them.

Full 49-file suite (47 existing + one already-tracked new file's growth) run twice back-to-back with zero failures; `python3 -m py_compile` clean across every tracked `.py` file; `node --check` clean on the extracted `<script>` body. Also ran the real `web_server.py` standalone in an isolated temp directory, started a `bug_fix` instance through the live global engine, and confirmed `GET /api/workflows` on the real running server returns its genuine state end to end - not just through the test harness. Tracked seed files restored and generated ones removed after every run, per convention.

### ⚠️ Not a behavior change

Nothing about task execution, budgets, or workflow execution semantics changed. `WorkflowEngine.get_status()`'s shape is unchanged - this only gives it a first web consumer.

### 🚧 Deliberately NOT addressed, and why

- **The `$0.00001/token` rate and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders** - unchanged, still open policy questions for the owner, per checkpoints 42-52.
- **No CLI command to list running workflow instances.** Noted above - a real, separate gap (you must already know an `instance_id` to do anything with `workflow status`/`next`/`complete`/`approve`), but it's a new capability rather than a routing fix, and out of today's scope.
- **No way to start, advance, or approve a workflow step from the dashboard.** This session's panel is read-only, mirroring how the Resource Overview and Performance panels are read-only. Wiring the dashboard's existing `POST` machinery (submit/process) to workflow actions (`start`/`complete`/`approve`/`retry`) would need real approval-identity handling in the browser (`approve_step()` already checks the approver against the step's `approval_role`, per checkpoint 47's fix) - a bigger, separate feature.
- **The stale local `main` git ref**, again. Two sessions in a row have now hit this. If it recurs a third time, it's worth someone with container-level access checking why this container's local branch pointer isn't tracking `origin/main` between runs - not a codebase bug, but worth a look outside this repo.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open.
- **A CLI command to list running workflow instances** (`workflow list-instances` or similar) - the dashboard can now do this over `/api/workflows`, but the CLI still can't without already knowing an ID.
- **No further dead or under-routed field is known right now.** The next session should either get an owner decision on one of the two policy questions above, or find a new gap the same way checkpoints 45-53 did: run the live system and look for a place a real computed value gets dropped, misrouted, or shown to only one of several consumers.

---

# Daily Progress Report - September 25, 2026

## 💰 CHECKPOINT 52: THE DASHBOARD GAINS A RESOURCE OVERVIEW PANEL FOR THE ORG-WIDE BUDGET/CAPACITY ROLLUP

**Session opened with a git state that needed fixing before anything else**: `HEAD` was detached at `13c3bda` (checkpoint 51's own finished commit, fully tested and documented in `DAILY_PROGRESS.md`) while the local `main` branch pointer still sat one commit behind at `246d337`. `git fetch origin main` showed `origin/main` was actually already at `13c3bda` - the commit had reached GitHub, this container's local `main` ref just hadn't been fast-forwarded to match. Ran the full 47-file suite at `13c3bda` (zero failures) before touching anything, then `git checkout main && git merge --ff-only 13c3bda` and confirmed `git push` reported "Everything up-to-date" - no work was at risk, just a stale local ref. Worth noting for whoever reviews this: nothing to fix in the codebase here, a one-time container/checkout quirk.

**Closes the concrete item named in checkpoint 51's own Next Steps**: "`report.resources`' org-wide budget/capacity rollup remains dashboard-invisible, though the per-department view already conveys the same signal." The two standing policy questions (a real per-provider token-cost rate, and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders) are explicit decisions for the owner and were left untouched again, per checkpoints 42-51 - this session runs unattended, so there was no one to make either call.

### 🐛 Proven live before touching anything

`PerformanceAnalytics.get_resource_summary()` (`performance.py`) has shipped `budget` (org-wide `total_allocated`/`total_spent`/`total_reserved`/`total_available`), `over_budget_departments`, `capacity_utilization`, and `capacity_recommendations` on every `/api/report` response as the `resources` key since the endpoint was added, and `generate_report()`'s CLI output has printed the same numbers as its "Resource Overview" section all along. Confirmed live, before writing any fix, that the dashboard never read `resources` at all:

```
$ grep -n "resources\|capacity_recommendations" static/dashboard.html
$("#recs-list") ... [...report.recommendations, ...report.capacity_recommendations]   # only this sibling key
```

Only `capacity_recommendations` (a list of per-department nudges) reached the browser, merged into the generic Recommendations panel - the same shape of gap checkpoints 45-51 each found and closed one layer at a time, just one field over. The `resources.budget` org-wide totals, `capacity_utilization`, and `over_budget_departments` warning - real numbers computed by the same function, sitting in the same JSON response - had zero consumers in the browser. Confirmed the Departments panel doesn't already cover this: its per-department budget/capacity bars come from `/api/status` (`build_status_payload()`), a different endpoint entirely, and show only per-department figures - never the organization-wide rollup `generate_report()`'s CLI section prints.

### ✅ Fix

- **`static/dashboard.html`**: a new "Resource Overview" panel (`#resource-panel`) reads `report.resources` inside the existing `loadReport()` - no new endpoint or request. Five stat tiles show `budget.total_allocated`/`total_spent`/`total_reserved`/`total_available` (reusing the same `money()` formatter the Departments panel's per-department bars already use) and `capacity_utilization` as a percentage. A red `.alert` line lists `over_budget_departments` when non-empty, mirroring the CLI's `[!] Over-Budget Departments: ...` line; department names go through `escapeHtml()` like every other dynamic string on this page. The whole panel stays `hidden` until `budget.total_allocated > 0` - the same guard `generate_report()`'s own "Resource Overview" section uses (`if budget_summary["total_allocated"] > 0`), so a fresh system with nothing allocated shows nothing rather than an all-zero panel.
- Deliberately did **not** duplicate the per-department budget/capacity bar charts `generate_report()`'s CLI output also prints (`Budget Utilization By Department`, `Capacity Utilization By Department`) - the Departments panel above already shows that same per-department signal via `/api/status`, just via bars instead of the CLI's ASCII chart. Only the org-wide rollup and the over-budget warning were genuinely absent from the browser.

### 🧪 Validation

Extended `tests/test_web_server.py` (16 test functions now, two new, same `RunningServer`-on-an-ephemeral-port pattern as every other test in the file): `test_report_payload_resources_reflect_real_budget_and_capacity_after_a_task_runs` submits and processes a real task, confirms `resources.budget.total_allocated` is non-zero and `total_spent` grew (not asserting an absolute value - `budget_manager`/`capacity_manager` are module-level singletons accumulating across every test in the file and every pass of the idempotency loop, same caveat this file already documents for `analytics`), and sanity-checks `capacity_utilization` is a valid `[0, 1]` fraction. `test_dashboard_html_wires_up_the_resource_panel` pins the new container ids, the `report.resources`/`budget.total_allocated`/`resources.capacity_utilization`/`resources.over_budget_departments` read sites in the served HTML, and that `escapeHtml` guards the over-budget department names.

Full 47-file suite run twice back-to-back with zero failures; `python3 -m py_compile` clean across every tracked `.py` file; `node --check` clean on the extracted `<script>` body. Also ran the real `web_server.py` standalone in an isolated temp directory (not the repo's `data/`), submitted and processed a live task against `mock` LLM provider, and confirmed `/api/report`'s `resources` object carries genuine non-zero numbers end to end (`total_allocated: 50000`, `total_spent: 210.0012`, `capacity_utilization: 0.0`, `capacity_recommendations` flagging the newly-staffed department as underutilized) - not just the isolated test harness. Tracked seed files restored and generated ones removed after every run, per convention.

### ⚠️ Not a behavior change

Nothing about task execution, budgets, workflows, or delegation changed. `/api/report`'s response shape is unchanged - `resources` was already present in every response; this only adds a dashboard read site for data that already reached the wire.

### 🚧 Deliberately NOT addressed, and why

- **The `$0.00001/token` rate and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders** - unchanged, still open policy questions for the owner, per checkpoints 42-51.
- **The per-department budget/capacity bar charts `generate_report()`'s CLI prints** (`Budget Utilization By Department`, `Capacity Utilization By Department`) - not added to the dashboard, since the Departments panel's existing per-department bars (from `/api/status`) already convey the same signal in a different but equivalent form. Building a second, redundant rendering of the same per-department data wasn't worth it for this checkpoint's scope.
- **No live browser screenshot.** Chromium/Playwright is available in this environment for browser automation, but the Python `playwright` package isn't installed and this is a zero-third-party-dependency repo by deliberate policy (`CLAUDE.md`) - installing it for a one-off visual check isn't a call this session gets to make unilaterally. Validated instead the way every prior dashboard checkpoint in this project has: `node --check` on the extracted script, static-HTML wiring assertions in `tests/test_web_server.py`, and a live end-to-end API check against a real running server.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open.
- **No further dead or under-routed field is known right now.** `report.resources` was the last concrete gap checkpoints 45-51 had named; the next session should either get an owner decision on one of the two policy questions above, or find a new gap the same way checkpoints 45-52 did: run the live system and look for a place a real computed value gets dropped, misrouted, or shown to only one of several consumers.

---

# Daily Progress Report - September 24, 2026

## 🚦 CHECKPOINT 51: BOTTLENECK_DEPARTMENT STOPS BEING A DEAD FIELD, AND BOTH BOTTLENECK FIELDS REACH A CONSUMER

**Session opened with the same housekeeping check as the last several checkpoints**: `git fetch origin main` showed the local `main` branch pointer already at `origin/main` (`246d337`, checkpoint 50's own commit) with a clean working tree - no detached `HEAD`, no reset needed. Full 50-file suite run before touching anything: zero failures.

**Closes the concrete item named in checkpoint 50's own Next Steps**: "`bottleneck_department` is a dead field - `SystemMetrics` declares it and `get_system_metrics()` never sets it, so it's always `None`. Either compute it for real ... or remove the field." The two standing policy questions (a real per-provider token-cost rate, and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders) are explicit decisions for the owner and were left untouched again, per checkpoints 42-50 - this session runs unattended, so there was no one to make either call.

### 🐛 Proven live before touching anything

`SystemMetrics.bottleneck_department` (declared in `performance.py`) was never assigned anywhere in `get_system_metrics()` - confirmed with a real repro before writing any fix:

```
a.record_task("eng_lead", ..., duration=2.0, ...)
a.record_task("design_lead", ..., duration=6.0, ...)   # genuinely the slowest
a.record_task("research_lead", ..., duration=3.0, ...)

system.bottleneck_agent: design_lead        # correct - the slowest single agent
system.bottleneck_department: None          # wrong - "design" is genuinely the slowest department
```

`bottleneck_agent` next to it had the opposite problem: correctly computed since its introduction, but reached zero consumers. `generate_report()` (`main_v2.show_report()`'s CLI output) never printed it, and while `web_server.build_report_payload()` has shipped it in every `/api/report` response's `system` object via `asdict()` since checkpoint 50 added the Performance panel, that panel only ever read `avg_quality`/`system_success_rate`/`avg_turnaround_time`/`total_cost` off `report.system` - `bottleneck_agent` rode along in the same response and was discarded, same shape of gap as checkpoints 45-50.

### ✅ Fix

- **`performance.py`: `get_system_metrics()`** now groups `agents` by `department` and picks the department with the highest *mean* `avg_duration_hours` as `bottleneck_department` - the same "slowest wins" rule `bottleneck_agent` already applied one level down. This can't go through `get_department_metrics()`/`DepartmentMetrics.compute_from_agents()`, because `DepartmentMetrics` never tracked turnaround at all (only `avg_quality`/`avg_cost_per_task`/`success_rate`); the grouping happens directly off `agents` instead. Verified the mean (not just carrying over whichever department happens to own the single slowest agent) with two agents in one department (1h, 11h → mean 6h) against one agent in another (5h): `bottleneck_department` picks the 6h-mean department even though the single slowest agent overall sits in it either way, and a second case makes the two diverge - confirmed both directions live.
- **`performance.py`: `generate_report()`** now prints `Bottleneck Agent: <name> (<Xh> avg)` and `Bottleneck Department: <dept> (<Xh> avg)` in the System Overview section, guarded on presence the same way Top Performers below it already is - absence means no agent has completed a task yet, not a genuine "no bottleneck". The agent line looks up the agent's display name and its own `avg_duration_hours` from `self.agent_metrics`; the department line recomputes the mean over that department's agents for the same real number `get_system_metrics()` used to pick it, rather than printing the name with no backing number.
- **`static/dashboard.html`**: a new `#perf-bottleneck` line in the Performance panel reads `sys.bottleneck_agent`/`sys.bottleneck_department` off the same `/api/report` response `loadReport()` already fetches - no new endpoint. Renders nothing (not "Bottleneck: null") until `bottleneck_agent` is set, matching the same absence-means-never-computed convention as the stat tiles and Top Performers list next to it. Shows the raw agent_id (e.g. `eng_lead`) rather than a display name - the JSON payload has no per-agent name lookup outside the top-5-by-quality list, and adding one would mean a new endpoint or field this checkpoint doesn't need. `escapeHtml()` covers both values like every other dynamic string on this page.

### 🧪 Validation

New `tests/test_performance_bottleneck_department.py` (5 tests, same isolated-`data/test_*.json` pattern as `test_performance_zero_average_crash.py`): pins `bottleneck_department` actually computing (not staying `None`) with real data, that it uses the department *mean* rather than just carrying over the single slowest agent's department (the two-agents-in-one-department case above), that it stays `None` with no data at all, and that `generate_report()` prints both fields with their real backing numbers when data exists and omits both lines entirely when it doesn't.

Extended `tests/test_web_server.py` (14 test functions now, one new): `test_report_payload_carries_bottleneck_fields_the_dashboard_now_reads` submits real tasks across two departments, confirms `/api/report`'s `system.bottleneck_agent`/`system.bottleneck_department` are both non-null (not asserting *which* one wins, since `analytics` is a module-level singleton accumulating across every test in the file and every pass of the idempotency loop, same caveat `test_report_payload_has_the_shape_the_dashboard_reads` already documents), and pins the new `#perf-bottleneck` container and `sys.bottleneck_agent`/`sys.bottleneck_department` read sites in the served HTML.

Full 51-file suite run twice back-to-back with zero failures; `python3 -m py_compile` clean across every tracked `.py` file; `node --check` clean on the extracted `<script>` body. Tracked seed files restored and generated ones removed after every run, per convention.

### ⚠️ Not a behavior change

Nothing about task execution, budgets, workflows, or delegation changed. `/api/report`'s response shape is unchanged - `bottleneck_agent` and `bottleneck_department` were already present in every `system` object (as `null` for the latter); this only computes a real value for one and adds two read sites for data that already reached its consumers' hands.

### 🚧 Deliberately NOT addressed, and why

- **The `$0.00001/token` rate and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders** - unchanged, still open policy questions for the owner, per checkpoints 42-50.
- **Ties between departments break toward whichever department a `dict` (insertion order, i.e. first-encountered-in-`agents`) puts first**, the same tie-break `bottleneck_agent`'s own `max()` already used - not a new behavior, just inherited from the existing pattern. Not worth a deterministic secondary sort key (e.g. alphabetical) without a concrete case where the current behavior caused confusion.
- **No dashboard lookup from `bottleneck_agent`'s raw ID to a display name.** `report.top_performers` already gives the dashboard a name-lookup path for the top 5 agents by quality, but the bottleneck agent may not be one of them; building a full agent-name index into the payload for this one label is a bigger change than today's scope, and the raw ID (e.g. `eng_lead`) is still legible.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open.
- **`report.resources`' org-wide budget/capacity rollup remains dashboard-invisible**, though the per-department view already conveys the same signal - unchanged from checkpoint 50, still lower priority than the two policy questions above.
- **No further dead or under-routed field is known right now.** The next session should either get an owner decision on one of the two policy questions above, or find a new gap the same way checkpoints 45-51 did: run the live system and look for a place a real computed value gets dropped, misrouted, or shown to only one of several consumers.

---

# Daily Progress Report - September 23, 2026

## 📈 CHECKPOINT 50: THE DASHBOARD SHOWS THE SYSTEM PERFORMANCE REPORT IT ALREADY FETCHES

**Session opened with the same housekeeping check as the last several checkpoints**: `git fetch origin main` showed the local `main` branch pointer already at `origin/main` (`c957bdb`, checkpoint 49's own commit) with a clean working tree - no detached `HEAD`, no reset needed. Full 26-file suite run before touching anything: zero failures.

**Closes the item checkpoint 49's own Next Steps described but didn't name**: "the next session should ... find a new gap the same way checkpoints 45-49 did: run the live system and look for a place a real computed value gets dropped, misrouted, or shown to only one of several consumers." The two standing policy questions (a real per-provider token-cost rate, and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders) are explicit decisions for the owner and were left untouched again, per checkpoints 42-49 - this session runs unattended, so there was no one to make either call.

### 🐛 Proven live before touching anything

`web_server.build_report_payload()` (the function behind `GET /api/report`) has computed and shipped `system` (`PerformanceAnalytics.get_system_metrics()` - avg quality, success rate, avg turnaround, total cost, cumulative across every run per this project's own accumulate-across-runs convention) and `top_performers` (`get_top_performers("quality", 5)`) since the report endpoint was added. `main_v2.show_report()` prints both as the CLI's "System Overview" and "Top Performers" sections. `static/dashboard.html`'s `loadReport()`, however, only ever destructured `report.recommendations` and `report.capacity_recommendations` - the other two keys reached the browser in every `/api/report` response and were then discarded, unread by any line of frontend code. Confirmed with a real submit-and-process cycle against an isolated server before writing any fix:

```
report top-level keys: ['capacity_recommendations', 'recommendations', 'resources', 'system', 'top_performers']
system: {'total_tasks': 18, 'total_cost': 2190.0036600000003, 'avg_quality': 4.17,
         'avg_turnaround_time': 2.71, 'system_success_rate': 0.939, 'bottleneck_agent': 'research_lead', ...}
top_performers: [{'name': 'Engineering Lead', 'value': 4.62}, {'name': 'Design Lead', 'value': 4.3}, ...]
```

Same shape of gap as checkpoints 45-49: real, non-trivial numbers computed correctly and routed to only one of the two consumers that could show them - the CLI, never the dashboard.

### ✅ Fix

- **`static/dashboard.html`**: a new "Performance" panel renders `report.system` as four stat tiles (Avg Quality, Success Rate, Avg Turnaround, Total Cost - the same headline numbers `show_report()`'s "System Overview" prints) and `report.top_performers` as a ranked list, both inside `loadReport()` alongside the existing recommendations fetch (same `/api/report` call, no new endpoint or request).
- **Absence-means-never-computed, same convention as the Result column and task detail view**: `get_system_metrics()` returns an all-zero `SystemMetrics()` (not a crash) before any agent has completed a task, which would render as a misleading "0.0/5.0 quality, 0% success" if shown at face value. Guarded on `sys.total_tasks > 0` instead: the stat tiles render only once at least one agent has a real recorded task, otherwise an explicit `"No completed tasks with recorded metrics yet."` Same treatment for `top_performers` (`"No agent performance data yet."` when the list is empty). Verified live both ways: a fresh instance with no completed tasks shows both empty states with no JS errors; three processed tasks across three departments populate both correctly.
- **Total Cost uses the CLI's own `,.2f` precision, not the dashboard's existing `money()` helper.** `money()` rounds to whole dollars - built for the much larger per-department budget allocations already shown in the Departments panel - and would silently round a genuine fractional-cent total (routine for a handful of mock-provider tasks) down to the same `"$0"` a truly zero cost shows. Matching `show_report()`'s own `${total_cost:,.2f}` keeps the dashboard and the CLI printing the same number the same way, rather than inventing a third format.
- **Agent names go through `escapeHtml()`** like every other dynamic value on this page since checkpoint 47's XSS fix - `top_performers[].name` comes from `AgentMetrics.name`, not literal config, so it gets the same treatment as `t.description` and everything in the task detail view rather than an unescaped exception.

### 🧪 Validation

Extended `tests/test_web_server.py` (13 test functions now, one new): `test_dashboard_html_wires_up_the_performance_panel` pins the two new containers (`#perf-stat-row`, `#perf-top-list`), the four `sys.*` fields `loadReport()` reads, `report.top_performers`, `escapeHtml(p.name)`, and both empty-state strings - so a future edit can't silently stop reading `report.system`/`report.top_performers` the way this checkpoint's predecessor never started. The existing `test_report_payload_has_the_shape_the_dashboard_reads` (test 8) already covered the server-side shape; this checkpoint's addition is the frontend-wiring half of that same contract, same split as checkpoint 47/48's own detail-view and Result-column tests.

Full 27-file suite run twice back-to-back with zero failures; `python3 -m py_compile` clean across every tracked `.py` file; `node --check` clean on the extracted `<script>` body. Verified live end-to-end with the real server and the pre-installed Chromium (via a locally-installed `playwright`, used only as ad hoc QA this session and removed afterward - **not** added as a project dependency, same as checkpoints 47-49): ran two isolated server instances - one with three processed tasks across engineering/design/finance, one completely fresh - and drove both with the actual page. The populated instance showed real stat tiles (`4.0/5.0` quality, `100%` success, `1.0h` turnaround, `$0.00` cost - the mock provider's per-task cost is sub-cent for a handful of tasks, same rounding the CLI's own `.2f` would show) and a three-row Top Performers list (`Engineering Manager — 4.0/5.0`, etc.); the fresh instance showed both empty-state messages and zero console/page errors. Screenshots taken and inspected, not just DOM text asserted. Tracked seed files restored and generated ones removed after every run, per convention.

### ⚠️ Not a behavior change

Nothing about task execution, budgets, workflows, or the CLI changed. `/api/report`'s response shape is unchanged - `system` and `top_performers` were already present in every response; this only adds frontend code that finally reads them. The existing Recommendations panel and everything above it on the page render identically to before.

### 🚧 Deliberately NOT addressed, and why

- **The `$0.00001/token` rate and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders** - unchanged, still open policy questions for the owner, per checkpoints 42-49.
- **`report.resources` (org-wide budget totals and capacity utilization) and `report.system.bottleneck_agent`/`bottleneck_department` still aren't rendered anywhere in the dashboard.** Deliberately left out of this checkpoint's scope: the per-department budget and capacity bars already in the Departments panel convey the same over/under-utilization signal `resources.capacity_recommendations` and `over_budget_departments` would add at the org level (and both already drive the Recommendations panel's text), and `bottleneck_department` is a dead field - nothing in `performance.py` ever sets it, `get_system_metrics()` only ever assigns `bottleneck_agent`. That's a genuine tautology worth naming here rather than wiring a `None` into the UI: fixing it (deciding what "department bottleneck" should even mean and computing it) is a `performance.py` change, not a dashboard-wiring one, and is a separate task from today's.
- **No new HTTP endpoint.** `report.system`/`report.top_performers` were already in the one response `loadReport()` fetches every 8 seconds; reading two more keys off an object already in hand needed no new request.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open.
- **`bottleneck_department` is a dead field** - `SystemMetrics` declares it and `get_system_metrics()` never sets it, so it's always `None`. Either compute it for real (the department whose agents have the worst average turnaround/success, mirroring how `bottleneck_agent` is picked) or remove the field - left for whoever next has a concrete reason to touch `performance.py`'s bottleneck logic.
- **`report.resources`' org-wide budget/capacity rollup remains dashboard-invisible**, though the per-department view already conveys the same signal - lower priority than the above, noted for completeness rather than as a recommended next task.

---

# Daily Progress Report - September 22, 2026

## ⇅ CHECKPOINT 49: THE TASKS TABLE IS SORTABLE BY STATUS, DEPARTMENT, AND RESULT

**Session opened with the same housekeeping check as the last several checkpoints**: `git fetch origin main` first showed `origin/main` already at the local `main` pointer's commit, so no reset was needed. Full 48-file suite run before touching anything: zero failures.

**Closes the third of checkpoint 48's own three Next Steps**, the one item on that list that wasn't a policy question for the owner: "A sortable Tasks table (by status, department, or the new Result column) - no such feature exists yet." The other two (a real per-provider token-cost rate, and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders) are unchanged, still open, per checkpoints 42-48.

### 🐛 Confirmed before touching anything

The Tasks table (`static/dashboard.html`'s `loadTasks()`) has never supported sorting - `tasks.slice().reverse()` was the only ordering it ever produced, always newest-submitted-first, with no way to group by status, compare departments, or find the highest/lowest quality-score task without scanning the whole list by eye. Checkpoint 48 gave the table a Result column with real data (`quality_score`/`token_cost`); this was that data with nothing to sort it by.

### ✅ Fix

- **`static/dashboard.html`**: the Status, Dept, and Result column headers are now clickable. `sortableHeader(label, key)` renders each as a `<th class="sortable" data-sort-key="...">` with a `▲`/`▼` arrow when it's the active sort key; a click handler on `th.sortable` toggles direction on the same key or resets to ascending on a new one, then re-renders. `sortTasks(tasks)` does the actual ordering: `status` and `department` sort alphabetically off the raw string; `quality_score` (what the Result column's badge renders) sorts numerically. With no sort key set (the initial state, and the only state before this checkpoint), it falls back to the original `tasks.slice().reverse()` - the default view is unchanged.
- **Missing values sort last, in both directions.** A queued or escalated task has no `quality_score` - checkpoint 48's own convention is absence-means-never-computed, not a zero. Sorting by Result ascending *or* descending puts every task with a real score before every task without one; a `—` is never treated as lower or higher than a real number. Verified live: with one completed task (score 4) and one escalated task (no score), both sort directions put the scored task first.
- Ties keep their original relative order (a stable sort via an index tie-break), so sorting by department when two tasks share one doesn't reshuffle them arbitrarily on every click.

### 🧪 Validation

Extended `tests/test_web_server.py`: the existing HTML-wiring test now pins the three `sortableHeader(...)` call sites, `sortTasks`, and the `th.sortable` click wiring, so a future edit can't silently drop sorting the way the header markup changed under this very fix (the old literal `<th>Result</th>` assertion is gone, since that header is no longer a plain string). One new test (`test_dashboard_tasks_table_sorts_by_status_department_and_result`, 12 total in the file) submits tasks that land in genuinely different departments with genuinely different statuses (one completed, one escalated) and confirms `/api/tasks` gives the frontend real, distinguishable values to sort over - not three rows that happen to already look alike. The frontend sort logic itself stays covered the way checkpoint 47 established (static string assertions, not a headless-browser test in the suite - see below).

Full 49-file suite run twice back-to-back with zero failures; `python3 -m py_compile` clean across every tracked `.py` file; `node --check` clean on the extracted `<script>` body. Verified live end-to-end with the real server and the pre-installed Chromium (via a locally-installed `playwright`, used only as ad hoc QA this session and removed afterward - **not** added as a project dependency, same as checkpoints 47/48): submitted three tasks across three departments (one escalated), processed the queue, and drove the actual page - default order is newest-first (0003, 0002, 0001); clicking Status sorts `completed` before `escalated` with a `▲` arrow appearing; clicking Status again reverses it with `▼`; clicking Dept sorts `engineering` < `marketing` < `support`; clicking Result puts both real scores before the escalated task's `—`. Screenshot taken and inspected, not just DOM text asserted. Tracked seed files restored and generated ones removed after every run, per convention.

### ⚠️ Not a behavior change

Nothing about task execution, budgets, or the CLI changed. The Tasks table's default (unsorted) view renders identically to before - same newest-first order, same rows, same columns. This only adds an opt-in interaction on top of data (`status`, `department`, `quality_score`) that already reached the browser.

### 🚧 Deliberately NOT addressed, and why

- **The `$0.00001/token` rate and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders** - unchanged, still open policy questions for the owner, per checkpoints 42-48.
- **No sort on ID, Description, or Est. hours.** The Next Steps that named this feature specifically called out status, department, and Result; ID is already the default order's basis (reversed), Description is free text with no natural sort a viewer asked for, and Est. hours wasn't part of the request. Adding sort to every column without a concrete reason would be scope creep on what checkpoint 48 actually asked for.
- **No persistence of the chosen sort across a page reload or the 8-second auto-refresh.** `refreshAll()`'s poll re-renders through the same `sortTasks()` path, so an active sort survives every auto-refresh while the tab stays open - it only resets on a hard page reload, which is consistent with the rest of the dashboard's state (e.g. the open task-detail panel also doesn't survive a reload). Left as-is; no one has asked for cross-reload persistence.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open.
- **No further open item from checkpoint 48's own Next Steps remains** - both of the above are the same standing policy questions carried since checkpoint 42; today's session closed the one concrete engineering task on that list. The next session should either get an owner decision on one of the two policy questions above, or find a new gap the same way checkpoints 45-49 did: run the live system and look for a place a real computed value gets dropped, misrouted, or shown to only one of several consumers.

---

# Daily Progress Report - September 21, 2026

## 🏷️ CHECKPOINT 48: THE TASKS TABLE SHOWS A QUALITY/COST BADGE WITHOUT A CLICK-THROUGH

**Session opened with the same housekeeping check as the last several checkpoints**: this container's checkout started with `HEAD` detached five commits ahead of the local `main` branch pointer, at the same commit `origin/main` was already at once fetched. `git fetch origin main` first (not `git checkout -B main origin/main` first - checkpoint 45's own lesson) confirmed that, so `git checkout main && git reset --hard origin/main` landed cleanly on the fetched commit. No data at risk, no push needed for that step.

**Picks up the third of checkpoint 47's own three Next Steps**: "The dashboard's Tasks table itself could show a compact signal (e.g. a small cost/quality badge) per row, now that the detail view proves the data's there." The other two (a real per-provider token-cost rate, and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders) are explicit policy questions for the owner and were left untouched again, same as every checkpoint since 42.

### 🐛 Proven live before touching anything

`web_server._task_summary()` (the function behind `GET /api/tasks`, the endpoint the Tasks table actually renders from) strips the entire `result` object from every task, including `quality_score` and `token_cost` - both of which checkpoint 46 already made `DepartmentHeadAgent.run()` compute and `TaskExecutor.execute()` stop discarding. Confirmed with a real submit-and-process cycle against an isolated executor before writing any fix:

```
list summary keys: ['completed_at', 'created_at', 'department', 'description', 'estimated_hours', 'id', 'status']
quality_score in summary: False
token_cost in summary: False

full result had quality_score: 4.0
full result had token_cost: 0.0012000000000000001
```

Same shape of gap as checkpoints 45-47 - real numbers computed correctly and then either discarded or routed to only one of several consumers. This one is one layer further still: the *detail* endpoint (`/api/tasks/<id>`) has carried these fields since checkpoint 47, but the *list* endpoint the table actually scans never did, so seeing whether any task was cheap/expensive or low/high quality required opening every row one at a time.

### ✅ Fix

- **`web_server.py`: `_task_summary()`** now pulls `quality_score` and `token_cost` out of `result` and up to the top level of the list-view dict, guarded the same truthy way `dashboard.html`'s own detail view already checks them (`if result.get("quality_score")`), while still excluding the full `result` object - a queued or escalated-before-execution task gets neither key, not a zeroed placeholder, matching checkpoint 46/47's own absence-means-never-computed convention.
- **`static/dashboard.html`**: the Tasks table gained a `Result` column. `renderTaskDetail`'s sibling in `loadTasks()` renders `★<quality_score> · <token_cost as $0.00000>` when `t.quality_score` is present, or `—` when it isn't (queued, or escalated before execution). Both values are server-computed numbers (never free text), so - unlike `t.description` and everything in the detail view - they don't need `escapeHtml()`; nothing here is a new place user-submitted text reaches `innerHTML`.

### 🧪 Validation

Extended `tests/test_web_server.py` rather than adding a new file, since this is a direct continuation of the same data-contract tests checkpoint 47 wrote (now 11 test functions total, same count - the additions are new assertions inside three existing tests, not new tests): the completed-task detail test now also asserts `GET /api/tasks` carries the same `quality_score`/`token_cost` values as the full result; the escalated-task test now also asserts neither key appears in the list view; the HTML-wiring test now pins `resultBadge`, `t.quality_score`, `t.token_cost`, and the `<th>Result</th>` header string, so a future edit can't silently drop the column. Full 47-file suite run twice back-to-back with zero failures; `python3 -m py_compile` clean across every tracked `.py` file; `node --check` clean on the extracted `<script>` body. Verified live end-to-end with the real server and the pre-installed Chromium (via a locally-installed `playwright`, used only as an ad hoc QA tool this session and removed afterward - **not** added as a project dependency): submitted and processed one task, submitted a second and left it queued, and confirmed in a real rendered page that row 0001 (completed) shows `★4 · $0.00120` in the new Result column and row 0002 (queued) shows `—` - screenshot taken and inspected, not just DOM text asserted. Tracked seed files restored and generated ones removed after every run, per convention.

### ⚠️ Not a behavior change

Nothing about task execution, budgets, or the CLI changed this session. `GET /api/tasks/<id>` (the detail endpoint) is untouched - this only adds two already-computed scalars to the list endpoint's existing dict. `main_v2.py`'s own CLI output is unaffected; this is dashboard-only, like checkpoint 47.

### 🚧 Deliberately NOT addressed, and why

- **The `$0.00001/token` rate and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders** - unchanged, still open policy questions for the owner, per checkpoints 42-47.
- **No color-coding or sorting on the new Result column.** The Tasks table isn't sortable at all today (it's always newest-first); giving one column special sort/color treatment without a broader sortable-table pass would be an inconsistent one-off. Left for whoever next has a concrete reason to make the table sortable in general.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open.
- **A sortable Tasks table** (by status, department, or the new Result column) - no such feature exists yet; today's change just gives sorting-by-quality/cost something real to sort on, once someone prioritizes it.

---

# Daily Progress Report - September 20, 2026

## 🖥️ CHECKPOINT 47: THE DASHBOARD FINALLY SHOWS WHAT CHECKPOINT 46 STOPPED DISCARDING

**Session opened with the same housekeeping check as the last several checkpoints**: this container's checkout started with `HEAD` detached five commits ahead of the local `main` branch pointer. `git fetch origin main` first showed `origin/main` already at that same commit (`064dcf4`), so `git checkout main && git merge --ff-only origin/main` fast-forwarded cleanly. No data at risk, no push needed for that step. Full 46-file suite run before touching anything: zero failures.

**Closes the third of checkpoint 46's own three Next Steps**: "`web_server.py`'s dashboard could surface the same newly-visible per-task fields `show_task()` now does." The other two (a real per-provider token-cost rate, and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders) are explicit policy questions for the owner and were left untouched again.

### 🐛 Proven live before touching anything

Checkpoint 46 made `TaskExecutor.execute()` return `tokens_used`, `token_cost`, `quality_score`, `llm_provider`, `used_tools`/`tool_calls`, and `execution_steps`, and made `main_v2.show_task()` print them. `web_server.py`'s `/api/tasks/<id>` route already returns a task's full record unfiltered - so the data was already reaching the HTTP layer - but `static/dashboard.html` never called that endpoint at all. Confirmed with a real submit-and-process cycle against the live server before writing any frontend code:

```
result keys: ['agent_id', 'analysis', 'approved', 'department', 'details',
              'execution_steps', 'llm_provider', 'metrics', 'quality_score',
              'staff_contributions', 'staff_count', 'status', 'summary',
              'token_budget_note', 'token_cost', 'token_cost_charged',
              'tokens_used', 'tool_calls', 'tool_calls_failed', 'used_tools']
```

Every one of those fields was one HTTP request away and zero of them appeared anywhere in the page - the task table rendered only `id`/`status`/`department`/`description`/`estimated_hours`, the five fields `_task_summary()` deliberately leaves in the list view. The same shape of gap as checkpoint 46 itself (real data computed and then never routed to where it's read), one layer further from the fix - the API instead of the Python return value.

### ✅ Fix

- **`static/dashboard.html`**: task rows in the Tasks panel are now clickable and open a detail panel (`#task-detail`) that fetches `GET /api/tasks/<id>` and renders `renderTaskDetail()`, mirroring `main_v2.show_task()`'s own field list and its `.get()` guards field-for-field: LLM provider, tokens used with dollar cost (and a visible `[NOT CHARGED: ...]` flag when `token_cost_charged` is `false`, matching `show_task()`'s own honesty about a refused charge), quality score, tool call counts, delegation chain/decline, and staff contributions. A result with none of these (escalated-before-execution) shows only summary/analysis, same as the CLI - absence means "never computed," not a zeroed placeholder.
- The currently-open detail panel refreshes on every `refreshAll()` (the 8s poll, and after Submit/Process), so watching a task's row and then hitting "Process Queue" updates the open panel in place instead of going stale.
- **Fixed a stored-XSS hole while in this code**: the pre-existing task list row already interpolated `t.description` (user-submitted, free text) directly into `innerHTML` with no escaping. Adding the detail view meant interpolating several more fields sourced from task/result data (`analysis`, `execution_steps[].contribution`, delegation info) the same way would have - so added a small `escapeHtml()` helper and ran every dynamic value in both the list row and the new detail view through it, not just the newly-added ones. Confirmed live: submitting a task with `Fix <b>the</b> login button not responding` renders literal `Fix <b>the</b> login button not responding` text in both the table and the detail panel, not a bolded "the".

### 🧪 Validation

Verified live end-to-end with the real server and the pre-installed Chromium (via a locally-installed `playwright`, used only as an ad hoc QA tool in this session - **not** added as a project dependency, nothing in the repo imports it): started `web_server.run()` in an isolated temp cwd, submitted a task with an HTML-bearing description, processed the queue, clicked its row, and confirmed the detail panel rendered LLM Provider/Tokens Used/Quality Score/Tool Calls/Staff Contributions with real (non-placeholder) values, and that the injected `<b>` tag rendered as literal text, not markup. Repeated for an escalated task (the sales-negotiation/support-department case from checkpoint 38's own test) and confirmed the detail panel shows only Status/Department/Description/Created/Summary/Analysis - none of the execution-only fields render for it, matching the guard logic exactly. Screenshots taken and inspected, not just DOM text asserted.

`tests/test_web_server.py` (3 new cases, `test_web_server.py` renumbered to 11 total): a completed task's `/api/tasks/<id>` carries genuine non-zero `tokens_used`/`token_cost`/`quality_score`, `llm_provider == "mock"`, and non-empty `execution_steps`, while `/api/tasks` (the list endpoint) still excludes `result` entirely; an escalated task's `/api/tasks/<id>` result has none of `llm_provider`/`tokens_used`/`quality_score`/`used_tools` as keys at all (not zeroed); and a static pin on `dashboard.html`'s served HTML that every dynamic interpolation this checkpoint touches or added goes through `escapeHtml()`, plus an explicit assertion that the old unescaped `${t.description}` pattern is gone - so a future edit can't silently reintroduce the XSS hole without failing this test. Full 47-file suite (this file included) run twice back-to-back with zero failures; `python3 -m py_compile` clean across every tracked `.py` file (`dashboard.html` isn't Python and was instead checked with `node --check` on its extracted `<script>` body). Tracked seed files restored and generated ones removed after every run, per convention.

### ⚠️ Not a behavior change

Nothing about task execution, budgets, or the CLI changed this session - this is a read-only frontend addition on top of an endpoint (`/api/tasks/<id>`) that already existed and was already covered by `test_unknown_routes_and_missing_tasks_are_404_not_500`. The XSS fix does change what the *existing* task list row renders for a description containing HTML - previously-submitted descriptions with `<`/`>`/`&` in them will now display as literal text instead of being interpreted as markup, which is the correct behavior, not a regression.

### 🚧 Deliberately NOT addressed, and why

- **The `$0.00001/token` rate and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholders** - unchanged, still open policy questions for the owner, per checkpoints 45/46.
- **No headless-browser test was added to the suite.** `playwright` was installed ad hoc in this session's environment for manual QA only (screenshots, click-through) and is not a project dependency - adding real browser automation to the test suite would be a first third-party dependency, which this project's "standard library only, everywhere" constraint reserves for an explicit decision from the owner, not something to slip in via a test file. The HTML/JS wiring is instead pinned with static string assertions against the served page, matching how `test_root_serves_the_dashboard_html` already tests this file.
- **The detail view doesn't auto-scroll into view or close automatically when its task disappears from the list** (e.g. a future "delete task" feature) - no such feature exists yet, so there's nothing to handle.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open.
- **The dashboard's Tasks table itself could show a compact signal (e.g. a small cost/quality badge) per row**, now that the detail view proves the data's there - left for whoever next has a concrete reason to prioritize the list view over the click-through detail this checkpoint added.

---

# Daily Progress Report - September 19, 2026

## 📤 CHECKPOINT 46: `TaskExecutor.execute()` STOPS DISCARDING THE PER-TASK FIELDS IT ALREADY HAS

**Session opened with the housekeeping check that's now standard**: this container's checkout started with `HEAD` detached four commits ahead of the local `main` branch pointer. `git fetch origin main` first (not `git checkout -B main origin/main` first - checkpoint 45's own lesson) showed `origin/main` already at that same commit, so `git checkout main && git merge --ff-only origin/main` fast-forwarded cleanly. No data at risk, no push needed.

**Closes the first of checkpoint 45's own two "Next Steps"**: "`TaskExecutor.execute()`'s result shape still drops `tokens_used`/`token_cost`/`quality_score`/etc." Checkpoint 45's own commit had already forced three existing tests to work around this exact gap by reading the token charge back from the budget manager's `expense_log` instead of the executor's return value, with a comment in each explaining why - that comment is what pointed at this checkpoint's task. The rate-table and placeholder-value items in that same Next Steps list are left alone; both are explicit policy questions for the owner, not code gaps.

### 🐛 Proven live before touching anything

`DepartmentHeadAgent.run()` (via `_run_locked()`) already computes and returns `tokens_used`, `token_cost`, `token_cost_charged`, `token_budget_note`, `quality_score`, `used_tools`, `tool_calls`, `tool_calls_failed`, `llm_provider`, and `metrics` - and, on a delegated task, `delegation_chain`/`delegated_from`/`delegation_reasoning` or `delegation_declined`/`intended_delegate`. `TaskExecutor.execute()` never returned any of it; it built a fresh dict from eight hand-picked keys (`department`, `analysis`, `status`, `approved`, `staff_count`, `execution_steps`, `summary`, `details`) and threw the rest away. Confirmed with a real run against an isolated executor before writing the fix:

```
result.keys() == {'department', 'analysis', 'status', 'approved',
                   'staff_count', 'execution_steps', 'summary', 'details'}
'tokens_used' in result -> False
'quality_score' in result -> False
'llm_provider' in result -> False
```

Every task's real cost, quality signal, and tool usage was computed correctly one call down the stack and then discarded before it ever reached `tasks.json`, `main_v2.show_task()`, or any future caller - the same shape of defect as checkpoint 45's own token-cost bug (a real number computed and then dropped instead of routed), just one layer further from where it's spent.

### ✅ Fix

- **`task_executor_v2.py`: `TaskExecutor.execute()`** now spreads the agent's raw result (`**result`) into the dict it returns, then layers its own derived/normalized keys (`department`, `analysis`, `status`, `approved`, `staff_count`, `execution_steps`, `summary`, `details`) on top. This was deliberately chosen over adding the newly-named fields one at a time to the hand-picked list: naming fields individually is exactly the pattern that silently dropped them the first time, and would silently drop the next new field `DepartmentHeadAgent.run()` grows too. Spreading first means every current and future field survives unless this method explicitly overrides it.
- An escalated-before-execution result (decision-engine escalation or budget denial, both of which return before the LLM call ever runs) still has none of the execution-only fields - they were never computed, so there's nothing to pass through. `.get()` everywhere downstream, not indexing, is what makes that safe.
- **`main_v2.py`: `show_task()`** now actually prints what's newly visible - LLM provider, tokens used and their dollar cost (flagging it plainly when the token charge itself was refused), quality score, tool call counts, and delegation chain/decline info when present - all guarded with `.get()` for the escalated-before-execution case above. A field nothing reads is worth exactly as much as a field that never arrived; this is the "real consumer" checkpoint 45's own Next Steps said this fix was waiting on.

### 🧪 Validation

`tests/test_executor_result_fields.py` (new, 4 cases): a completed task's `execute()` result carries real (non-placeholder) values for every field named above, cross-checked against the budget manager's own `expense_log` for `token_cost` specifically; an escalated-before-execution result has no `tokens_used`/`quality_score` keys at all rather than zeroed-out ones, proving `.get()` call sites don't need a fallback that pretends a number exists; `execute_parallel()` gives each task its own fields without cross-contamination between an affordable and an unaffordable task in the same batch; the CLI's `show_task()` now prints `LLM Provider:` and `Tokens Used:` lines that did not exist before this session touched it. Three existing tests (`test_department_head_isolation.py`, `test_concurrent_same_department.py`, `test_executor_hours_threading.py`) had comments stating the old gap as settled fact ("doesn't pass token_cost through") - corrected in place to describe the current, still-valid reason for reading `expense_log` directly (convenience when summing across several tasks or confirming isolation), not a missing field. Full 46-file suite run twice back-to-back with zero failures; `python3 -m py_compile` clean across every tracked `.py` file. Confirmed live via the real CLI in an isolated temp directory (`submit` -> `process` -> `show`): `show_task` printed `LLM Provider: mock`, `Tokens Used: 122 ($0.00122)`, `Quality Score: 4.0`, `Tool Calls: 1 (0 failed)` for a task that previously showed only a summary and a truncated analysis string. Tracked seed files restored and generated ones removed after every run and after the manual walkthrough, per convention.

### ⚠️ Behavior change, not just a reporting change

`tasks.json`'s per-task `result` object now carries several new keys for every task that reaches `DepartmentHeadAgent.run()`'s execution path (completed or iteration-exhausted-escalated). Nothing that previously read `result` breaks - every existing call site uses `.get()` on named keys, none iterates or asserts the key set - but any code serializing or diffing `tasks.json` wholesale will see a larger per-task record than before. `show_task()`'s printed output is also longer for any task that made a real LLM call, which is the point of this checkpoint, not a side effect of it.

### 🚧 Deliberately NOT addressed, and why

- **The `$0.00001/token` rate and the `product_head`/`finance_head`/`ceo`/`tech_lead`/`product_coordinator` placeholder questions** - unchanged, still open policy calls for the owner, per checkpoint 45's own Next Steps.
- **`show_report()` (org-wide analytics) was not touched.** It already reads real per-task numbers through `performance.py`'s `analytics.record_task()`, which `_run_locked()` has always called correctly - this checkpoint's gap was specifically `execute()`'s own return value, a different, narrower path (`tasks.json`/`show_task`) than the one `show_report()` uses. Nothing about org-wide reporting was ever wrong here.
- **`web_server.py`'s dashboard was not updated to surface these fields.** It reads `tasks.json` the same way `main_v2.py` does, so the data is already there for it, but wiring a second consumer wasn't part of closing this specific Next Step and would have doubled this session's surface area for no additional proof of the fix.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder - unchanged, still open.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open.
- **`web_server.py`'s dashboard could surface the same newly-visible per-task fields** `show_task()` now does, once there's a reason to prioritize the dashboard over the CLI specifically.

---

# Daily Progress Report - September 18, 2026

## 💰 CHECKPOINT 45: REAL TOKEN COST NOW REACHES THE ACTUAL BUDGET

**Session opened with the same housekeeping check checkpoints 43 and 44 each did**: this container's checkout started with `HEAD` detached three commits ahead of the local `main` branch pointer, because `git checkout -B main origin/main` was run once **before** fetching - it reset the branch to a stale cached `origin/main` (checkpoint 41's commit), silently reverting the working tree to before checkpoints 42-44 (the `product`/`finance` departments, `approve_step()`'s identity check) ever existed. Caught before committing anything by a missing `git fetch`, not by luck: always `git fetch origin main` before trusting a local `origin/main` ref, then `git checkout -B main origin/main` against the freshly-fetched ref - the cached one can be arbitrarily stale in a fresh container.

**Closes the follow-up named as an open "Next Step" in every checkpoint from 37 through 44**: "Real token cost is still invisible to budgets."

### 🐛 Proven live before touching anything

`_run_locked()` (`task_executor_v2.py`) charges the department budget for a task's *labor* cost - `estimated_hours * cost_per_hour` - via `budget_manager.request_expense()`/`approve_decision()`, and does so **before** the LLM call even runs. Only after the call returns does the method learn `tokens_used`, from which it computes `mock_cost = tokens_used * 0.00001` - and that number is fed into `agent_state.record_performance()` and `analytics.record_task()` (agent metrics, org-wide analytics), never into `self.budget_manager`. Confirmed with a real run against an isolated budget manager:

```
tokens_used: 124
real token cost (mock_cost): 0.00124
labor cost charged:          100.0
budget spent before -> after: 0.0 -> 100.0   (delta 100.0)
expected delta if tokens were billed: 100.00124
BUG CONFIRMED (token cost never reached budget): True
```

A department's budget tracked exactly the hours it staffed and nothing about what its agents' LLM calls actually cost - a real, if currently small, resource silently invisible to `budgets.py`'s entire point.

### ✅ Fix

- **`task_executor_v2.py`: `_run_locked()`** now charges a second, separate expense (`category="llm_tokens"`) against the same department budget once `mock_cost` is known, via `self.budget_manager.request_expense()`. Deliberately **not** folded into the existing labor charge and **not** used to gate anything: this is real, already-incurred cost (the LLM call already happened), not an estimate to approve or deny work against. Skipped when `mock_cost == 0` (no LLM, or a provider reporting no tokens) so a routine task doesn't log a `$0.00` expense record every time.
- Applies to **both** outcomes - a normal completion and an iteration-exhausted escalation - mirroring the labor charge's own "the attempt really happened, so the spend stands" accounting from checkpoints 27/28. An agent that ran out of iterations still spent real tokens getting there.
- **Failure is recorded, not silently dropped a second time.** If the token charge itself is refused (budget already exhausted by the labor charge), the task's `status`/`approved` are unaffected - the work already happened and can't be undone - but the result now carries `token_cost`, `token_cost_charged`, and `token_budget_note` (the refusal reason, or `None` on success), and a new `token_budget_check` event is emitted alongside the existing `budget_check` event. A report can no longer imply every dollar of a task's real cost landed in the ledger when it didn't.
- **`decide_on_task()`'s `DecisionContext.task_id`** is now threaded through to `_run_locked()` (previously computed and then discarded inside `decide_on_task()`'s own return dict) so the new expense record can reference the task it belongs to, matching every other `request_expense()` call site in this file.

### ⚠️ Behavior change, not just a reporting change

Every completed or escalated task that made a real (non-zero-token) LLM call now spends a few thousandths of a cent more against its department's budget than before, and `budgets.expense_log` gets a second entry per such task. Confirmed live via the CLI (`submit` + `process` + `report`): the execution trace now shows a `token_budget_check` event per task alongside `budget_check`, and `Budget Spent` in `report` includes the token line items. At the mock provider's `$0.00001/token` rate this is currently a rounding-error-sized change to the dollar totals - but it is the difference between a resource layer that tracks real spend and one that tracks a fiction that happened to look complete.

### 🧪 Validation

`tests/test_token_budget_charge.py` (new): a completed task charges exactly `tokens_used * 0.00001` as a distinct `llm_tokens` expense-log entry on top of the labor charge; an iteration-exhausted (escalated) run still charges its real token cost, unrefunded, same as the labor charge; a zero-token run (no LLM provider) logs no expense noise; a department with just enough budget for labor and none left for tokens gets a real, completed task with `token_cost_charged=False` and a non-`None` `token_budget_note`, and the failed charge is **not** silently applied. Six existing tests asserted `budget.spent` against labor-cost-only exact values and needed updating for the new (correct) total - `test_compensation.py`, `test_resource_gating.py`, `test_executor_hours_threading.py`, `test_department_head_isolation.py`, `test_concurrent_same_department.py` (now with a `1e-6` tolerance instead of exact equality - concurrent same-department tasks make their labor and token charges in whatever order threads acquire the shared lock in, and float addition isn't associative, so the correct total isn't always bit-identical to a fixed-order re-sum), and `test_concurrent_first_creation.py` (its `expense_log` length invariant is now 2 entries per completed task, not 1). `TaskExecutor.execute()`/`execute_parallel()` reshape `DepartmentHeadAgent.run()`'s result and don't pass `token_cost` through to callers, so three of the updated tests read the real charge back from the budget manager's own `expense_log` instead of the executor's return value - noted in each test's comments as a pre-existing gap in what `execute()` exposes, not something this checkpoint changed. Full 45-file suite (`test_token_budget_charge.py` included) run twice back-to-back with zero failures; `python3 -m py_compile` clean across every module; tracked seed files restored and `data/budgets.json`/`data/workflows.json` removed after every run, per convention.

### 🚧 Deliberately NOT addressed, and why

- **The `$0.00001/token` rate is still a hardcoded placeholder**, unchanged from when `mock_cost` was introduced - this checkpoint gives that number a real destination, it doesn't make the number itself more accurate. A real per-provider/per-model rate table is a policy question (whose pricing, updated how often) left for the owner.
- **`TaskExecutor.execute()`'s result shape still drops `tokens_used`/`token_cost`/`quality_score`/etc.**, a pre-existing gap (not introduced today) that forced three of this checkpoint's own test updates to read `budgets.expense_log` directly instead of the executor's return value. Worth a real pass on `execute()`'s public dict once there's a concrete consumer (dashboard, CLI `report`) that needs those fields per-task rather than only in aggregate.
- **`product_head`/`finance_head` placeholder values and the unreachable `ceo`/`tech_lead`/`product_coordinator` config entries** - unchanged from checkpoints 42-44, still open policy questions for the owner.

### 📝 Next Steps

- **A real per-provider token-cost rate**, replacing the hardcoded `$0.00001/token` placeholder now that it has somewhere real to go.
- **`TaskExecutor.execute()`'s result shape** - give it the per-task fields (`tokens_used`, `token_cost`, `quality_score`, `used_tools`) that `DepartmentHeadAgent.run()` already returns and it currently discards, once a real consumer needs them.
- **Placeholder values for `product_head`/`finance_head`** and the still-unreachable `ceo`/`tech_lead`/`product_coordinator` config entries - unchanged, still open.

---

# Daily Progress Report - September 17, 2026

## 🏦 CHECKPOINT 44: A REAL "FINANCE" DEPARTMENT - CLOSES CHECKPOINT 43'S OWN NEXT STEP

**Session opened with a housekeeping check, same as checkpoint 43's own opening**: this container's checkout started with `HEAD` detached one commit (`b709f87`, checkpoint 43's own commit) ahead of the local `main` branch pointer. Verified the commit itself was sound (`py_compile` clean across every module, full 44-file suite green) before moving `main` to it. `git fetch origin main` then showed `origin/main` already at that same commit - the push had, in fact, happened at the end of the prior session; only this container's cached `origin/main` ref and local branch pointer were stale. No `git push` was needed. Same lesson as yesterday: check before assuming stale local refs mean unpushed work, or the reverse.

**Today's actual work closes a Next Step checkpoint 43 named explicitly**: `create_feature_request_workflow()`'s `budget_approval` step (`workflows.py`) has always had `owner_department="finance"`, but `config.json`'s `"departments"` dict had no `"finance"` entry at all - the same class of gap checkpoint 42 found and fixed for `"product"`.

### 🐛 Defect proven live before writing the fix

Using the workflow step's own real description and department name, not a synthetic stand-in:

```
DepartmentManager.route_task("Approve budget allocation") -> "engineering"
DepartmentManager.get_agent_config("finance_head") -> None
DepartmentManager.get_monthly_budget("finance") -> 10000   (generic fallback, not a deliberate number)
DepartmentManager.route_task("Review the quarterly expense report and approve vendor invoice") -> "research"
```

Wrong on every count: the step's own description doesn't route to the department it's declared to belong to at all; `task_executor_v2.DepartmentHeadAgent.__init__` would build "finance"'s head from the generic fallback profile (`expertise_areas=["finance"]`, `skill_level=3`) instead of any real declared expertise, the same placeholder path checkpoint 42's own comment in `departments.py` names as disqualifying a department from ever exercising the skill-gap check or coverage-aware delegate ranking; and the department's seeded budget was an arbitrary fallback constant, not a chosen number - while `budget_department="engineering"` means the step's own `$15,000` spend was already being charged correctly, the *department itself* (used for routing, expertise, and capacity) was still fake.

### ✅ Fix

- **`config.json`**: new `"finance"` department entry (keywords `budget`/`expense`/`invoice`/`financial`/`finance`/`funding`/`spend`/`cost`, `staff: 3`, `monthly_budget: 20000`) and a matching `"finance_head"` agent profile (`ManagerAgent`, `expertise_areas: ["budget_planning", "financial_analysis", "cost_estimation"]`, `skill_level: 4`) - same shape as checkpoint 42's `product`/`product_head` pair.
- **`departments.py`**: three new `SKILL_KEYWORDS` entries mapping finance vocabulary (`budget`/`funding` -> `budget_planning`, `financial`/`finance` -> `financial_analysis`, `cost`/`expense`/`spend` -> `cost_estimation`) onto `finance_head`'s real expertise strings - the same restriction checkpoint 38's comment already states (only vocabulary that matches a real, declared `expertise_areas` gets a tag).
- Checked for the exact substring-collision trap checkpoint 42 found while adding `product` (`"requirements"` containing `"ui"`): none of finance's new keywords appear as raw substrings inside any other department's routing text for the step's own description, and none of the five original departments' routing changed.

### 🧪 Validation

`tests/test_finance_department.py` (new, 8 cases, modeled directly on `test_product_department.py`'s structure): the real `budget_approval` step's own description now routes to `"finance"` (test 1, reads the step straight out of `create_feature_request_workflow()` rather than retyping its text); no substring collisions against the other six departments' keyword lists (test 2); all six pre-existing departments still route correctly (test 3); `finance_head` has a real `config.json` profile with the configured `$20,000` budget, not the `$10,000` fallback (test 4); `infer_required_skills()` recognizes the new vocabulary (test 5); a real `finance_head` built from config executes matching work end-to-end through `decide_on_task()` (test 6); a synthetic skill-gap check fires correctly for finance vocabulary, both the matching and mismatched cases (test 7); `find_best_delegate()` can surface `finance_head` purely from its real `expertise_areas` (test 8). Full 45-file suite (`for f in tests/test_*.py; do python3 "$f"; done`) run twice back-to-back with zero failures; `python3 -m py_compile` clean across every module.

Confirmed end-to-end through the real CLI, not just tests: started a `feature_request` workflow instance and drove it through `intake` -> `design` (approved by `design_lead`) -> `estimation` -> `budget_approval`, which printed **"Finance team completed task in 0.00s"** - the step now genuinely executes through a real Finance department head instead of the generic placeholder stub. Tracked seed files restored and generated ones removed after every run and after the manual CLI walkthrough, per convention.

### 🚧 Deliberately NOT addressed, and why

- **Whether `finance_head`'s `skill_level`, `monthly_budget`, or `staff` count are the *right* numbers is a policy call left to the owner**, same as `product_head`'s placeholder values in checkpoint 42's own Next Steps (still open, unrelated to today's fix) - `20000`/`staff: 3`/`skill_level: 4` are reasonable defaults sized relative to the other five departments, not a researched budget figure.
- **`finance_head`'s `constraints` are left empty** (`[]`), matching `research_head`/`product_head`/`support_head` rather than adding a synthetic approval-amount constraint (like `sales_head`'s `needs_approval_over_50k`) that nothing asked for - inventing a threshold here would be exactly the kind of policy decision this project's conventions say to leave to the owner, not settle inside a routing fix.
- **`ceo`/`tech_lead`/`product_coordinator` still have no construction path through `TaskExecutor`** - unchanged from checkpoints 42-43, still its own design session.
- **Real token cost is still invisible to budgets** - unchanged.

### 📝 Next Steps

- **Give the owner a decision point on `finance_head`'s placeholder values** (budget, staff, skill level) and `product_head`'s (still unresolved from checkpoint 42) - both are the same kind of open policy question.
- **`ceo`/`tech_lead`/`product_coordinator` have no execution path** - unchanged, still worth its own design session.
- **Real token cost is still invisible to budgets** - unchanged.

---

# Daily Progress Report - September 16, 2026

## 🔐 CHECKPOINT 43: `approve_step()` NOW ACTUALLY CHECKS WHO IS APPROVING

**Session also closed a housekeeping gap found on startup**: checkpoint 42's commit (`74de321`, "Add a real sixth department") existed in git history but had never been merged into `main` or pushed - `HEAD` was detached one commit ahead of both. Verified the commit itself was sound (42-file suite green twice back-to-back, `py_compile` clean, matches its own commit message) before fast-forwarding `main` to it. `git push` then reported "Everything up-to-date" - the commit was already on `origin/main`; only the local branch pointer and working checkout were stale. No data was ever at risk, but it meant this session's `main` didn't reflect reality until checked.

**Today's actual defect, in `workflows.py`'s "approval chain" machinery** (Phase 2): every `WorkflowStep` can declare an `approval_role` ("the design lead must sign off on this", "the CEO must approve this spend") and `WorkflowEngine.approve_step()` is the only place that ever acts on an approval. Until today, that method took no approver argument at all:

```python
def approve_step(self, instance_id: str, step_id: str, approved: bool) -> bool:
```

### 🐛 Two defects proven live before touching anything

**1. No identity check whatsoever.** A step in the real `feature_request` template gated behind `approval_role="design_lead"` was approved by a call that offered no identity at all:

```
Next step: design, approval_role= design_lead
approve_step() with NO approver argument even offered: True
step_status: StepStatus.APPROVED
```

`approval_role` was pure display text - shown by `main_v2.py`'s CLI (`[needs approval: design_lead]`) and nothing else. Nothing anywhere compared it to who was calling `approve_step()`, because there was no "who."

**2. Any step_id could be "approved," whether or not it ever required approval.** `estimation` (a plain engineering step, `requires_approval` defaults to `False`, not yet even reached by `get_next_step()`) went straight to `APPROVED` on a bare call:

```
approve_step() on a non-approval step succeeded: True
status: StepStatus.APPROVED
```

Since `get_next_step()` treats `APPROVED` the same as `COMPLETED` when deciding what's done, this silently skips real department work - the same class of bug this project's conventions name as its signature defect (budget escalations and workflow steps recorded "completed" when nothing was actually done, checkpoints 27/28/34/36).

### ✅ Fix

- **`workflows.py`: `WorkflowEngine`** gains an injectable `agent_state_registry` (defaults to the shared global `agent_state.agent_registry`, same DI pattern as `budget_manager`).
- **`approve_step(instance_id, step_id, approved, approver_id=None)`** now:
  - refuses outright if the step doesn't exist or never had `requires_approval=True` (closes defect 2);
  - requires a non-empty `approver_id` (closes half of defect 1);
  - if the step names an `approval_role`, checks the approver against it via a new `_approver_qualifies()` - matching either of the two forms `WorkflowStep.approval_role`'s own docstring already named (`# e.g. "manager", "ceo"`): the approver **is** that specific agent (`approver_id == role`, e.g. `"ceo"`), or the approver holds that kind of role generically (`role` is a case-insensitive prefix of the approver's `agent_type`, e.g. `"manager"` matches `"ManagerAgent"`) - either way the approver must resolve to a real, registered `AgentState`, so a string that merely spells the role's name but names nobody real doesn't count.
  - Return type changed from `bool` to `Tuple[bool, str]` (matching `retry_blocked_step()`'s existing convention in this same file) so a rejection always carries a reason instead of a bare `False`.
- **`main_v2.py`**: `workflow approve` now takes a required `<approver_id>` (`workflow approve <instance_id> <step_id> <approver_id> [--reject]`) and prints the engine's real reason on both success and failure instead of a generic message.
- Confirmed working live end-to-end through the CLI against the real `feature_request` template: no approver -> usage error; `eng_lead` (a real registered agent, wrong role) -> `✗ 'eng_lead' does not hold the required approval role 'design_lead'`; `design_lead` (the real registered agent that role names) -> `✓ Step design approved by design_lead`.

### 🧪 Validation

`tests/test_workflow_approval_role.py` (new, 9 cases): no approver rejected without changing step status; wrong-role registered approver rejected; an approver_id that merely spells the role but was never registered rejected (proves the check is identity, not string-matching); exact agent_id match approves; generic agent_type-prefix match approves; a qualified approver can reject as well as approve; a step that never required approval refuses approval outright and its status is left untouched; unknown instance/unknown step both fail cleanly with a reason instead of crashing; a step with `requires_approval=True` but no declared `approval_role` accepts any *named* approver (documented as the intentional minimal fallback, not silently swept under the rug - see Deliberately NOT addressed). Updated the 5 existing test files that called the old two-argument `approve_step()` (`test_workflow_budget.py`, `test_workflow_idempotent_advance.py`, `test_workflow_persistence.py`, `test_workflow_retry.py`, `test_workflows.py`) to pass a real `approver_id`; `test_workflows.py`'s bug-fix-workflow test needed `tech_lead` registered first (declared in `config.json` but - per checkpoint 42's own finding - never auto-constructed by anything), so it now registers it from its real config entry before approving as it, the same shape `DepartmentHeadAgent.__init__` already uses. Full 43-file suite (`for f in tests/test_*.py; do python3 "$f"; done`) run twice back-to-back with zero failures; `python3 -m py_compile` clean across every module including the new test; tracked seed files restored and generated ones removed after every run, per convention.

### 🚧 Deliberately NOT addressed, and why

- **A step with `requires_approval=True` but no `approval_role` accepts any named approver, without checking they're even a real registered agent.** None of this project's own workflow templates currently leave `approval_role` unset on an approval-gated step, so this path is unexercised in practice - tightening it (e.g. requiring *some* registered agent, just not a specific role) is a two-line follow-up once a real template actually needs it, not invented preemptively.
- **`workflows.py`'s own templates still name roles inconsistently.** `create_feature_request_workflow()`'s `budget_approval` step is `owner_department="finance"`, which is not a real department in `config.json` (only engineering/design/support/research/sales/product exist) - `execute_step()` would still "work" against it (falls back to a generic stub `DepartmentHeadAgent`), but it's decorative in the same way `approval_role` was before today. A genuine `finance` department (or renaming the step to an owner that exists) is a design decision for the owner, not something to settle inside an approval-identity fix.
- **`ceo`/`tech_lead`/`product_coordinator` still have no construction path through `TaskExecutor`** - unchanged from checkpoint 42. Today's fix only needed them to be *registered identities* (which `ceo`/`design_lead` already were, in `data/agent_states.json`'s seed data; `tech_lead` is now registered by the test that approves as it), not executable department heads - approving is not executing. The deeper "give these agent types a real construction path, or remove them" question from checkpoint 42 is still open.
- **Real token cost is still invisible to budgets.** Unchanged from checkpoints 37-42.

### 📝 Next Steps

- **Give the owner a decision point on `product_head`'s placeholder values** (budget, skill level, constraints) - unchanged from checkpoint 42, still unresolved.
- **`ceo`/`tech_lead`/`product_coordinator` have no execution path** - unchanged from checkpoint 42, still worth its own design session.
- **`create_feature_request_workflow()`'s `budget_approval` step names a `finance` department that doesn't exist in `config.json`** - newly noticed while proving today's fix; either add a real `finance` department or point the step at one that exists.
- **Real token cost is still invisible to budgets** - unchanged.

---

# Daily Progress Report - September 15, 2026

## 🧩 CHECKPOINT 42: A REAL SIXTH DEPARTMENT - "PRODUCT" - WITH GENUINE DECLARED EXPERTISE

**Closes the next step checkpoint 40 and 41 named in a row**: "Give every department real declared expertise in config.json beyond the five built-in heads." Until today, `config.json`'s `"departments"` dict had exactly five entries (engineering/design/support/research/sales), and `DepartmentHeadAgent.agent_id` is always `f"{department}_head"` (`task_executor_v2.py`) - so the skill-gap check (checkpoint 38), multi-skill delegate filtering (checkpoint 40) and coverage-aware ranking (checkpoint 41) had exactly five real vocabularies to ever work with. Every other department name fell back to the placeholder `expertise_areas=[department]` forever, by design (checkpoint 38's own scoping) - which meant that design couldn't be exercised without a sixth, *real* department to prove it against.

### 🐛 Two defects proven live before writing the fix

**1. The five-department ceiling itself.** `DepartmentManager.get_agent_config("product_head")` returned `None`, `get_monthly_budget("product")` silently returned the generic `10000` fallback, and `infer_required_skills()` had no vocabulary for product work at all - there was no way to give a sixth department real expertise without both a `config.json` entry and matching `SKILL_KEYWORDS`.

**2. `route_task()`'s own naive substring matching**, found while proving the first fix actually routes real product-shaped text correctly:

```
DepartmentManager.route_task(
    "Prioritize the roadmap and gather requirements from stakeholders"
) -> "design"
```

Wrong, and for a subtle reason: `"requirements"` contains `"ui"` (`req-UI-rements`), and `route_task()` scored departments with plain `kw.lower() in desc_lower` - the exact substring-matching bug checkpoint 38 already fixed once, in a *different* function (`infer_required_skills()`'s `SKILL_KEYWORDS`, via `\b`-bounded regex). That earlier fix was correctly scoped to `SKILL_KEYWORDS` only; `route_task()`'s separate keyword scan was never touched and carried the same defect. Any short keyword in any department's list is equally exposed - this wasn't product-specific, it just took a sixth department's keywords to surface it.

### ✅ Fix

- **`config.json`**: added `"product"` to `"departments"` (keywords: roadmap/backlog/prioritize/prioritization/requirements/stakeholder/user story/product; `staff: 5`, matching every other department; `monthly_budget: 28000`, a placeholder value in the same range as the existing five - not a considered business number, see below) and `"product_head"` to `"agents"` (`ManagerAgent`, `expertise_areas: [product_strategy, roadmap_planning, requirements_gathering]`, `skill_level: 4` matching engineering/design/research/sales, `capabilities: [prioritization, stakeholder_management, delegation]`, no constraints), following the exact shape of the five existing heads.
- **`departments.py`: `SKILL_KEYWORDS`** gained a `product_head` block (`roadmap`/`prioritize`/`prioritization` -> `roadmap_planning`, `requirements`/`user story`/`user stories` -> `requirements_gathering`, `product strategy` -> `product_strategy`), matched through the same `\b`-bounded `_SKILL_KEYWORD_PATTERN` the other five blocks already use - no new matching logic, just new vocabulary.
- **`departments.py`: `route_task()`** now matches each department's keywords with `\b`-bounded regex instead of `kw.lower() in desc_lower`, mirroring checkpoint 38's fix to `SKILL_KEYWORDS`. Applies to all six departments, not just the new one - closes the same defect class everywhere it lives, not just where it happened to be found.
- Comments in `departments.py` and `task_executor_v2.py` that hardcoded "the five built-in department heads" were generalized so they don't go stale the next time a department is added.

### 🧪 Validation

`tests/test_product_department.py` (new; 42 files total, all passing, twice back-to-back): `route_task()` routes real product-vocabulary text to `"product"`; the word-boundary regression isolated from the repro above (`design`'s `"ui"` keyword is present as a raw substring of `"requirements"` but must not win); all five existing departments still route correctly (guards the shared `route_task()` fix against a regression); `product_head`'s config entry is real (`get_agent_config` non-`None`, `get_monthly_budget("product")` reads `28000`, not the `10000` fallback); `infer_required_skills()` recognizes the new vocabulary; a real config-built `product_head` executes matching work end-to-end through `decide_on_task()`; a synthetic skill-3 profile (config's real `product_head` is skill-level 4, which - like every configured head except `support_head` - never demonstrates the gap check firing on its own; see checkpoint 38's `test_required_skills.py` note) proves the new tags produce a real, checkable gap via `can_execute()` directly; `find_best_delegate()` can surface `product_head` purely from its real `expertise_areas`, proving checkpoint 41's coverage-aware ranking has a genuine sixth candidate to reward, not just five. Full 42-file suite run twice back-to-back with zero failures; `python3 -m py_compile` clean across every module; live-smoke-tested through `main_v2.py submit "Prioritize the roadmap and gather requirements from stakeholders"` -> `Task 0003 submitted to PRODUCT`. Seed files restored and generated ones removed after the run, including `data/tasks.json`, dirtied by the live CLI smoke test outside the regular suite.

### 🚧 Deliberately NOT addressed, and why

- **`monthly_budget: 28000`, `skill_level: 4`, and "no constraints" for `product_head` are placeholders, not business decisions.** They follow the existing five departments' shape closely enough to exercise the pipeline, but *what* a product department should budget, how senior its head should be, and whether it needs a constraint like `cannot_execute_alone` or `needs_approval_over_Nk` are exactly the kind of business judgement this project's conventions say to leave to the owner rather than settle inside a routing fix. Flagging here rather than picking silently.
- **The pre-existing orphaned `config.json` "agents" entries (`ceo`, `tech_lead`, `product_coordinator`) remain unreachable.** Confirmed while investigating this checkpoint: `DepartmentHeadAgent.agent_id` is always `f"{department}_head"`, so these three - `LeaderAgent`, `SpecialistAgent`, and `CoordinatorAgent` types respectively - are never constructed by any code path at all; they are pure data. That's a materially bigger, separate gap (those agent *types* have no execution code at all, unlike `ManagerAgent`) and deserves its own session rather than riding along with a department-routing fix.
- **Real token cost is still invisible to budgets.** Unchanged from checkpoints 37-41.

### 📝 Next Steps

- **Give the owner a decision point on `product_head`'s placeholder values** (budget, skill level, constraints) named above, rather than treating today's numbers as settled.
- **`ceo`/`tech_lead`/`product_coordinator` have no execution path** - `LeaderAgent`/`SpecialistAgent`/`CoordinatorAgent` are declared in `config.json` and never instantiated by anything. Worth a real design session: either give them a construction path analogous to `get_agent_for_department()`, or remove the dead config entries so they stop implying capability that doesn't exist.
- **Real token cost is still invisible to budgets** - unchanged.

---

# Daily Progress Report - September 14, 2026

## 📊 CHECKPOINT 41: DELEGATE RANKING NOW REWARDS COVERING MORE OF THE REQUIRED SKILLS

**Closes the next step checkpoint 40 named and scoped for exactly this**: "Ranking does not reward covering *more* of the required skills. `rank_candidate()` is unchanged - a candidate matching one required skill and a candidate matching all of them score identically on the skill axis (`skill_level / 5.0`)." Checkpoint 40 fixed *filtering* (any overlap with the full `required_skills` set, not just `required_skills[0]`), but the ranking step that picks among the surviving candidates never looked at how much of that set each one actually covered.

### 🐛 Proven live before touching anything

Two skill_level-4 candidates, `required_skills=["deployment", "architecture"]`:

```
partial_match expertise = ["deployment"]                  -> rank_candidate() = 0.72
full_match    expertise = ["deployment", "architecture"]   -> rank_candidate() = 0.72
find_best_delegate() -> "partial_match"
```

Identical scores, because `skill_match = skill_level / 5.0` is the only skill-related term and both candidates share it - `coverage` of the required set never entered the formula. `max()` broke the tie by registration/iteration order, not by which candidate was actually the better delegate: `partial_match` was registered first, so it won despite `full_match` covering strictly more of what the task needed.

### ✅ Fix

- **`agent_decisions.py`: `rank_candidate()`** (inside `find_best_delegate()`) now scores a `coverage` term - the fraction of `context.required_skills` present in a candidate's `expertise_areas` - alongside the existing skill/affinity/workload/trust terms. `required_skills` is already known non-empty on this path (the filter above only narrows the candidate pool when it's non-empty; an empty set still means "consider everyone" and `coverage` degrades to `1.0` for every candidate, leaving ranking exactly as it was for that case).
- **Reweighted, not appended**: weights still sum to `1.0` - `skill_match * 0.35 + coverage * 0.2 + affinity * 0.25 + workload_factor * 0.15 + trust * 0.05`, down from `skill_match * 0.4 + affinity * 0.3 + workload_factor * 0.2 + trust * 0.1`. Coverage is a real factor (`0.2`, larger than trust's now-`0.05`) without being able to override everything else on its own - confirmed live: a skill-5 candidate matching only one of two required skills still outranks a skill-1 candidate matching both (`0.75` vs `0.57`), so a much stronger partial match still beats a bare-minimum full match rather than coverage becoming the only thing that matters.
- Re-ran the checkpoint-40 probe after the fix: `find_best_delegate()` now returns `"full_match"` for the exact scenario above.

### 🧪 Validation

`tests/test_delegate_coverage_ranking.py` (new; 41 files total, all passing): the core regression (equal skill_level, full coverage beats partial coverage, with the fuller match deliberately registered *second* so a win can't be attributed to iteration order); skill level still counts - a top-skill partial match beats a bottom-skill full match, so coverage is one factor, not an override; empty `required_skills` still gives everyone coverage `1.0` and ranking is unaffected, matching pre-fix behavior for that case. Full 41-file suite (`for f in tests/test_*.py; do python3 "$f"; done`) run twice back-to-back with zero failures; `python3 -m py_compile` clean across every module. Tracked seed files (`data/agent_states.json`, `data/performance_metrics.json`) restored and `data/budgets.json`/`data/workflows.json` removed after the run, per convention.

### 🚧 Deliberately NOT addressed, and why

- **Give every department real declared expertise in `config.json`**, as checkpoint 40 also named - still just the five built-in heads. Coverage-aware ranking has more to work with once more departments carry genuine `expertise_areas` instead of the `[department]` placeholder.
- **Real token cost is still invisible to budgets.** Unchanged from checkpoints 37-40.

### 📝 Next Steps

- **Give every department real declared expertise in `config.json`** beyond the five built-in heads - unchanged from checkpoint 40, now more valuable since delegate ranking can actually use the extra detail.
- **Real token cost is still invisible to budgets** - unchanged.

---

# Daily Progress Report - September 13, 2026

## 🔗 CHECKPOINT 40: `find_best_delegate()` STOPPED LOOKING AT ONLY THE FIRST REQUIRED SKILL

**Closes the follow-up named in checkpoints 38 and 39 in a row**: "`find_best_delegate()`'s `skill_required` filter only looks at `required_skills[0]`... a task inferring multiple mismatched skills is only ever matched for delegate-search purposes on one of them." `infer_required_skills()` can legitimately return more than one tag once a task's text spans more than one department's vocabulary - it already did in checkpoint 38's own examples - but `find_best_delegate()` built its candidate pool with `registry.available_agents(skill_required=context.required_skills[0] if context.required_skills else None)`, so every tag after the first was silently invisible to delegate search.

### 🐛 Proven live before touching anything

```
required_skills: ['problem_solving', 'deployment']
find_best_delegate() -> None
```

Two agents were registered: `sales_head` (the delegator, no matching expertise) and `engineering_head`, genuinely carrying `"deployment"` in its `expertise_areas` - a real, qualified delegate for `DepartmentManager.infer_required_skills("Troubleshoot this issue and review the deployment pipeline")`. `find_best_delegate()` still returned `None`, because it only ever checked `required_skills[0]` (`"problem_solving"`), which no registered agent has. The candidate existed; the search never looked at the skill that would have found it.

### ✅ Fix

- **`agent_decisions.py`: `find_best_delegate()`** now fetches the unfiltered available pool (`registry.available_agents()`, no `skill_required`) and filters for **any** overlap between `context.required_skills` and a candidate's `expertise_areas`, instead of equality with `required_skills[0]`. An empty `required_skills` list still means no skill filtering at all - unchanged from before.
- **`agent_state.py`'s `available_agents(skill_required=...)` is untouched.** It has its own direct caller in `tests/test_agent_decisions.py` and its own single-skill contract; widening it in place would have changed a second, unrelated API. The broader match lives entirely inside `find_best_delegate()`, the one place that actually needed it.
- Self-exclusion (checkpoint 35/`test_delegation.py`) is unaffected - it is applied the same way, just against the differently-sourced candidate list.

### 🧪 Validation

`tests/test_multi_skill_delegation.py` (new; 40 files total, all passing): a candidate matching only `required_skills[1]` is still found (the regression test for the bug above); a candidate matching *none* of several required skills is still correctly excluded (proves the fix widened the net to "any overlap", not "accept anyone"); an empty `required_skills` list still considers every available agent, unchanged; an agent is still never its own delegate once the candidate pool no longer comes pre-filtered by `available_agents()`. Each test uses its own suffix-scoped registry file, following `test_decision_inputs.py`/`test_required_skills.py`'s isolation convention, and resets workload/preferences/metrics explicitly since `register()` returns an existing state across runs. Full 40-file suite run twice back-to-back.

### 🚧 Deliberately NOT addressed, and why

- **Ranking does not reward covering *more* of the required skills.** `rank_candidate()` is unchanged - a candidate matching one required skill and a candidate matching all of them score identically on the skill axis (`skill_level / 5.0`). Worth a real design pass on how "coverage breadth" should weigh against skill level, affinity, workload and trust; not folded into this fix to keep it reviewable as "the missing candidates are now found" rather than also "and ranked by a new formula."
- **Real token cost is still invisible to budgets.** Unchanged from checkpoints 37-39.
- **Give `delegate_to` a real model to exercise it**, as checkpoint 39 left it - still blocked on having a real API key in this environment; today's fix is validated the same way checkpoint 39's was, through direct engine calls with scripted fixtures rather than a live model choosing to delegate.

### 📝 Next Steps

- **Reward broader skill coverage in `rank_candidate()`**, as scoped above - a self-contained follow-up now that the candidates it would rank are actually reachable.
- **Give every department real declared expertise in `config.json`** beyond the five built-in heads, so multi-skill delegate search has more than one or two departments to actually choose between in practice.
- **Real token cost is still invisible to budgets** - unchanged.

---

# Daily Progress Report - September 12, 2026

## 🤝 CHECKPOINT 39: `delegate_to` IS NOW A REAL TOOL - AND A REAL RESOLUTION GAP GOT FOUND ALONG THE WAY

**Closes the next step named in checkpoints 35, 36, 37 and 38 in a row**: "delegation would become a decision a model makes explicitly rather than one inferred from a hardcoded complexity." Until today the ONLY way a task ever got delegated was the decision engine's own `can_execute()`/`should_execute()` checks, run once before any tool loop starts - an agent that decided (correctly) to execute a task had no way to change its mind mid-reasoning after, say, looking at another department's budget or capacity and realizing it was the wrong owner.

### 🐛 A second, pre-existing defect proven before it could quietly break the feature

Before wiring anything up, I probed whether the existing delegate-resolution path (`TaskExecutor._resolve_delegate`, shared by every delegation route including the new one) could even reach a department that had not yet handled a task in this process:

```python
result = executor._resolve_delegate("engineering_head")
print(result)   # -> None, on a registry with zero prior engineering tasks
```

`engineering` is a real, fully configured department - `get_agent_for_department()` constructs its head **on demand** and does not need an `AgentState` to already exist on disk or in memory. But `_resolve_delegate` only ever looked an `agent_id` up **in the `AgentState` registry**, which is only populated once some `DepartmentHeadAgent` has actually been constructed. A first-ever delegation to any department - the single most common case for a brand-new tool nobody has exercised yet - would have silently degraded to `"no channel, execute here instead"`, indistinguishable from delegating to a department that doesn't exist at all. This would have made `delegate_to` look broken in nearly every real scenario without raising anything.

### ✅ Fix

- **`tools.py`: `build_delegation_tool(own_department)`** - a new `delegate_to(department, reason)` tool. It does **not** call another agent; it only validates (real department, not your own) and returns a confirmation payload. It has no reference to `_dispatch_delegation` at all - deliberately, because the tool loop runs **inside `_run_locked()`, while this agent's own lock is held** (see `DepartmentHeadAgent.run()`'s docstring), so a handler that called `target.run()` directly here would reintroduce checkpoint 35's exact lock-ordering deadlock. Registered only into the *default* tool registry a `DepartmentHeadAgent` builds for itself - not into `build_readonly_registry()` used by the standalone `agent-run` CLI command, which explicitly promises "nothing here can change system state no matter what the model asks for," and not into a registry a caller (chiefly tests) supplies explicitly.
- **`task_executor_v2.py`: `_run_locked()`** now scans the finished loop's tool calls for the last successful `delegate_to`. If `allow_delegation` is true, it releases this agent's workload (budget stays charged - the department really did spend time reasoning before handing off, same accounting as an exhausted-iterations run) and returns the same `_DelegationRequest` the decision engine already produces, which `run()` dispatches only after the lock is released and through the same cycle/depth/self-delegation guards as every other route. When `allow_delegation` is false - a forced local retry after an earlier delegation was declined - a `delegate_to` call is ignored rather than honored, so the agent actually does the work instead of bouncing.
- **`task_executor_v2.py`: `_resolve_delegate()`** now recognizes the `"{department}_head"` naming convention directly (every `DepartmentHeadAgent` sets `self.agent_id` exactly this way) and constructs the target on demand via `get_agent_for_department()`, before falling back to the old `AgentState` lookup for non-head agent ids (e.g. `eng_lead`). This is the fix for the resolution gap above, and it benefits the pre-existing decision-engine delegation path too, not just the new tool.
- Two guards enforced right in the tool, ahead of the existing downstream ones, so a model gets an immediately correctable error instead of a much-later silent decline: an unknown department name, and delegating to your own department.

### 🧪 Validation

`tests/test_delegate_to_tool.py` (new; 39 files total - checkpoint 38 counted 37, and one more (`test_web_server.py`) arrived since then with the dashboard work, unlogged; all passing, twice back-to-back): the tool rejects an unknown department and self-delegation with a readable error the model can act on; a valid call returns a confirmation that explicitly says the hand-off is not guaranteed; an agent-initiated `delegate_to` call actually delegates to a department that has **never run a task before in this process** (the regression test for the resolution gap - would have failed before the `_resolve_delegate` fix); the delegator's budget stays charged while its workload is released and it is not credited with a task it didn't do; a delegation cycle driven entirely through the tool (`engineering -> design -> engineering`) escalates instead of hanging, run in a worker thread with a join timeout so a regression here fails an assertion instead of hanging the suite forever; a forced local retry (no delegation channel) ignores a repeated `delegate_to` call and does the work. Full 39-file suite run twice back-to-back; live smoke-tested through `main_v2.py submit`/`process`.

### 🚧 Deliberately NOT addressed, and why

- **`find_best_delegate()`'s `skill_required` filter still only checks `required_skills[0]`** (checkpoint 38's note). Left alone on purpose - it governs the decision engine's *implicit* delegate ranking, a separate path from the explicit tool this checkpoint adds, and checkpoint 38 already scoped that fix to "once delegation is driven by a real tool call," which is now true but is its own reviewable change.
- **No performance/analytics recorded for a tool-driven delegation.** Matches the existing decision-engine delegate path (which also records nothing on the delegating agent) rather than inventing a new accounting rule inside this change. Worth a real design pass if the owner wants partial credit for "correctly recognized it should hand off" - that is a policy question, not a technical one.
- **Real token cost is still invisible to budgets.** Unchanged from checkpoints 37/38.

### 📝 Next Steps

- **Give `delegate_to` a real model to exercise it.** The mock provider routes on keyword matching and never calls `delegate_to` unprompted, so today's validation is entirely via scripted fake providers (same limitation checkpoint 36 noted for tool use generally). Worth revisiting once a real API key is available in this environment.
- **`find_best_delegate()`'s single-skill filter**, as above - now a clean, self-contained follow-up.
- Real token cost is still invisible to budgets - unchanged from checkpoint 37.

---


## 🎯 CHECKPOINT 38: `required_skills` STOPPED ASKING AGENTS ABOUT THEMSELVES

**Closes the tautology checkpoint 37 documented and deliberately left open.** `decide_on_task()` built every `DecisionContext` with `required_skills=self.agent_state.profile.expertise_areas` - the deciding agent's *own* skill list, standing in as "what does this task need?". `can_execute()`'s gap check, `set(required_skills) - set(expertise_areas)`, was therefore mathematically always empty: an agent was always asked "do you have the skills for this?" using its own skill list as the question. Confirmed live before touching anything:

```
support_head expertise_areas: ['customer_service', 'problem_solving', 'documentation']
support_head skill_level: 3
decide_on_task("Redesign the platform architecture and negotiate a new
                sales contract pricing strategy")
  -> decision: execute | required_skills used: ['customer_service', 'problem_solving', 'documentation']
```

A task about architecture and sales negotiation - nothing support does - executed without a flicker, because the "required skills" it was checked against were never the task's, they were its own.

### ✅ Fix

- **`departments.py`: `DepartmentManager.infer_required_skills(description)`** - a new keyword-tier inference, same coarse philosophy as `estimate_hours()`/`estimate_complexity()`, restricted deliberately to the exact vocabulary the five configured department heads already declare in `config.json` (e.g. `engineering_head`: architecture/code_review/deployment). A real gap can only be found against expertise that already exists in config, never invented on the fly.
- **Permissive by default**: no recognized keyword means `required_skills=[]`, which can never produce a gap. Absence of a signal is treated as "no specific demand", not license to guess one - the same design choice as the complexity/hours tiers' `DEFAULT` values, just at the empty end instead of a mid-point.
- **`task_executor_v2.py`'s `decide_on_task()`** now calls it instead of echoing `self.agent_state.profile.expertise_areas`.

### 🐛 Two defects found while wiring this up, before it shipped

**1. Naive substring matching lies.** The first version matched keywords with plain `in`, the same style `estimate_hours()`/`estimate_complexity()` already use safely - safely there because their keywords ("migration", "typo", "rearchitect", ...) are long enough that an accidental hit is implausible. `"ui"` (for `ui_design`) is not: it matched inside `"build"` ("b**ui**ld"), which meant `test_delegation.py`'s `"Build a thing"` inferred a phantom `ui_design` requirement. That requirement fed `find_best_delegate()`'s candidate filter (`skill_required=required_skills[0]`), which excluded the intended delegate and silently broke a scenario that used to delegate correctly - no exception, just the wrong branch taken. Fixed by matching every keyword on `\b` word boundaries instead of raw substrings.

**2. Inferring *something* unconditionally is too broad.** A department created without a `config.json` "agents" entry (any ad hoc or test department) falls back to `expertise_areas=[department]` - a placeholder, not real data. Checking real vocabulary against a placeholder doesn't measure a capability gap, it just proves the placeholder is incomplete - and with the naive-substring bug already fixed, this was still enough to break two more tests: a bland `"Investigate a minor UI glitch"` against a throwaway `qa_*` test department escalated on a manufactured `ui_design` gap that had nothing to do with the actual agent. **Scoped the fix accordingly**: `required_skills` is only inferred when `DepartmentManager.get_agent_config(self.agent_id)` finds a real config entry (the five built-in heads); a placeholder-expertise department always gets `required_skills=[]` and is never skill-gated. This is the exact blast radius checkpoint 37 predicted and named as the reason to give this its own session rather than ride along.

### 📏 Existing scope limit, unchanged and now worth stating plainly

`can_execute()`'s skill-gap check only blocks when `self.agent.profile.skill_level < 4`. Of the five configured heads, only `support_head` (skill 3) is actually gated by it today - `engineering_head`, `design_head`, `research_head`, and `sales_head` are all skill 4 and bypass the check regardless of any mismatch this checkpoint can now detect. Verified live: `engineering_head` given a low-complexity task requiring `negotiation`/`sales_strategy` still executes it, skill mismatch and all. That guard predates this checkpoint and this work does not touch it - noted here so the fix isn't read as broader than it is.

### 🧪 Validation

`tests/test_required_skills.py` (new; 37 files total, all passing): word-boundary matching rejects the `"build"` → `ui_design` false positive while still matching a real standalone `"UI"`; no-keyword text infers nothing; `support_head` now escalates a genuinely mismatched task with "Missing expertise" in the reason; a task matching its real expertise still executes; a placeholder department is never skill-gated even when the text contains real vocabulary; a skill-4 head stays ungated by design. Each test function gets its own single-department registry/budget files (not a registry shared across the whole module) - a shared one let a later test's registered department head become a legitimate delegate for an earlier test's "must escalate" case once the file's own idempotency loop (run twice back-to-back, per repo convention) hit its second pass with both departments already on disk. Full suite (37 files) verified twice back-to-back, and live via direct probes reproducing the before/after decisions shown above.

### 📝 Next Steps

- **`delegate_to` as a tool** remains unblocked and now more interesting still: a support task requiring `architecture` has a real, matching delegate (`engineering_head`) available in a shared registry - confirmed as a side effect of debugging the test isolation issue above. An agent could make that hand-off explicitly instead of it only being reachable through the decision engine's own ranking.
- **`find_best_delegate()`'s `skill_required` filter only looks at `required_skills[0]`** - the first inferred tag, not the full set. A task inferring multiple mismatched skills (as in the support_head examples above) is only ever matched for delegate-search purposes on one of them. Not fixed here to keep this checkpoint reviewable; worth revisiting once delegation is driven by a real tool call rather than the decision engine's implicit path.
- **Real token cost is still invisible to budgets** - unchanged from checkpoint 37.

---

## 🧠 CHECKPOINT 37: THE DECISION ENGINE WAS RUNNING ON CONSTANTS

**The decision layer that drives delegation, approval and escalation has been deciding almost nothing since Phase 1.** `decide_on_task()` handed every task `complexity=0.5` and `required_approval_level=2`, and both constants sit on the safe side of every threshold `agent_decisions.py` compares them against. Proven by direct probe before changing anything:

| check in `agent_decisions.py` | needs | got | fired? |
|---|---|---|---|
| `can_execute()` → `cannot_execute_alone` | `complexity > 0.7` | `0.5` | **never** |
| `requires_approval()` | `complexity > 0.8` | `0.5` | **never** |
| `requires_approval()` | `required_approval_level > skill_level` | `2` vs `3-5` | **never** |
| `requires_approval()` | `estimated_hours > 16` | from CLI | the only live one |

So `config.json` gives `engineering_head` and `design_head` a `cannot_execute_alone` constraint that had never once applied, and approval was reachable only by typing `--hours 17` or more. A platform migration and a typo fix were equally complex, forever.

### ✅ Fix

- **`DepartmentManager.estimate_complexity(description)`** — keyword tiers returning `0.9 / 0.5 / 0.2`, deliberately coarse and documented as such, mirroring the existing `estimate_hours()` precedent rather than inventing a new pattern.
- **`DepartmentManager.approval_level_for_complexity()`** — `4 / 2 / 1`, so the level is derived from the work instead of pinned at 2.
- **`decide_on_task()`** now reads both from the task.

The tier values are chosen specifically to clear the thresholds above — `HIGH = 0.9` must exceed both `0.7` and `0.8`, `DEFAULT = 0.5` must clear neither. That coupling is implicit across two modules, so it is now pinned by its own test: dropping `HIGH_COMPLEXITY` to `0.75` would silently switch the approval trigger back off with every other test still green.

### ⚠️ This changes what ordinary tasks do

`Full platform migration` submitted to engineering now **escalates** — `cannot_execute_alone` applies, and no other agent has matching expertise to take it. Previously it silently "completed". That is the configured constraint finally working, and escalating a migration to a human is the correct outcome, but it is a visible behavior change rather than a refactor. Verified live: the migration escalates with a readable reason, while a typo fix and a routine investigation still complete.

### 🚧 Deliberately NOT fixed, and why

**`required_skills` is a tautology.** `decide_on_task()` passes the agent's *own* `expertise_areas` as the task's required skills, so `can_execute()`'s `set(required_skills) - set(expertise_areas)` is mathematically always empty — the agent is asked "do you have the skills for this?" using its own skill list as the question. The skill-gap check has never been able to fire.

Inferring real skills from the task is only meaningful once every department has genuine declared expertise. Departments absent from `config.json` fall back to `expertise_areas=[department]` — a placeholder no inferred skill would ever match — so switching this on today would fail `can_execute()` for nearly every task on those agents and escalate almost everything. `test_resource_gating.py` would break for an entirely legitimate reason. That is a config data change with its own blast radius and it gets its own checkpoint; the tautology is now documented in place rather than left to be rediscovered.

**The `required_approval_level > skill_level` trigger is reachable but still redundant.** Under this mapping level `4` only occurs when complexity already exceeds `0.8`, so it never fires alone. Making it do independent work means deciding whether junior agents (skill 3: `support_head`, `product_coordinator`) should need sign-off on *routine* work that senior heads don't — a policy question for the owner, not something to settle inside a refactor.

### 🧪 Validation

`tests/test_decision_inputs.py` (new; 36 files total, all passing): complexity varies with the task and is case-insensitive; **tier values cross the thresholds they exist to cross**; `cannot_execute_alone` now applies to complex work and not to simple work; approval now triggers on a 2-hour complex task while the pre-existing `>16h` trigger still works; complex work still executes where no constraint blocks it. Suite verified twice back-to-back and live through the CLI.

### 📝 Next Steps

- **Give every department real declared expertise in `config.json`**, then infer `required_skills` from the task and retire the tautology. That also improves delegate search, which currently looks for "an agent with the delegator's own exact expertise".
- **`delegate_to` as a tool** remains unblocked and is now more interesting: complexity is real, so an agent has an actual reason to hand work off.
- **Real token cost is still invisible to budgets** — the loop produces genuine token counts and nothing spends them.

---

## 🔧 CHECKPOINT 36: THE REAL TASK PIPELINE NOW USES TOOLS

**Closing the gap checkpoint 34 deliberately left open.** The tool-calling loop existed but was reachable only through the side-door `agent-run` command — every task submitted through the actual pipeline (`submit` → `process`, and everything `workflows.py` drives) still went through a single completion with no tools. The capability was built but unused.

`DepartmentHeadAgent._run_locked()` now runs the loop. A department head working a real task can look up its own budget, capacity, sibling departments and task history before answering, instead of inventing a plausible figure — which is precisely what it did for every task before this.

### ✅ What changed

- **`_run_locked()` runs `run_agent_loop()`** when the provider supports tool calling, with a read-only registry built from *this agent's own* injected managers (so an agent constructed with isolated managers reads those, not the global singletons).
- **`AGENT_MAX_ITERATIONS = 4`** bounds cost, not just runtime: every round is a full round trip billed to the department.
- **The prompt now tells the model the numbers are available** and to look them up rather than estimate. Without that instruction a model will happily answer from assumption even with tools attached.
- **Graceful degradation, not silent degradation.** Providers this system can't tool-call (gemini/groq/nvidia) fall back to the original single completion, and the result records `used_tools: False` — a report must never imply a lookup that never happened.
- Results now carry `used_tools`, `tool_calls`, `tool_calls_failed`; the `llm_response` event carries iterations and `stopped_reason` too.

### 🛑 An unfinished run is not a completed task

**This would have been the fourth instance of this codebase's signature bug** (checkpoints 27, 28, and escalations stored with a cheerful summary). The loop reports `stopped_reason`; this layer now acts on it. An agent that exhausts its iteration budget mid-thought returns `status="escalated"` with the partial output attached — never `"completed"`.

Deliberate decision recorded in code: **the budget charge is not refunded** on that path. The attempt really did consume tokens and staff time. Reporting the spend alongside an unfinished task is the accurate pair; refunding would understate real cost. Workload *is* released, otherwise an agent would leak a slot per failure and eventually look permanently busy.

### 📉 `quality_score` finally varies with something real

It has been a hardcoded `4.0` — literally "the HTTP call didn't throw" — since Phase 1, with the entire analytics, top-performer, recommendation and compensation superstructure computed downstream of that constant. It now derives from execution health: `4.0` completed with all tool calls working, `3.0` completed with failures, `2.0` on exception, `1.0` when the agent never finished.

**Stated plainly in the code and here: this is still not a quality measurement.** It measures whether the agent finished and whether its tools worked. Judging whether the *answer* was any good needs a verifier this system doesn't have. The improvement is that the number now varies with a real observable instead of being a constant wearing a metric's name.

### 🧪 Validation

`tests/test_executor_tool_wiring.py` (new; 35 files total, all passing), using fake providers so nothing depends on a model's mood:
- A normal task goes through the loop, and `tokens_used` sums across the whole loop rather than only the final turn.
- **Exhausting iterations escalates**: status `escalated`, `error_rate` 1.0, workload released, budget still charged, loop provably bounded at `AGENT_MAX_ITERATIONS`.
- A non-tool-capable provider degrades to one completion with `used_tools: False`.
- A failed tool call lowers `quality_score` to 3.0 while the task still completes (the agent read the error and recovered).
- An agent's tools resolve against its own injected managers, not the globals.

Full suite verified twice back-to-back and live via the CLI: two tasks submitted and processed, each making a real tool lookup, with results persisted to `tasks.json`.

**Caveat worth recording:** the mock provider routes on keywords in the prompt, and the new tool instruction contains the word "budgets" — so in mock mode nearly every task now calls `get_department_budget` regardless of subject. That is a mock artifact, not agent reasoning, and it will disappear with a real provider. Nothing in the tests depends on it.

### 📝 Next Steps

- **`delegate_to` as a tool** is the obvious next capability: checkpoint 35 made delegation safe to execute, this one gives agents a loop to call it from. Delegation would become a decision a model makes explicitly rather than one inferred from a hardcoded `complexity=0.5`.
- **The decision inputs are still constants.** `task_executor_v2.py` pins `complexity=0.5` and `required_approval_level=2`, so two of `requires_approval()`'s three triggers can never fire and approval is reachable only via `estimated_hours > 16`, typed at the CLI. The agent can now *look up* real state — it still can't feed any of it into its own decision.
- **Real token cost is still invisible to budgets.** Budgets price `estimated_hours * cost_per_hour`; the loop now produces genuine token counts, and nothing spends them. That is the piece that would make the budget layer govern real money.

---

## 🔀 CHECKPOINT 35: DELEGATION ACTUALLY DELEGATES (AND CANNOT DEADLOCK)

**Two defects, one of them live since Phase 1 and silently misreporting every delegated task.**

**Defect 1 - delegation never executed.** `agent_decisions.py` has returned `decision="delegate"` with a ranked `assigned_agent_id` since Phase 1, but `task_executor_v2.py` contained zero references to `"delegate"` — the only decision it branched on was `"escalate"`. A delegated task fell straight through to the budget charge and was **executed by the original agent**, which was also billed for it and credited with it in `performance.py`, while the event trace recorded a hand-off that never happened. Same family as checkpoints 27/28 (escalations reported as completions): the system's own record of what it did was wrong.

**Defect 2 - wiring it up naively would have deadlocked.** Found while designing the fix, before writing it:
- `find_best_delegate()` ranked `available_agents()` **without excluding the caller**, so an agent could rank itself top and "delegate" to itself.
- `DepartmentHeadAgent._lock` is a plain non-reentrant `threading.Lock`, and `TaskExecutor` caches exactly **one agent object per department**. So self-delegation re-enters a lock the same thread already holds, and an A→B→A cycle across departments is textbook lock-ordering deadlock. Either one hangs a `ThreadPoolExecutor` worker permanently — no exception, no traceback, just a thread that never returns.

### ✅ Fix

- **`agent_decisions.py`**: `find_best_delegate()` now excludes the calling agent from its candidate list. Correct regardless of execution wiring — an agent is not its own delegate.
- **`task_executor_v2.py`**: delegation is decided under the lock but **dispatched outside it**. `_run_locked()` never calls another agent; when it decides to delegate it returns an internal `_DelegationRequest`, and `run()` dispatches only after the `with` block has released. A thread therefore never holds two agents' locks at once, which is what makes a delegation cycle structurally incapable of deadlocking rather than merely unlikely to.
- The delegate branch sits **before the budget charge** on purpose: an agent that hands work away must not be billed for it, and the delegate charges its own department when it runs.
- **Bounded**: `MAX_DELEGATION_DEPTH = 3`, plus cycle detection against the delegation chain. Both escalate with the chain named in the reason, rather than recursing until a budget drains.
- **`_resolve_delegate()`** maps a delegate's `agent_id` to the head of that agent's department — the decision engine ranks `AgentState`s that may not be department heads at all (e.g. `eng_lead`), and the department head is the one object per department whose lock genuinely serializes that department's shared state.
- Every guard ends in one of two honest outcomes — execute here **and record that the hand-off did not happen** (`delegation_declined`, `intended_delegate`), or escalate. No silent fallback that lets the trace keep claiming otherwise; that shape is the bug this work exists to remove.

**One bug found and fixed during testing:** the delegation fields were being assigned on the way out of each frame, so in an A→B→C chain, A overwrote B's entries — reporting that A handed the task to C (B did), and replacing the full three-agent chain with A's shorter view. Caught by noticing a printed chain of length 2 alongside an escalation reason naming three agents. Now `setdefault`, so the innermost frame's more complete record survives stack unwinding; a test asserts the recorded chain and the stated reason agree.

### 🧪 Validation

`tests/test_delegation.py` (new, 34 files total, all passing). The deadlock tests run the scenario in a worker thread with a `join(timeout=20)` — **a regression here does not fail an assertion, it hangs, so the timeout is the assertion**:
- An agent is excluded from its own delegate ranking.
- The delegate does the work **and pays for it**: `design_head` executes, design's budget is charged, engineering's stays at exactly `$0`, and `tasks_completed` is credited to the delegate rather than the delegator.
- An A→B→A cycle escalates naming the chain, charges nobody, and returns promptly.
- Depth is capped, exercised directly by entering with a pre-seeded chain (left to itself the ranking bounces back and trips the *cycle* guard first, which would leave the depth branch untested).
- No delegation channel → executes locally and flags it, rather than failing a task that previously succeeded.
- Ordinary non-delegated execution is unchanged.
- 12 concurrent runs delegating in opposing directions all return.

Test made idempotent by resetting `state.metrics` explicitly: `register()` returns the *existing* state when a previous run left one on disk, so absolute `tasks_completed` assertions drift every run. Suite verified clean twice back-to-back, and live via the CLI (`submit` ×2 → `process` → `report`).

### 🧹 Also

`.gitignore` now covers `data/test_*.json`. Tests inject isolated managers pointed at those paths, so they are recreated by every run and must never be committed — previously they appeared as untracked noise after each suite run, one `git add -A` away from being swept into a commit.

### 📝 Next Steps

- **`delegate_to` as a *tool*** is now unblocked: checkpoint 34 built the loop, this one made delegation safe to execute. A model could choose delegation explicitly rather than it being inferred from a hardcoded `complexity=0.5`.
- **The decision inputs are still hardcoded.** `task_executor_v2.py:107-110` pins `complexity=0.5` and `required_approval_level=2`, so of the three approval triggers in `requires_approval()`, two can never fire — approval is reachable only via `estimated_hours > 16`, a number typed at the CLI. Delegation now works; what *drives* it is still mostly constant.
- Trust relationships (`update_trust_with_agent`) remain unused by the execution path. Delegation is the natural collaboration event to update them from — deliberately left out here to keep this checkpoint reviewable.

---

## 🤖 CHECKPOINT 34: AGENTS CAN NOW LOOK THINGS UP (PHASE 0a - READ-ONLY TOOL CALLING)

**The largest capability change since the project started, and the first one that alters what the system *can do* rather than how well it does it.** Until now every agent was a single stateless completion: `messages=[{"role":"user","content":prompt}]`, no `tools=` parameter, no second turn. An agent asked "can engineering afford this?" answered from whatever the model already believed, produced prose, and was scored a hardcoded `quality_score = 4.0` for it either way (`task_executor_v2.py:217`). Agents described work; they never did any.

This adds the read-only half of giving them hands: a model can now call a tool mid-reasoning, receive **real system state**, and continue with it.

### ✅ What was added

- **`tools.py`** (new): `Tool` (name, description, JSON Schema parameters, handler, `mutates` flag), `ToolResult`, and `ToolRegistry`. Four read-only tools over this system's own business state: `get_department_budget`, `get_department_capacity`, `list_departments`, `list_tasks`. Managers are injectable, matching the DI convention everywhere else.
- **`llm_provider.py`**: `generate_with_tools()` for Anthropic, OpenAI and mock, plus `supports_tools()`. The conversation is carried in a **provider-neutral message format** so `agent_loop.py` never learns a vendor wire shape; translation lives in pure module-level functions (`to_anthropic_messages`, `to_openai_messages`, `to_anthropic_tools`, `to_openai_tools`) specifically so they are testable without an API key — which matters, because this container has none and mock is the only path CI can ever run.
- **`agent_loop.py`** (new): `run_agent_loop()` — call provider with tool schemas, execute requested tools, feed results back, repeat to a bound. Returns `AgentRunResult` with the full transcript, per-call records, accumulated tokens, and `stopped_reason`.
- **`main_v2.py`**: new `agent-run <question> [--max-iterations N]` command, so this is a usable capability rather than dead code.

### 🔒 Why read-only, and why enforced in code

Read-only is the entire safety property of this phase, so `ToolRegistry` **refuses to register** a tool declaring `mutates=True` unless explicitly constructed with `allow_mutating=True`, and re-checks at execute time. The blast radius of a bug in the loop is therefore exactly zero: an agent can be wrong, but it cannot be destructive. That matters more here than in most projects, because this repo is modified nightly by an unattended agent — hands before restraints would be the riskiest change available.

**Deliberately absent: a generic `read_file` tool.** "Read-only" is not "safe". An agent that can read any path can read `.env`, and the contents would land in an LLM prompt and then be persisted verbatim into `tasks.json`. A test (`test_no_filesystem_tool_is_exposed`) pins that decision so it can't be casually reverted.

### 🛑 Two failure modes designed against explicitly

1. **A model WILL hallucinate tool names and malformed arguments.** `ToolRegistry.execute()` therefore never raises — unknown tools, missing/unexpected/non-object arguments, and handler exceptions all come back as a `ToolResult` whose text is fed to the model, which can read "No such tool: x. Available tools: ..." and correct itself. A traceback would kill the run; a readable error costs one turn.
2. **Running out of iterations must never read as finishing.** This codebase has shipped "unfinished reported as finished" three separate times (checkpoints 27, 28, and escalations stored with a cheerful summary). So the loop sets `stopped_reason="max_iterations"`, `completed()` returns `False`, and the CLI prints an explicit incomplete-answer warning rather than presenting a half-formed sentence as a conclusion.

Also: `generate_with_tools()` does **not** fall back to mock when a real provider fails, unlike `generate()`. A mock turn invents *which tools to call*; silently substituting that for a failed real call would report fabricated agent reasoning as the model's own — the same class of quiet dishonesty as marking an escalated task completed. It raises `ToolCallFailedError` / `ToolsUnsupportedError` instead, and the CLI reports them.

### 🧪 Validation

Three new test files (33 total, all passing):
- `tests/test_tools.py` — read-only enforcement at register *and* execute; unknown tool / missing / unexpected / non-object arguments / throwing handler all return results rather than raising; tools return real injected state; `list_tasks` caps at 25 and **discloses** the truncation rather than letting the model reason over a partial list it thinks is complete; no filesystem tool exposed.
- `tests/test_agent_loop.py` — tools really execute with the model's arguments and results reach the next turn; **the iteration cap is never reported as completed**; failed calls are fed back and not counted as successes; parallel calls in one turn all execute in order; tokens accumulate across the whole loop; `max_iterations < 1` rejected.
- `tests/test_tool_message_translation.py` — pins the two non-obvious vendor rules: Anthropic requires all `tool_result` blocks answering one assistant turn in a **single** user message (emitting one per message works fine until the model first asks for two things at once), and rejects empty text blocks. Plus OpenAI arg-string serialization and malformed-JSON degradation.

Verified live via the real CLI in an isolated temp dir: a budget question routes to `get_department_budget`, a capacity question to `get_department_capacity`, and `--max-iterations 1` correctly reports an incomplete answer.

### 📝 Next Steps

- **Not yet wired into `DepartmentHeadAgent`.** `_run_locked()` still makes its single completion call. Swapping it to the loop changes the path that budget, metrics and task status all flow through, so it's a separate checkpoint with its own validation rather than a rider on this one.
- **`quality_score` is still the 4.0 constant.** Tool outcomes upgrade the available signal from "did the HTTP call throw" to "did the intended effect occur" — real, but still not quality. Genuine quality measurement needs a verifier (a check, a test, or a judge), which is its own piece of work.
- **Delegation remains unexecuted, and is now the obvious next capability.** `agent_decisions.py` returns `decision="delegate"` with an `assigned_agent_id`, but `task_executor_v2.py` never branches on it — the original agent executes anyway while the trace claims otherwise. `delegate_to(department, task)` is a natural next tool. **Blocker:** `DepartmentHeadAgent._lock` is a non-reentrant `threading.Lock` and `TaskExecutor` caches one agent per department, so same-department delegation would deadlock on itself and a cross-department cycle would deadlock the pool worker. That must be fixed before delegation is wired, not after.

---

## 🎨 CHECKPOINT 33: ASCII BAR CHARTS FOR `report` AND `status`

**User-requested, not a bug hunt.** Every number in `report`/`status` was plain text - a column of percentages and dollar figures with no way to see relative standing at a glance (is engineering's budget nearly gone while design's sits untouched? which agent is actually top-heavy on quality?). Added a small, zero-dependency visualization layer rather than pulling in a charting library - this project has no third-party dependencies anywhere, and a bar made of Unicode block characters doesn't need one either.

### ✅ What was added

- **`visualization.py`** (new module, mirrors the one-module-per-concern pattern of `budgets.py`/`strategy.py`): two pure functions, no I/O, no state.
  - `render_bar(label, fraction, display, width, label_width)` → one `"  label [████░░░░]   display"` line. `fraction` drives the fill and is clamped to `[0, 1]` for that purpose only - a genuinely over-100% value (an over-budget department) still draws a full bar, flagged with `!`, rather than silently clamping or corrupting the actual number. The caller always supplies its own formatted `display` string, so the same primitive serves percentages, `"4.0/5.0"` quality scores, and dollar amounts without the chart needing to know about any of them.
  - `bar_chart(rows)` → renders a list of `(label, fraction, display)` rows, one per line, in the order given (callers sort first). `label_width` is a floor, not a fixed width - it widens to fit the longest label in that particular chart so a longer name (e.g. "Engineering Manager") doesn't push its own bracket out of alignment with shorter ones in the same chart. Empty input renders `""`, not a stray blank line, so callers can splice it into a report unconditionally.
- **`performance.py`'s `generate_report()`** gained three new bar-chart sections, additive only (every existing line - `System Overview`, `Top Performers`, `Resource Overview`'s totals, `Over-Budget Departments` - is untouched, so nothing that read the old report as text breaks):
  - `Quality By Agent` - every agent's `avg_quality`, not just the existing top-3 text list, as bars against the 5.0 ceiling.
  - `Budget Utilization By Department` - every department with a budget, sorted worst-first, `${spent}/${allocated}`.
  - `Capacity Utilization By Department` - every *staffed* department (same "skip agent_count == 0" rule `CapacityManager.recommend_actions()` already uses), sorted worst-first.
- **`main_v2.py`'s `show_status()`** - the budget/capacity loop per department now renders two bars (budget, capacity) instead of one dense text line.

### 🧪 Validation

- `tests/test_visualization.py` (new): bar fill matches fraction exactly, zero/full clamping, an over-100% fraction draws a full bar marked with `!` instead of overflowing or crashing, `bar_chart()` preserves row order with one line each, and empty input is `""` not a blank line. Run twice back-to-back (pure/stateless, so identical both times).
- Full 30-file suite re-run clean, including `test_performance_resources.py` (asserts exact substrings like `"Budget Allocated: $1,000.00"` and `"Over-Budget Departments: qa_perf_over"` still appear - confirms the new sections were additive, not a rewrite) and `test_main_cli_core.py`'s `show_status` check.
- Verified live via the real CLI in an isolated temp dir (`submit` x2 → `process` → `status`/`report`): bars render correctly for both a normal and an over-100%-would-be case, and label alignment holds across differently-sized agent/department names.

### 📝 Next Steps

- No history is stored for any of these metrics - every bar is a current snapshot. A trend view (quality or spend over time) would need per-task timestamps persisted somewhere they aren't today; worth scoping separately rather than bolting onto this module.
- `strategy.py`'s reallocation proposals aren't visualized (e.g. a from→to flow) - lower priority than the above since `strategy` proposals are already itemized as text and only fire occasionally.

---

## 🐛 CHECKPOINT 32: AGENT PERFORMANCE "AVERAGES" WEREN'T AVERAGES

**Found while auditing `agent_state.py`'s `PerformanceMetrics`** - a second, separate metrics tracker that runs alongside `performance.py`'s `AgentMetrics` (the one `report` reads from). `PerformanceMetrics.update()` is what feeds `agent_state.metrics.avg_quality_score`/`avg_completion_time_hours`/`avg_cost_per_task`, which `task_executor_v2.py`'s `execute()` puts straight into every task's persisted `result["metrics"]` (written to `tasks.json` via `main_v2.py`'s `task["result"] = result`), and which is also what the delegation/decision logic in `agent_decisions.py` would read if it ranked on measured performance instead of just learned preference.

**The bug:** each average was computed as `(running_average + new_value) / 2` - not a mean. After a single `quality=5.0` task, `avg_quality_score` came out `2.5` (`(0.0 + 5.0) / 2`), 50% off the only data point that exists. Three tasks in a row at `quality=5.0` averaged to `3.75`, never converging on `5.0` no matter how many identical tasks ran - the formula permanently overweights old values and can never equal a constant input, let alone a real mean of varied ones.

`error_rate` had the mirror-image bug: it was only ever recomputed on a *failing* task (`(error_rate + 1) / tasks_completed`), so a success right after a failure left it stuck at the old (now stale) value instead of shrinking. Confirmed via a repro that isolates the staleness: fail, succeed, succeed, fail should read `2 errors / 4 tasks = 0.5` throughout the settling process; the old formula reported `1.0` after the failure-then-two-successes instead of the true `0.333`, silently *understating* an agent's real failure rate.

### ✅ Fix

`PerformanceMetrics.update()` (`agent_state.py`) now uses the standard incremental-mean formula (`avg += (new_value - avg) / n`) for all three averages - mathematically exact, doesn't need the full history stored (matching this dataclass's existing shape, unlike `performance.py`'s `AgentMetrics` which keeps a `quality_scores` list). Added a real `error_count` field so `error_rate` recomputes as `error_count / tasks_completed` on *every* update, not just failures.

**New test:** `tests/test_agent_state_metrics_average.py` - asserts a single task's average equals that task exactly (not half of it), that N identical values average to that value (not asymptotically approach it), that varied values match the true arithmetic mean, and that `error_rate` recomputes correctly across an interleaved fail/succeed/succeed/fail sequence. Run twice back-to-back (clean both times); full 29-file suite re-run clean afterward, including the pre-existing `test_agent_decisions.py` (whose `demo_performance_tracking()` exercises the same code path without asserting exact values, so it wasn't masking this).

---

## 🧹 CHECKPOINT 31: MOVED ALL TEST FILES INTO `tests/`

**User request:** all 28 `test_*.py` files were sitting in the repo root alongside the application code; moved them into a `tests/` directory and made that the permanent convention going forward.

### ✅ What changed

- `git mv test_*.py tests/` for all 28 files.
- Each moved file gained a small `sys.path` bootstrap right after its module docstring:
  ```python
  import os
  import sys
  sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
  ```
  Needed because `import budgets`/`main_v2`/etc. only resolve if the repo root is on `sys.path` — running `python3 tests/test_x.py` puts `tests/` there by default, not the repo root.
- The 4 files that compute `REPO_ROOT` to locate `config.json` for an isolated CLI test (`test_main_cli_core.py`, `test_cli_flag_parsing.py`, `test_negative_hours_validation.py`, `test_task_escalation_visibility.py`) now go up two directories (`tests/test_x.py` → repo root) instead of one.
- Relative `data/test_*.json` paths inside the tests are untouched and still correct — they're resolved against the current working directory (the repo root, since tests are invoked as `python3 tests/test_x.py` from there), not against the test file's own location.
- `README.md`'s Testing section updated to reflect the new location and document the bootstrap convention for new tests.
- Added `CLAUDE.md` to record this as a durable project convention (all test files belong in `tests/`, with the bootstrap snippet) so it survives across sessions rather than living only in this progress log.

**Verification:** full 28-file suite re-run clean from the new location (`for f in tests/test_*.py; do python3 "$f"; done`), plus a second idempotency pass on the 4 REPO_ROOT-adjusted files specifically. No test logic changed — only where files live and how they resolve imports/paths.

---

## 🐛 CHECKPOINT 30: `report` CRASHED ON ALL-ZERO-DURATION METRICS (A SIDE EFFECT OF CHECKPOINT 25's OWN FIX)

**Found while re-checking the consequences of checkpoint 25's own change** (allowing `--hours 0` as a legitimate estimate for a genuinely free/instant task): `performance.py`'s `get_system_metrics()`, `DepartmentMetrics.compute_from_agents()`, and `get_recommendations()` all computed averages with a `statistics.mean([a.X for a in agents if a.X > 0])` filter — apparently meant to skip agents with "no data yet" (whose metrics default to `0.0` before any task is recorded). That filter can't distinguish "no data" from "real data whose average happens to be exactly 0" — and once `--hours 0` became a legal, supported input, an agent whose only recorded task took 0 hours produces exactly that: a real, meaningful `avg_duration_hours` of `0.0`.

**Confirmed via a real repro:** `submit "free zero-hour task" --dept engineering --hours 0`, `process`, then `report` — crashed with an uncaught `statistics.StatisticsError: mean requires at least one data point`, because the one recorded agent's `avg_duration_hours` was exactly `0.0` and got filtered out, leaving `statistics.mean([])`.

**This was never just a crash risk — it was already silently wrong before checkpoint 25 too:** whenever *some* agents had a real zero value alongside others that didn't (rare before `--hours 0` was legal, but not impossible — e.g. `cost_per_task` can be a real `0.0` if a mocked LLM call used 0 tokens), the filter silently excluded the zero from the average, skewing every "system average"/"department average" upward without anyone knowing.

### ✅ Fix

Removed the `"> 0"` filter everywhere it appeared (7 spots across `get_system_metrics()`, `compute_from_agents()`, and `get_recommendations()`). This is safe unconditionally: `AgentMetrics` entries are only ever created inside `record_task()`, immediately followed by `.update()` (which increments `tasks_completed` to at least 1) — so every agent reachable in these functions already has real recorded data, and the filter was never actually telling "no data" apart from "zero average"; it only ever wrongly excluded the latter.

**New test:** `test_performance_zero_average_crash.py` — records an agent with an all-zero duration/cost and confirms `generate_report()`/`get_system_metrics()`/`get_recommendations()` no longer crash; separately confirms a mixed zero-and-nonzero pair of agents now averages correctly (`(0+4)/2 = 2.0`, not `4.0` from only counting the nonzero one) for both the system-wide and department-level aggregates. Run twice back-to-back (clean both times); full 28-file suite re-run clean afterward, including the pre-existing `test_performance.py`/`test_performance_resources.py`. Verified live via the real CLI: the exact repro sequence that used to crash `report` now prints a correct report.

---

## 🐛 CHECKPOINT 29: `workflow complete` WAS NOT IDEMPOTENT - DOUBLE BILLING ON A REPEAT CALL

**Found while probing workflow CLI idempotency** — the same class of bug fixed for `get_next_step()` back in checkpoint 21 (calling it twice re-attempted a reservation and wrongly blocked a healthy step), but this time in `execute_step()`: calling `workflow complete <instance> <step>` a *second* time on a step that was already `COMPLETED` re-ran the department's task through the executor all over again. `complete_step()` just overwrote `step_results[step_id]` with the new result, with no check that the step was already done.

**Confirmed via a real repro:** `workflow start bug_fix`, `workflow next`, then `workflow complete <iid> triage` three times in a row. Support's `budget.spent` went from the correct `$180` (one real execution) to `$360` after a second call — a full second charge for work that had already been billed, plus a second round of workload/performance-metric increments on the department's agent, for a step the workflow itself still only counted once in its progress percentage.

### ✅ Fix

`WorkflowEngine.execute_step()` (`workflows.py`) now checks `instance.step_status.get(step_id)` before touching the executor: if it's already `COMPLETED` or `APPROVED`, it returns `True` immediately without re-running anything or re-billing — the same "idempotent no-op for already-done work" shape as the earlier `get_next_step()` fix.

**New test:** `test_workflow_execute_step_idempotent.py` — a `CountingExecutor` that tracks real invocations; asserts calling `execute_step()` three times on the same step only executes once, and that an already-`APPROVED` step is likewise skipped. Run twice back-to-back (clean both times); full 27-file suite re-run clean afterward. Verified live via the real CLI: three `workflow complete` calls on the same step leave `budget.spent` at $180, not $540.

---

## 🐛 CHECKPOINT 28: WORKFLOW STEPS HAD THE SAME "ESCALATED = COMPLETED" BUG

**Direct follow-up to checkpoint 27**, closing the gap explicitly flagged as left for later: `WorkflowEngine.execute_step()` had the identical hole as `TaskExecutor.execute()`/`process_tasks()` (now fixed), just one layer up. It called `executor.execute(...)` and then unconditionally `self.complete_step(instance_id, step_id, result)` — marking the step `COMPLETED` even when the executor's result said `status == "escalated"`. Confirmed via the same repro used to discover checkpoint 27: drain a department's budget, `workflow start bug_fix`, `workflow complete <iid> triage` — the step was marked `COMPLETED` with a `step_result` whose own `analysis` field read "Escalated, not executed: Insufficient budget...".

### ✅ Fix

`WorkflowEngine.execute_step()` (`workflows.py`) now checks the executor's result for `status == "escalated"` before completing the step. If escalated, it:
- Stores the result in `step_results` anyway (so the reason is visible via `workflow status`)
- Leaves the step `IN_PROGRESS` rather than `COMPLETED` — so `get_next_step()`'s existing already-in-progress short-circuit (from checkpoint 21) keeps handing back the same undone step instead of the workflow silently advancing past it
- Sets `instance.status = WorkflowStatus.ESCALATED` and a clear `instance.error`
- Returns `False`, same as the existing "instance/step not found" failure path

`main_v2.py`'s `workflow_complete()` now distinguishes the two `False` cases with a real message: `⚠ Step '<id>' escalated, not completed: <reason>` when the instance is genuinely escalated, vs. the original "check the instance/step id" message for an actual lookup failure.

**New test:** `test_workflow_execution_escalation.py` — a `FakeExecutor` (same pattern as the pre-existing `test_workflow_execution.py`) scripted to return an escalated result; asserts `execute_step()` returns `False`, the step stays `IN_PROGRESS` (not `COMPLETED`), `instance.status` becomes `ESCALATED` with a clear error, the escalated result is still recorded for visibility, `get_next_step()` keeps returning the same undone step on a re-check, and a normal (non-escalated) result still completes the step as before. Run twice back-to-back (clean both times); full 26-file suite re-run clean afterward, including the pre-existing `test_workflow_execution.py`/`test_workflow_idempotent_advance.py`. Verified live via the real CLI (`workflow start` → drained-budget `workflow complete` → `workflow status`) that the step now correctly shows `escalated`/`in_progress` instead of a false `completed`.

---

## 🐛 CHECKPOINT 27: BUDGET/CAPACITY ESCALATIONS WERE SILENTLY REPORTED AS "COMPLETED"

**The most significant bug found this session.** Found while auditing the bridge between `TaskExecutor` and the budget/capacity gating that checkpoints 2 and 4 added to `DepartmentHeadAgent.run()` — that gating can legitimately decide *not* to do a task (insufficient budget, no capacity, decision engine escalates) and returns `status="escalated", approved=False` instead of doing the work. `TaskExecutor.execute()` threw all of that away and unconditionally built `{"summary": f"{dept} team completed task in {duration}s", ...}` with no `status`/`approved` key at all, no matter what `agent.run()` actually returned.

Two real call sites trusted that fabricated cheerfulness:
- **`main_v2.process_tasks()`** (both the parallel and — worse — the *sequential* path) decided "completed" vs "failed" by checking `"error" not in result`. That key is only ever set when a worker thread genuinely crashes (`execute_parallel`'s `except Exception`). A department that declined a task for a real, working-as-designed business reason was printed `✓ Task ... completed` and permanently written into `tasks.json` as `"status": "completed"` — indistinguishable from a task the system actually did. The sequential branch was even worse: it marked every task completed with **no check at all**.
- **`workflows.py`'s `execute_step()`** has the identical hole (confirmed via repro: draining a department's budget, then running `workflow_complete` on a step owned by that department marks the step `COMPLETED` with a step_result whose own `analysis` field says "Escalated, not executed..."). Left as a follow-up for a future checkpoint — this one closes the more commonly hit gap in the plain task queue that `process`/`list`/`show`/`status` all read from.

**Confirmed with a concrete repro:** drained a department's budget to $0, ran a task through it via `TaskExecutor.execute()` directly, and via the full `submit` → `process` → `list`/`show` CLI pipeline — every layer reported `✓ ... completed` despite the department having explicitly declined the work and never touching the LLM, the workload counters, or performance metrics.

### ✅ Fix

- **`task_executor_v2.py` `TaskExecutor.execute()`** now passes through the real `status` (default `"completed"` for callers/paths that never escalate) and `approved` from the agent's result, and builds an honest `summary` (`"... escalated task after Xs: <reason>"` instead of `"... completed task in Xs"`) and a matching `task_execute_end` event.
- **`main_v2.py`** adds `_task_status_for_result()` (maps a result to `"failed"` on a real `"error"` key, `"escalated"` on `status == "escalated"`, else `"completed"`) and `_print_task_result()`, used by both the parallel and sequential branches of `process_tasks()` — so a declined task is now recorded as `"escalated"`, shown with a `⚠` marker and the real reason, and never confused with either a genuine completion or a crash.

**New test:** `test_task_escalation_visibility.py` — unit-level checks that `execute()`/`execute_parallel()` propagate `status`/`approved` correctly (both the escalated and the normal-completion case, plus a mixed-batch parallel run), and two full CLI-level checks (`process_tasks(parallel=True)` and `parallel=False`) that a task submitted against a drained department ends up `"escalated"` in `tasks.json`, not `"completed"`. Run twice back-to-back (clean both times); full 25-file suite re-run clean afterward. Verified live end-to-end via the real CLI in an isolated temp dir: `submit` → `process` → `list` → `show` all correctly show `escalated` for an unaffordable task.

---

## 🐛 CHECKPOINT 26: MALFORMED CLI FLAGS CRASHED WITH RAW TRACEBACKS

**Found immediately after checkpoint 25**, while re-checking the same CLI parsing code the negative-hours fix touched: `submit "test" --hours` (flag as the last argument, no value), `submit "test" --dept` (same), and `submit "test" --hours abc` (non-numeric value) all raised an uncaught `IndexError`/`ValueError` and dumped a raw Python traceback to the user instead of a usage message. `list --status` (no value) had the identical hole. Root cause in all four: `sys.argv[sys.argv.index(flag) + 1]` assumes the flag is never last and that `float()` on its value never fails.

### ✅ Fix

Added a shared `_flag_value(flag)` helper in `main_v2.py` (module-level, used by both the `submit` and `list` CLI handlers) that:
- Bounds-checks `index + 1` against `len(sys.argv)` instead of indexing blindly
- Treats a value that itself starts with `--` as "no value supplied" (so `submit "test" --dept --hours 5` reports `--dept requires a value` instead of silently setting `dept="--hours"`)
- Returns `(value, ok)` so each call site can print a clean `✗ <flag> requires a value` and return, rather than letting the exception propagate

`--hours`'s `float()` conversion is now wrapped in a `try/except ValueError` with its own clean message (`✗ --hours must be a number, got 'abc'`).

**New test:** `test_cli_flag_parsing.py` — drives `main_v2.main()` directly with crafted `sys.argv` for all five malformed-flag shapes plus a well-formed control case, asserting no exception escapes and the expected message prints. Run twice back-to-back (clean both times); full 24-file suite re-run clean afterward. Verified live via the real CLI in an isolated temp dir for every case above.

---

## 🐛 CHECKPOINT 25: NEGATIVE `--hours` COULD MANUFACTURE BUDGET OUT OF THIN AIR

**Found while probing `main_v2.py`'s CLI with edge-case inputs** (a new review angle after several checkpoints of concurrency-bug hunting): `submit "test" --dept engineering --hours -5` was accepted silently — `✓ Task 0001 submitted to ENGINEERING (est. -5.0h)`.

**Why this mattered, not just cosmetic:** that `-5.0` flows straight into `task_executor_v2.py`'s budget check as `amount = estimated_hours * self.cost_per_hour` (a negative number), which reaches `BudgetManager.request_expense()`. `DepartmentBudget.can_afford()` is `amount <= available()`, which any negative amount trivially satisfies, and then `budget.spent += amount` *decreases* recorded spend instead of increasing it. Submitting enough negative-hours tasks could drive a department's `spent` arbitrarily negative — manufacturing budget capacity rather than consuming it, and corrupting every downstream utilization/report figure built on `spent`. `BudgetManager.reserve_funds()` → `DepartmentBudget.reserve()` had the identical hole on the reservation path used by workflow approval gates.

### ✅ Fix — three layers, innermost is the one that actually matters

1. **`budgets.py` (the real fix)** — `BudgetManager.request_expense()` and `reserve_funds()` now reject `amount < 0` outright, before touching any budget, regardless of what fed them the bad number. This is the actual money-mutation boundary, so it's the layer that protects the invariant no matter which caller (CLI today, anything else tomorrow) gets it wrong.
2. **`main_v2.py` `submit_task()`** — rejects a negative `estimated_hours` up front with a clear `✗ estimated_hours must be >= 0, got X` message and returns `None` instead of queuing the task, so any direct caller (not just the CLI) is covered.
3. **`main_v2.py` CLI `--hours` parsing** — rejects a negative value immediately with a usage-style error, before ever calling `submit_task()`, for the fastest/clearest feedback at the actual point of bad input.

Zero hours remains valid (a legitimately free/instant task) — only negative values are rejected.

**Also checked, decided not to fix:** `submit ""` (empty description) is accepted and routed to the default department with a 1.0h estimate. Doesn't corrupt any state — just a minor UX gap, not a bug — so left alone rather than adding validation nothing actually needs.

**New test:** `test_negative_hours_validation.py` — covers `submit_task()` rejecting negative hours (task not queued), zero/positive hours still working, the CLI `--hours -5` path being rejected before any file write, and `BudgetManager.request_expense()`/`reserve_funds()` rejecting negative amounts directly with `spent`/`reserved` left untouched. Run twice back-to-back to confirm no accumulation; full 23-file test suite (all pre-existing tests plus this one) re-run clean afterward. Verified live via the real CLI in an isolated temp dir: `--hours -5` is rejected and never appears in `list`, while `--hours 0` and `--hours 5` both queue normally.

---

## 🎯 PHASE 3 FOLLOW-UP: WIRE BUDGETS & CAPACITY INTO TASK EXECUTION

**Summary:** Yesterday's `budgets.py` was a standalone, tested module — nothing in the execution path actually called it, and `DepartmentHeadAgent.decide_on_task()` (from Phase 1) was defined but never invoked from `run()`. Today closes that gap: department heads now check capacity, run the decision engine, and clear a real budget check *before* doing (and billing) any work, instead of executing unconditionally.

### ✅ What Changed

**`task_executor_v2.py` — `DepartmentHeadAgent`**
- `run()` now, before touching the LLM:
  1. Takes a `capacity_manager.snapshot()` of the department and emits it as a `capacity_check` event (informational for now — no cross-department rerouting yet, but a stretched-thin department now shows up in traces)
  2. Calls `decide_on_task()` (previously defined, never called) and short-circuits to an `escalated` result — no LLM call, no spend — if the decision engine can't find anyone to do the work
  3. If the decision requires approval, calls `budget_manager.approve_decision()` (the bridge added yesterday) against the department's real budget; a denial escalates the same way, without spending anything
- Added `cost_per_hour` (default $100) as a constructor param so the estimated cost of approval-requiring work is configurable per agent
- `decide_on_task()` now also returns the raw `agent_decisions.DecisionResult` (`raw_decision` key) so `run()` can feed it straight into `budget_manager.approve_decision()`
- Constructor now calls `budget_manager.ensure_allocated(department, ...)` to seed a starting budget from `config.json` on first use

**`departments.py`**
- Added `DepartmentManager.get_monthly_budget(department)`, reading the `monthly_budget` field added to `config.json` yesterday (falls back to $10,000 if unset), mirroring the existing `get_staff_count()`

**`budgets.py`**
- Added `BudgetManager.ensure_allocated()`: allocates a starting budget only if the department doesn't have one yet, so re-running the system doesn't reset a period's tracked spend every time an agent is constructed

**`test_resource_gating.py` (new)** — four scenarios, all passing:
1. A normal short task executes without needing approval (no budget check happens at all)
2. Every run emits a `capacity_check` event with department utilization
3. A task big enough to require approval, against a healthy budget, executes and the budget shows the spend
4. The same task against a budget that can't afford it: escalates, `$0` spent, no LLM call made — the gate actually blocks work rather than just logging a warning

### 🔧 Design Decisions

- **Escalation is a real short-circuit, not a warning.** Both the "no available delegate" and "budget denied" paths return before the workload counter is incremented or the LLM is called — the point of yesterday's budget module was to make spend preventable, not just visible after the fact.
- **Approval-gated cost only, for now.** Budget is only drawn on when `decision.approval_required` is true (large/complex tasks). Routine tasks still run for free in this model. Metering the actual per-task LLM cost against budget regardless of approval level is a reasonable next step but a separate change — didn't fold it in to keep today's diff reviewable.
- **Capacity is observational only.** `capacity_check` is emitted every run but nothing yet reroutes work away from an over-capacity department — there's no cross-department task handoff in `TaskExecutor` to reroute *to*. Recording it now means the data needed for that decision already exists in traces once handoff exists.
- **Test data hygiene.** `test_resource_gating.py` uses fresh `qa_*` department names via the *shared* `agent_state_registry`/`budget_manager` singletons (since `DepartmentHeadAgent` doesn't take a registry override), so after running it I reverted `data/agent_states.json` to HEAD and deleted the freshly-created `data/budgets.json` rather than committing test fixtures into shared state.

### ✅ Validation

- `python -m py_compile` clean on all `.py` files
- `test_resource_gating.py`: all 4 scenarios pass
- Re-ran `test_agent_decisions.py`, `test_performance.py`, `test_workflows.py`, `test_budgets.py`: all still pass
- Re-ran `test_resource_gating.py` a second time from a fully cleaned state to confirm it's reproducible, not order-dependent on leftover files

### 📝 Next Steps

- Meter actual LLM/labor cost against budget on every task, not just approval-gated ones
- Use an over-capacity `capacity_check` to actually redirect work (once `TaskExecutor` supports cross-department handoff) instead of just logging it
- Wire the same `reserve_funds()`/`confirm_reservation()` flow into `workflows.py`'s existing "Budget Approval" step
- Give `DepartmentHeadAgent` an injectable registry (like `test_budgets.py`'s isolated `AgentRegistry`) so integration tests don't have to touch shared state at all

### 📂 Files Modified

- `task_executor_v2.py` (capacity/decision/budget gating in `DepartmentHeadAgent.run()`)
- `departments.py` (added `get_monthly_budget()`)
- `budgets.py` (added `BudgetManager.ensure_allocated()`)
- `test_resource_gating.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 SAME-DAY FOLLOW-UP: BUDGET-GATED WORKFLOW APPROVAL STEPS

**Summary:** Second checkpoint today. The task-execution gap above is closed, but `workflows.py`'s "Budget Approval" step was still just a label — `approve_step()` never touched money, and `StepStatus.BLOCKED`/`WorkflowStatus.ESCALATED` were defined in the enums but never actually assigned anywhere. Wired the same `budgets.py` reserve/confirm/cancel flow into the workflow engine so an approval-gated step with a real cost can't silently proceed past a department that can't afford it.

### ✅ What Changed

**`workflows.py`**
- `WorkflowStep` gains `estimated_cost` (default `0.0`, so existing approval steps with no cost are unaffected) and `budget_department` (defaults to `owner_department` via new `budget_dept()` helper) — lets a step be *owned* by one department (e.g. `finance`, who approves) while its cost is funded from another's budget (e.g. `engineering`, who actually pays for the work)
- `WorkflowEngine.get_next_step()`: before advancing into a step that `requires_approval` and has `estimated_cost > 0`, it seeds the department's budget from `config.json` (`budget_manager.ensure_allocated`, same helper `task_executor_v2.py` uses) and calls `reserve_funds()`. If the department can't afford it, the step is marked `BLOCKED` and the workflow `ESCALATED` — both enum values existed since Phase 2 but were dead code until now — and `get_next_step()` returns `None` instead of handing back a step no one can fund
- `WorkflowEngine.approve_step()`: on approval, `confirm_reservation()` converts the hold into real logged spend; on rejection, `cancel_reservation()` releases it back to the department instead of leaving it stuck as a phantom hold
- `create_feature_request_workflow()`: gave the "Design Specification" step a real `$3,000` cost against `design`'s budget, and "Budget Approval" a `$15,000` cost that's owned by `finance` but funded from `engineering`'s budget — a concrete example of the owner/funder split

**`test_workflow_budget.py` (new)** — four scenarios, all passing:
1. An affordable step reserves on advance, then approval commits the reservation to spend
2. A rejected step releases its reservation rather than spending it
3. A step costing more than the department can afford blocks (`StepStatus.BLOCKED`) and escalates the workflow (`WorkflowStatus.ESCALATED`) without touching the budget at all
4. A step owned by one department but funded by another's budget reserves/spends against the *funding* department, not the owner

### 🔧 Design Decisions

- **Reservation happens on advance, not on approval.** If the hold were only taken at `approve_step()` time, two different steps (or a step and some other spend) could both "pass" a check against the same uncommitted dollars in the window between a step starting and being approved — the exact race yesterday's `DepartmentBudget.reserved` was built to prevent. Reserving as soon as the engine hands out the step closes that window here too.
- **Backward compatible by construction.** `estimated_cost` defaults to `0.0`, so every existing workflow step (including "Engineering Estimate," "Implementation," "Launch," and the entire `bug_fix` template) is completely untouched — the existing `test_workflows.py` suite runs unmodified and unaffected, it just now also does a real `$3,000` reserve/confirm cycle against `design`'s budget under the hood for its "Design Specification" step.
- **Owner vs. funder is a real distinction, not just plumbing.** A CEO/finance sign-off step approves spend, it doesn't source it — modeling `budget_department` separately means the reservation lands on the department whose money actually leaves, which is what an org chart looks like in practice.
- **No auto-retry on BLOCKED.** A blocked step stays blocked; nothing currently re-attempts it once budget frees up. That's an intentional scope cut, not an oversight — see Next Steps.

### ✅ Validation

- `python -m py_compile` clean on all `.py` files
- `test_workflow_budget.py`: all 4 scenarios pass
- Re-ran the full suite (`test_agent_decisions.py`, `test_performance.py`, `test_workflows.py`, `test_budgets.py`, `test_resource_gating.py`, `test_workflow_budget.py`): all still pass, including `test_workflows.py`'s existing walk through the now-budget-gated "Design Specification" step
- Re-ran `test_workflow_budget.py` again from a fully cleaned state to confirm reproducibility

### 📝 Next Steps

- A `resume_step()`/retry path for `BLOCKED` steps once budget frees up (currently they stay stuck)
- Give the `bug_fix` workflow's "Verification" step a real cost too, now that the plumbing exists
- Surface `WorkflowStatus.ESCALATED` instances somewhere a human/CEO agent would actually see them (today it's just instance state, no notification)
- The cross-cutting item from yesterday still stands: meter actual per-task LLM/labor cost against budget, not just approval-gated estimates

### 📂 Files Modified

- `workflows.py` (budget reserve/confirm/cancel wired into `get_next_step()`/`approve_step()`, new `WorkflowStep` fields)
- `test_workflow_budget.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 THIRD CHECKPOINT TODAY: ROUTINE TASKS ARE NO LONGER FREE

**Summary:** Both checkpoints above only drew from the budget on the *approval-required* path — a routine task with `estimated_hours` under the ~16h/complexity threshold ran for free, no matter how many of them a department processed. That understated cost and meant a department's budget could never actually run out from ordinary work, only from big one-off asks. Closed that.

### ✅ What Changed

**`task_executor_v2.py`**
- `DepartmentHeadAgent.run()`: when a decision does *not* require approval, it now calls `budget_manager.request_expense()` directly for `estimated_hours * cost_per_hour`, the same way the approval path already called `approve_decision()`. Both paths now emit the same `budget_check` event (with an `approval_required` flag added so traces can tell them apart) and escalate the same way on denial.
- Net effect: **every** executed task costs something and can be blocked by a fully depleted budget, not just the large/complex ones.

**`test_resource_gating.py`**
- Renamed/updated scenario 1 to assert the (small) spend that now happens even without approval, and that it emits exactly one `budget_check` event with `approval_required: False`
- Added scenario 5: a department with less money than a single hour of labor costs escalates a routine task with `$0` spent — the gate blocks *before* work starts, it doesn't run first and fail to bill after
- Fixed a real bug this surfaced: scenario 1 originally didn't call `budget_manager.allocate()` before running, so on a second local run it read the department's already-spent budget back from `data/budgets.json` and the hardcoded `assert budget.spent == 100` failed — spend had accumulated to `$200`. All budget-asserting scenarios now explicitly `allocate()` a fresh starting budget so they're safe to run repeatedly against the persisted (and, day-to-day, intentionally *not* reset) global `budget_manager`.

### 🔧 Design Decisions

- **Same event, one new field, not a second event type.** Adding `approval_required` to the existing `budget_check` payload keeps a single place to look at trace time instead of two similar-but-different event types for what's conceptually one check.
- **This test bug is a real lesson about the shared singleton.** `budget_manager`/`agent_state_registry` persist to disk and are shared across every process in this repo (by design — it's how the system remembers spend/relationships between CLI invocations). Any test that asserts an absolute spend value against a department name must `allocate()` it first; asserting deltas or using an `ensure_allocated`-seeded fresh name isn't enough on its own if a previous run already touched that name.

### ✅ Validation

- `python -m py_compile` clean on all `.py` files
- `test_resource_gating.py` run twice back-to-back from the same un-reset `data/budgets.json` (i.e. the realistic case) to confirm the fix actually makes it idempotent, not just clean-slate-passing
- Full suite (`test_agent_decisions.py`, `test_performance.py`, `test_workflows.py`, `test_budgets.py`, `test_resource_gating.py`, `test_workflow_budget.py`): all pass

### 📝 Next Steps

- A `resume_step()`/retry path for `BLOCKED` workflow steps once budget frees up
- Give the `bug_fix` workflow's "Verification" step a real cost too
- Surface `WorkflowStatus.ESCALATED` / a depleted department budget somewhere a human would actually see it (today it's only in-process state and trace events)
- Add a spend/capacity view to `performance.generate_report()` so one report covers quality, cost, and resource utilization together

### 📂 Files Modified

- `task_executor_v2.py` (non-approval tasks now draw from budget too)
- `test_resource_gating.py` (new scenario + accumulation-bug fix)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 FOURTH CHECKPOINT TODAY: BUDGET & CAPACITY IN THE PERFORMANCE REPORT

**Summary:** Quality, cost, budget, and capacity have been three separate, unconnected stories all day: `performance.generate_report()` only ever showed quality/cost/success metrics, with no visibility into what any of it actually cost against a real budget or how staffed each department was. This was called out as a next step in both of today's earlier checkpoints. Closed it.

### ✅ What Changed

**`performance.py`**
- Added `PerformanceAnalytics.get_resource_summary(budgets=None, capacity=None)`: pulls `organization_summary()` and `over_budget_departments()` from a `BudgetManager`, and `organization_utilization()`/`recommend_actions()` from a `CapacityManager`. Defaults to the shared global `budget_manager`/`capacity_manager` (the same singletons `task_executor_v2.py` and `workflows.py` already draw from), but takes injected instances too.
- `generate_report()` now takes the same optional `budgets`/`capacity` params and appends a "Resource Overview" section (allocated/spent/reserved/available, capacity utilization, an over-budget-departments flag, and any capacity recommendations) — but only when something has actually been allocated, so a fresh system's report doesn't show an empty, confusing section.

**`test_performance_resources.py` (new)** — three scenarios, all passing:
1. `get_resource_summary()` reflects whatever `BudgetManager`/`CapacityManager` it's given (injected, not the global singletons)
2. `generate_report()` renders the resource section, including the over-budget flag, when a department has real spend
3. The section is cleanly omitted when nothing's been allocated yet, while the rest of the report still renders

### 🔧 Design Decisions

- **Optional injection, not a required dependency.** `get_resource_summary()`/`generate_report()` default to the global singletons so existing callers (`analytics.generate_report()` with no args) don't change behavior, but accept overrides so tests don't have to touch shared state — the exact "injectable dependency" gap flagged as a next step after the very first `budgets.py` checkpoint two days ago, generalized here instead of only fixed for `DepartmentHeadAgent`.
- **Fully isolated test, this time.** Every earlier test today used the shared global registries/managers for at least one department and needed manual cleanup (`git checkout -- data/agent_states.json`, deleting stray `data/budgets.json`) afterward. `test_performance_resources.py` is the first one that touches *zero* shared state — three isolated `data_file`s for `BudgetManager`, `AgentRegistry`, and `PerformanceAnalytics` each, verified idempotent by running it twice back-to-back with no cleanup in between.
- **Guarded, not unconditional.** The section only appears once `total_allocated > 0` — showing "$0.00 allocated, 0% utilized" on every report before anyone's configured budgets would just be noise.

### ✅ Validation

- `python -m py_compile` clean on all `.py` files; `import performance` confirmed no circular import with `budgets.py`
- `test_performance_resources.py`: all 3 scenarios pass, run twice back-to-back with no cleanup between runs (fully isolated, so no accumulation possible)
- Full suite (`test_agent_decisions.py`, `test_performance.py`, `test_workflows.py`, `test_budgets.py`, `test_resource_gating.py`, `test_workflow_budget.py`, `test_performance_resources.py`): all pass

### 📝 Next Steps

- Apply the same injectable-dependency pattern to `DepartmentHeadAgent` (registry) so `test_resource_gating.py` and `test_workflow_budget.py` can stop touching shared state too
- A `resume_step()`/retry path for `BLOCKED` workflow steps once budget frees up
- Give the `bug_fix` workflow's "Verification" step a real cost too
- Wire `get_resource_summary()`/the new report section into `main_v2.py`'s CLI `status` command so it's reachable without writing a script

### 📂 Files Modified

- `performance.py` (`get_resource_summary()`, resource section in `generate_report()`)
- `test_performance_resources.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 FIFTH CHECKPOINT TODAY: CLI ACCESS + A REAL ANALYTICS-WIRING GAP

**Summary:** Everything built today lived behind test scripts - there was no way to see budget, capacity, or the new resource report through the actual CLI (`main_v2.py`). Wiring that in surfaced a second, more fundamental gap while validating it end-to-end: `performance.analytics.record_task()` - the whole point of Phase 4 - was defined but **never called from anywhere**. Running real tasks through the CLI updated `agent_state`'s own per-agent metrics but never told `PerformanceAnalytics` a single task had happened, so `report`'s "Total Tasks" was always `0` no matter how much work ran. Fixed both.

### ✅ What Changed

**`main_v2.py`**
- `show_status()` now prints a "Budget & Capacity" section per department (spent/allocated, utilization, capacity slots used) plus an over-budget flag, instead of only ever showing task counts
- Added a `report` command that prints `performance.analytics.generate_report()` - the single quality+cost+budget+capacity view built earlier today, now reachable without writing a script

**`task_executor_v2.py`**
- `DepartmentHeadAgent.run()` now calls `analytics.record_task()` right alongside the existing `self.agent_state.record_performance()` call, using the same quality/duration/cost/success values. An escalated task (no work done) still correctly records nothing.

**`test_analytics_wiring.py` (new)** — three scenarios, all passing and idempotent (verified by running twice back-to-back):
1. A completed task increments that agent's `AgentMetrics.tasks_completed` in `performance.analytics`
2. An escalated task (budget denied) records nothing - no phantom "completed" work for something that never ran
3. `generate_report()`'s System Overview reflects tasks recorded this way

### 🔧 How This Was Found

Validating the new `report` CLI command end-to-end (not just unit tests) against a temp working directory: after `submit` + `process`-ing two real tasks, `report` showed `Total Tasks: 0`. That's the kind of gap a unit test written against the same blind spot wouldn't have caught - the fix came from actually running the feature, per the "test in a browser/CLI, not just the test suite" principle.

### 🔧 Design Decisions

- **Isolated CLI validation, not a repo-polluting one.** Every path `main_v2.py` touches (`config.json`, `data/tasks.json`, `data/agent_states.json`, `data/budgets.json`) is relative to the process's *working directory*, not the script's location - so `submit`/`process`/`report` were exercised from a throwaway temp directory (with `config.json` copied in) rather than against the real committed `data/tasks.json`, which already had genuine task history in it.
- **Record the same numbers, don't recompute them.** `analytics.record_task()` is called with the exact same `quality_score`/`duration`/`mock_cost`/`success` values already computed for `agent_state.record_performance()`, so the two metrics systems can't silently disagree about what happened in a given run.

### ✅ Validation

- `python -m py_compile` clean on all `.py` files
- End-to-end CLI run in an isolated temp directory: `submit` x2 → `process` → `status` (shows real budget/capacity per department) → `report` (showed `Total Tasks: 0` before the fix, `Total Tasks: 2` after)
- `test_analytics_wiring.py`: all 3 scenarios pass, run twice back-to-back to confirm idempotency
- Full suite (all 8 test files including today's five checkpoints): all pass

### 📝 Next Steps

- `avg_turnaround_time` in the report is currently near-zero because mock-mode LLM calls are instant wall-clock time, not the task's real `estimated_hours` - worth deciding which of the two "duration" concepts (wall-clock vs. business estimate) `performance.py` should actually track
- A `resume_step()`/retry path for `BLOCKED` workflow steps once budget frees up
- Give the `bug_fix` workflow's "Verification" step a real cost too
- Apply the injectable-dependency pattern (used for `PerformanceAnalytics.generate_report()` today) to `DepartmentHeadAgent` so its own tests can stop touching the shared global registries

### 📂 Files Modified

- `main_v2.py` (`status` shows budget/capacity, new `report` command)
- `task_executor_v2.py` (`run()` now calls `analytics.record_task()`)
- `test_analytics_wiring.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 SIXTH CHECKPOINT TODAY: DURATION METRICS WERE MEASURING THE WRONG THING

**Summary:** The previous checkpoint's own "Next Steps" flagged this immediately: `run()` recorded `time.time() - start` (real wall-clock time of a mock LLM call - milliseconds) as a task's "duration" in both `agent_state` and `performance.analytics`, regardless of whether the task represented 1 hour or 40. That makes `avg_turnaround_time`, `get_top_performers("speed")`, and the `workload_rebalance`/`skill_gap` recommendations in `performance.py` permanently dead code - none of them could ever see anything but near-zero.

### ✅ What Changed

**`task_executor_v2.py`**
- `DepartmentHeadAgent.run()` now records `effort_hours = estimated_hours` (the same business-hours estimate the budget check upstream already priced the task at) as the task's duration in both `agent_state.record_performance()` and `analytics.record_task()`, instead of the wall-clock `time.time() - start` of the mock LLM call
- The real wall-clock `duration` is kept exactly as before for the `agent_complete` trace event and `TaskExecutor.execute()`'s own timing - this is about what gets recorded as *business* effort in the analytics layer, not about removing wall-clock tracing

**`test_effort_metrics.py` (new)** — two scenarios, both passing and idempotent:
1. A task estimated at 6 hours records `avg_duration_hours == 6.0`, not a fraction of a millisecond - while the `agent_complete` event still separately shows the real (sub-second) wall-clock time of the mock call
2. Three consecutive 12-hour tasks push `avg_duration_hours` over the `workload_rebalance` threshold (`> 8`) and the recommendation actually fires - previously impossible since `avg_duration_hours` could never exceed a fraction of a second in mock mode

### 🔧 Design Decisions

- **One duration concept per purpose, not one number doing two jobs.** Wall-clock time answers "how long did the system take to process this" (ops/tracing question); business-hours effort answers "how much work did this represent" (capacity/workload question). Conflating them meant the wall-clock answer wasn't wrong for tracing, but silently broke every business-facing metric derived from it. This mirrors the cost model already in place: cost = `estimated_hours * cost_per_hour`, so duration = `estimated_hours` keeps the two consistent.
- **Idempotent by construction, again.** Both new test scenarios use a task whose `estimated_hours` never varies across repeated runs against the department name, so the running average stays exactly `6.0`/`12.0` no matter how many times the test has run before - no need for delta-based assertions this time.

### ✅ Validation

- `python -m py_compile` clean
- `test_effort_metrics.py`: both scenarios pass, run twice back-to-back to confirm idempotency
- Full suite (all 9 test files now, including today's six checkpoints): all pass

### 📝 Next Steps

- A `resume_step()`/retry path for `BLOCKED` workflow steps once budget frees up
- Give the `bug_fix` workflow's "Verification" step a real cost too
- Apply the injectable-dependency pattern to `DepartmentHeadAgent` so its own tests can stop touching the shared global registries
- `TaskExecutor.execute_parallel()` doesn't pass `estimated_hours` through at all (always defaults to `1.0`) - CLI-submitted tasks never get a real business-hours estimate unless a future change routes one in from task metadata

### 📂 Files Modified

- `task_executor_v2.py` (duration metrics now record business effort hours, not wall-clock time)
- `test_effort_metrics.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 SEVENTH CHECKPOINT TODAY: ESTIMATED HOURS NEVER LEFT THE CLI

**Summary:** The previous checkpoint fixed how `DepartmentHeadAgent.run()` records `estimated_hours` once it has one - but nothing ever gave it one. `TaskExecutor.execute()`/`execute_parallel()` never accepted or passed through an `estimated_hours` argument, so every task processed by `main_v2.py process` silently used `run()`'s default of `1.0h`, and `submit_task()` had no way to specify anything else. Every task ever submitted through the actual CLI was billed and measured identically regardless of real size. Closed the whole path end to end.

### ✅ What Changed

**`task_executor_v2.py`**
- `TaskExecutor.execute(department, task_description, estimated_hours=1.0)`: now passes `estimated_hours` through to `agent.run()` instead of dropping it
- `TaskExecutor.execute_parallel()`: now accepts `(department, description)` *or* `(department, description, estimated_hours)` tuples - a bare 2-tuple still defaults to `1.0h`, so this is backward compatible

**`main_v2.py`**
- `submit_task()` takes `estimated_hours` and stores it on the task record; the `submit` command gained a `--hours N` flag (defaults to `1.0`)
- `process_tasks()` reads each task's stored `estimated_hours` (via `.get(..., 1.0)`, so tasks submitted before this change still work) and passes it through on both the parallel and sequential paths

**`test_executor_hours_threading.py` (new)** — three scenarios, all passing and idempotent:
1. `execute()` with `estimated_hours=5.0` bills exactly `5h * $100/hr = $500`
2. `execute_parallel()` bills each task in a batch for its *own* hours (`2h` and `3h` tasks together cost `$500`, not `2 * default`)
3. A bare `(department, description)` 2-tuple still defaults to `1.0h` - confirms the extension didn't break the original tuple shape

### 🔧 How This Was Found

Same as the previous checkpoint - running the real CLI pipeline (`submit --hours 0.5`, `submit --hours 30`, `process --sequential`, `report`) in an isolated temp directory rather than trusting unit tests alone. Before this fix, both tasks would have cost identically ($100 flat, `1.0h` each) and the report's `avg_turnaround_time` still would have been meaningless despite the previous checkpoint's fix, because nothing was actually feeding `run()` a real number. After: `$3,050` total spend (`$50` + `$3,000`, matching a `0.5h` and a `30h` task exactly), `15.2h` avg turnaround, and the `workload_rebalance` recommendation fired for real through the full CLI path - three of today's checkpoints visibly compounding correctly together.

### ✅ Validation

- `python -m py_compile` clean
- End-to-end CLI run (temp dir, two tasks at `0.5h` and `30h`) confirmed exact expected spend and a real, non-zero average turnaround
- `test_executor_hours_threading.py`: all 3 scenarios pass, run twice back-to-back to confirm idempotency
- Full suite (10 test files now): all pass

### 📝 Next Steps

- A `resume_step()`/retry path for `BLOCKED` workflow steps once budget frees up
- Give the `bug_fix` workflow's "Verification" step a real cost too
- Apply the injectable-dependency pattern to `DepartmentHeadAgent` so its own tests can stop touching the shared global registries
- `DepartmentManager.route_task()` auto-detects department from keywords but there's still no auto-estimation of `estimated_hours` from task text - it's purely a manual `--hours` flag today

### 📂 Files Modified

- `task_executor_v2.py` (`execute()`/`execute_parallel()` thread `estimated_hours` through)
- `main_v2.py` (`submit --hours`, stored on the task, passed through `process`)
- `test_executor_hours_threading.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 EIGHTH CHECKPOINT TODAY: WORKFLOW RETRY, BUG-FIX COST PARITY, AND A REAL BUG CAUGHT BY THE NEW TEST

**Summary:** Two remaining items from the workflow-budget checkpoint: the `bug_fix` template's "Verification" step had no cost (an asymmetry with `feature_request`'s costed steps), and a `BLOCKED` workflow step had no way to resume - it stayed stuck forever even after the department's budget was topped up. Fixing the second one surfaced a real bug in the first workflow-budget checkpoint's code.

### ✅ What Changed

**`workflows.py`**
- `create_bug_fix_workflow()`'s "Verification" step now costs `$500` against `engineering`'s budget (lighter than the feature workflow's `$3,000`/`$15,000` steps, matching a fast-track bug fix)
- New `WorkflowEngine.retry_blocked_step(instance_id)`: re-attempts a `BLOCKED` step's budget reservation (e.g. after a top-up or reallocation). On success, flips the step back to `IN_PROGRESS` and the workflow back to `IN_PROGRESS`; on failure, updates the error message and stays blocked - it doesn't raise or silently no-op
- **Bug fix**: `get_next_step()`'s blocked branch never set `instance.current_step` before returning `None` - so a blocked instance had no record of *which* step was blocked, and `retry_blocked_step()` (which reads `instance.current_step`) could never find it. Now sets it in both the success and blocked paths.

**`test_workflow_retry.py` (new)** — three scenarios, all passing and idempotent:
1. A step blocked for insufficient funds resumes correctly once the department's budget is topped up, and can then be approved normally
2. Retrying again with still-insufficient funds fails cleanly (correct error message, stays blocked) rather than crashing
3. Retrying a workflow with nothing blocked is a clean no-op ("No blocked step to retry"), not a silent success

### 🔧 How This Was Found

Writing the retry test the straightforward way - block a step, top up the budget, call `retry_blocked_step()`, expect it to succeed - failed immediately with "No blocked step to retry" even though the step was visibly `BLOCKED` in `instance.step_status`. That's what led to checking `get_next_step()`'s blocked branch and finding `instance.current_step` was never assigned there, only in the success path a few lines below it.

### 🔧 Design Decisions

- **Retry doesn't retry automatically.** `retry_blocked_step()` is deliberately a manual call, not something the engine polls for on its own - there's no background loop in this system, and auto-retrying on every unrelated event would be surprising. A caller (CLI command, scheduled check, etc.) decides when it's worth trying again.
- **Bug caught by writing the test the way a real caller would use the feature**, not by reading the implementation and confirming it matched itself - the same "run the actual pipeline" lesson from the two checkpoints before this one, just applied to a unit test instead of the CLI.

### ✅ Validation

- `python -m py_compile` clean
- `test_workflow_retry.py`: all 3 scenarios pass, run twice back-to-back to confirm idempotency
- Full suite (11 test files now, spanning all eight of today's checkpoints): all pass
- Re-ran `test_workflows.py` specifically to confirm the bug_fix workflow's new `$500` verification cost doesn't change its existing (unmodified) test's behavior

### 📝 Next Steps

- Apply the injectable-dependency pattern to `DepartmentHeadAgent` so its own tests can stop touching the shared global registries
- `DepartmentManager.route_task()` still has no auto-estimation of `estimated_hours` from task text - it's a manual `--hours` flag only
- `retry_blocked_step()` has no CLI surface yet (`main_v2.py` has no workflow commands at all - workflows are still test/script-only, unlike task execution)

### 📂 Files Modified

- `workflows.py` (`retry_blocked_step()`, bug_fix "Verification" cost, `current_step` bug fix)
- `test_workflow_retry.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 NINTH CHECKPOINT TODAY: DEPENDENCY INJECTION FOR DepartmentHeadAgent

**Summary:** Every checkpoint since the second one flagged the same unresolved item: `DepartmentHeadAgent` (and the `AgentDecisionEngine`/`OrganizationDecisionMaker` it drives) hardcoded the shared global `agent_state_registry`, `budget_manager`, `capacity_manager`, and `analytics` singletons. Every test exercising `run()` had to touch real shared files (`data/agent_states.json`, `data/budgets.json`, `data/performance_metrics.json`) and manually clean up afterward (`git checkout --`, stray `rm -f`s) - eleven test files' worth of that ritual today alone. Closed it.

### ✅ What Changed

**`agent_decisions.py`**
- `AgentDecisionEngine.__init__(agent_state, registry=None)`: defaults to the shared global agent registry, but `find_best_delegate()` now reads from `self.registry` instead of the bare module-level name
- `OrganizationDecisionMaker.__init__(leader_agent_id, registry=None)`: same pattern

**`task_executor_v2.py`**
- `DepartmentHeadAgent.__init__` gains `agent_state_registry`, `budget_manager`, `capacity_manager`, `analytics` params - each `None` by default (falls back to the shared singleton, so every existing call site's behavior is unchanged), stored as `self.<name>` and used everywhere in `decide_on_task()`/`run()` instead of the bare module names
- `TaskExecutor.__init__` gains the same four params and passes them through to every `DepartmentHeadAgent` it creates in `get_agent_for_department()` - so injecting once at the executor level covers every agent it spins up on demand, not just one constructed by hand

**`test_department_head_isolation.py` (new)** — two scenarios, both passing and idempotent:
1. A fully-injected `DepartmentHeadAgent` runs a task and hashes/mtimes of all three shared data files are proven byte-for-byte unchanged before vs. after - while the *injected* isolated instances correctly recorded the spend, agent registration, and metrics
2. A `TaskExecutor` constructed with injected dependencies propagates them to an agent it creates on demand via `execute()`, not just one built by hand

### 🔧 Design Decisions

- **`None` means "use the global," never "use nothing."** Every new parameter defaults to `None` and falls back to the pre-existing module-level singleton - so this is purely additive. No existing call site (including every one of today's earlier eight checkpoints' tests, and `main_v2.py`, which passes none of these) needed to change to keep working exactly as before. Verified by re-running the full pre-existing 11-file suite unmodified.
- **Left the eight existing tests as they are.** Rewriting `test_resource_gating.py` etc. to use full injection was tempting but riskier than it's worth right now - they're stable, passing, and their "unique `qa_*` name + manual cleanup" pattern still works. The new capability is proven with a dedicated test instead of a risky retrofit of working code. Migrating them is a legitimate future cleanup, not a requirement.
- **Verified the CLI path too**, not just tests: re-ran `main_v2.py submit`/`process`/`report` end to end in a temp directory to confirm the refactor didn't change default (non-injected) behavior.

### ✅ Validation

- `python -m py_compile` clean on all `.py` files
- `test_department_head_isolation.py`: both scenarios pass, run twice back-to-back to confirm idempotency, and confirmed via `git status` that no shared or scratch files were left behind (its own `main()` cleans up its private data files)
- Full suite (12 test files, all nine of today's checkpoints): all pass, unmodified
- End-to-end CLI run in a temp directory (`submit --hours 2` → `process` → `report`) confirmed unchanged default behavior

### 📝 Next Steps

- Optionally migrate the eight pre-DI test files to use full injection now that the capability exists, retiring their manual shared-file cleanup
- `DepartmentManager.route_task()` still has no auto-estimation of `estimated_hours` from task text - manual `--hours` flag only
- Workflows (`workflows.py`) are still test/script-only from the CLI's perspective - `main_v2.py` has no workflow commands

### 📂 Files Modified

- `agent_decisions.py` (`AgentDecisionEngine`/`OrganizationDecisionMaker` accept an injectable registry)
- `task_executor_v2.py` (`DepartmentHeadAgent`/`TaskExecutor` accept injectable registry/budget/capacity/analytics)
- `test_department_head_isolation.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 TENTH CHECKPOINT TODAY: WORKFLOWS HAD ZERO PERSISTENCE

**Summary:** Started scoping a CLI surface for workflows (a natural next step after today's CLI wiring for budgets/capacity/performance) and found something more fundamental blocking it entirely: `WorkflowEngine` kept `self.instances`/`self.templates` in plain in-memory dicts with no `save()`/`load()` at all - unlike every other stateful module today (`agent_state.py`, `budgets.py`, `performance.py`), which all persist to JSON. Since every CLI command is a fresh Python process, a CLI command to start a workflow and a later command to advance it would never see the same state - the second command's workflow_engine would be empty. Wiring CLI commands on top of that would have been building on nothing. Fixed the actual gap first.

### ✅ What Changed

**`workflows.py`**
- `WorkflowEngine.__init__(data_file="data/workflows.json")`: loads persisted instances on construction
- New `load()`/`save()`: (de)serializes `WorkflowInstance` objects, converting the `WorkflowStatus`/`StepStatus` enum fields to/from their `.value` (plain JSON can't represent Python enums directly)
- Every mutating method (`create_instance`, `start_instance`, `complete_step`, `approve_step`, `retry_blocked_step`, `get_next_step` - both its success and blocked paths - and `check_complete`) now calls `self.save()`
- **Templates are deliberately NOT persisted** - they're supplied by code (`create_feature_request_workflow()`, etc.) and must be re-registered with `register_template()` at the start of every process, the same way `DepartmentManager` re-reads `config.json` fresh each run instead of caching department definitions to disk. A restored instance whose template hasn't been re-registered yet still exists (its data survived), it just can't be advanced until the caller registers the matching template again.

**`test_workflow_budget.py` / `test_workflow_retry.py`**
- Both previously constructed a fresh `WorkflowEngine()` specifically to stay isolated from the global `workflow_engine` singleton. With persistence now defaulting to the *same* `data/workflows.json` path, those "fresh" engines would have silently shared a file with the global singleton and with each other across runs. Pointed both at an isolated `data/test_workflow_engine.json` instead - the same fix pattern used throughout today for every other shared singleton.

**`test_workflow_persistence.py` (new)** — two scenarios, both passing and idempotent:
1. A workflow instance created and partially advanced by one `WorkflowEngine` object is fully visible to a second, completely separate `WorkflowEngine` object pointed at the same file (simulating two CLI process invocations) - including being driven the rest of the way to completion by the second object
2. Templates are confirmed *not* to survive between engine objects (by design): a fresh engine with the instance's data but no `register_template()` call can see the instance but can't advance it

### 🔧 How This Was Found

Not by running code and seeing a wrong answer, this time - by reading `WorkflowEngine.__init__` while scoping the next feature and noticing it had no `data_file` parameter or `load()`/`save()` at all, unlike every sibling module. Worth calling out because it's the one checkpoint today found by inspection rather than by running the pipeline end-to-end - both approaches earned their keep today.

### 🔧 Design Decisions

- **Persist instances, not templates.** Templates are static code, safe to reconstruct identically every process start; instances are the actual mutable state a real workflow run needs to survive a restart. Persisting templates too would mean two competing sources of truth (the code and the file) for something that should only ever come from code.
- **Save on every mutation, not batched.** Mirrors the pattern already used in `agent_state.py`/`budgets.py`/`performance.py` - a crash between "mutate in memory" and "write to disk" is a real risk with batching; committing state's cheap enough here to do it every time instead.

### ✅ Validation

- `python -m py_compile` clean
- `test_workflow_persistence.py`: both scenarios pass, run twice back-to-back to confirm idempotency
- Full suite (13 test files now): all pass, including the two updated tests confirmed to still isolate correctly from the global singleton
- Confirmed `main_v2.py` doesn't import `workflows.py` at all yet, so this change has no CLI-facing effect until that wiring happens

### 📝 Next Steps

- Add the actual CLI surface for workflows to `main_v2.py` (`workflow start/next/approve/retry/status`) - the reason this checkpoint happened, now unblocked
- Optionally migrate the eight pre-DI test files to use full injection now that the capability exists
- `DepartmentManager.route_task()` still has no auto-estimation of `estimated_hours` from task text

### 📂 Files Modified

- `workflows.py` (`WorkflowEngine` persistence: `load()`/`save()`, called from every mutating method)
- `test_workflow_budget.py` / `test_workflow_retry.py` (isolated `data_file` to avoid colliding with the global singleton)
- `test_workflow_persistence.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 ELEVENTH CHECKPOINT TODAY: WORKFLOWS ARE FINALLY REACHABLE FROM THE CLI

**Summary:** The previous checkpoint fixed the reason a workflow CLI would have been pointless (no persistence); this one builds the CLI surface itself. Before today, `workflows.py` was purely test/script-only - a working, tested engine nobody could actually drive without writing Python.

### ✅ What Changed

**`main_v2.py`**
- New `workflow` command group: `list`, `start <template_id> [key=value ...]`, `next <instance_id>`, `complete <instance_id> <step_id>`, `approve <instance_id> <step_id> [--reject]`, `retry <instance_id>`, `status <instance_id>`
- `init_workflows()` re-registers both known templates (`feature_request`, `bug_fix`) at the start of every workflow command - required because (per the previous checkpoint) templates are never persisted, only instances are
- `workflow_next()` distinguishes three outcomes instead of just "step or nothing": an executable next step (with its approval/cost info printed inline), a `BLOCKED`/`ESCALATED` instance (prints the reason and suggests `workflow retry`), or a genuinely complete/exhausted instance

### 🔧 How This Was Found And Validated

Same "run it for real" pattern as every CLI checkpoint today. Ran the entire lifecycle as separate `python3` process invocations (not a single Python session) in an isolated temp directory, proving persistence actually works end-to-end through the CLI, not just in `test_workflow_persistence.py`:
1. `start feature_request` → `next` (Intake) → `complete` → `next` (Design, `$3,000` from design's budget, needs approval) → `approve` → `status` shows `29%` progress, `design: approved` — then re-ran `status` as a *third* separate process and got the identical output
2. `start bug_fix` with a deliberately tiny `engineering` budget → `next`/`complete` through triage and fix → `next` on Verification correctly reports `⚠ Blocked: ... Insufficient budget` and suggests the retry command → `retry` (still broke) fails with the same reason → topped up the budget → `retry` succeeds → `status` shows the resumed step `in_progress`

### 🔧 Design Decisions

- **No dedicated CLI unit test file, matching the `status`/`report` commands from earlier today.** These functions are thin wrappers around already-unit-tested `WorkflowEngine` methods; the value is in exercising the real process-boundary behavior (persistence, template re-registration, argument parsing), which only an actual multi-process CLI run demonstrates - a unit test importing the wrapper functions directly would share the same Python process and miss exactly the bug class the previous checkpoint fixed.
- **`workflow_next()`'s three-way branch is deliberate.** Collapsing "blocked" and "genuinely nothing to do" into one message would hide the one piece of information a user needs most when a workflow stalls: whether there's an action (`retry`) or not.

### ✅ Validation

- `python -m py_compile` clean
- Full end-to-end CLI runs (multiple separate process invocations) for both `feature_request` (happy path with a real budget-gated approval) and `bug_fix` (block → retry-fails → top-up → retry-succeeds)
- Full suite (13 test files, unmodified): all pass

### 📝 Next Steps

- Optionally migrate the eight pre-DI test files to use full injection now that the capability exists
- `DepartmentManager.route_task()` still has no auto-estimation of `estimated_hours` from task text
- `main_v2.py`'s `submit`/`process` task pipeline and `workflows.py`'s workflow pipeline are still two entirely separate systems (a submitted task never becomes a workflow step and vice versa) - worth deciding whether/how they should connect

### 📂 Files Modified

- `main_v2.py` (new `workflow` command group: list/start/next/complete/approve/retry/status)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 TWELFTH CHECKPOINT TODAY: TASKS NO LONGER DEFAULT TO A FLAT 1.0h

**Summary:** The last standing item from the "estimated_hours" thread that's run through several of today's checkpoints: `submit`ting a task without `--hours` always defaulted to exactly `1.0h`, so "fix a typo" and "full platform migration" were billed and measured identically unless a human remembered the flag. Added a small keyword-based heuristic default - always overridable, never a substitute for a real estimate.

### ✅ What Changed

**`departments.py`**
- New `DepartmentManager.estimate_hours(description)`: scans the description for `HIGH_EFFORT_KEYWORDS` (migration, redesign, overhaul, rewrite, rearchitect, platform → `16.0h`) or `LOW_EFFORT_KEYWORDS` (typo, quick, small, minor, tweak, trivial, copy change → `0.5h`), falling back to the unchanged `1.0h` default when neither matches. If a description matches both tiers, high-effort wins - understating a genuinely large task is the worse failure mode of the two.

**`main_v2.py`**
- `submit_task()`'s `estimated_hours` param now defaults to `None`, and resolves via `DepartmentManager.estimate_hours(description)` when the caller doesn't supply one - mirroring the existing `department=None` → `route_task()` pattern already used for department routing
- The `submit` CLI command's `--hours` parsing simplified accordingly: `None` when not given, letting `submit_task()` do the heuristic lookup, instead of computing it in the argument-parsing block

**`test_effort_estimation.py` (new)** — five scenarios, all passing and idempotent:
1. Low-effort keywords estimate `0.5h`
2. High-effort keywords estimate `16.0h`
3. A neutral description falls back to `1.0h`
4. A description matching both tiers resolves to the high-effort estimate
5. `submit_task()` uses the heuristic by default but an explicit `estimated_hours` still overrides it - run against a fully isolated `tempfile.TemporaryDirectory()`, not the shared `data/tasks.json`

### 🔧 Design Decisions

- **The default lives in `submit_task()`, not the CLI argument parser.** Resolving `None` → heuristic inside the function itself (like `department=None` → `route_task()`) means *any* caller of `submit_task()` gets the smart default, not just the one CLI code path that happened to compute it. A future second caller (a batch import script, say) gets this for free.
- **Explicit always beats heuristic, unconditionally.** `--hours 99` on a description containing "quick" and "typo" still resolves to `99.0`, verified directly - the heuristic is scoped strictly to "the caller didn't say," never treated as a correction to what they did say.
- **Coarse and keyword-only, deliberately.** This isn't meant to be a good estimator - it's meant to stop a flat, uniform default from making every duration/cost metric in the system (several of which today's earlier checkpoints just went to the trouble of fixing) trivially wrong for the common case of *not* passing `--hours`. A real system would get its estimate from a human or the `feature_request` workflow's own "Engineering Estimate" step.

### ✅ Validation

- `python -m py_compile` clean
- End-to-end CLI run in a temp directory: four submits (typo fix, platform migration, ordinary task, and an explicit `--hours 99` override) all produced the expected `estimated_hours` in `data/tasks.json`
- `test_effort_estimation.py`: all 5 scenarios pass, run twice back-to-back to confirm idempotency (fully isolated via `tempfile.TemporaryDirectory()`, so no shared-state cleanup needed for this one)
- Full suite (14 test files now): all pass

### 📝 Next Steps

- Optionally migrate the eight pre-DI test files to use full injection now that the capability exists
- `main_v2.py`'s task pipeline (`submit`/`process`) and `workflows.py`'s workflow pipeline are still two entirely separate systems
- The keyword lists are hardcoded constants in `departments.py`; if departments end up wanting different effort vocabularies, they'd need to move into `config.json` the way department keywords already did

### 📂 Files Modified

- `departments.py` (`estimate_hours()`, effort-tier keyword constants)
- `main_v2.py` (`submit_task()` defaults to the heuristic when `estimated_hours` isn't given)
- `test_effort_estimation.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 THIRTEENTH CHECKPOINT TODAY: PHASE 5 KICKOFF - STRATEGIC BUDGET REALLOCATION

**Summary:** Every checkpoint so far this session sat inside Phases 2-4 of the roadmap. With the "estimated_hours" thread closed, this is the first Phase 5 ("strategic planning") work: `budgets.py` has computed exactly which departments are underspending and which are approaching their limit since checkpoint 1 today (`over_budget_departments()`, `DepartmentBudget.utilization_pct()`) - nothing has ever acted on that signal. A department stuck at 95% utilization stayed there forever even while another sat at 5%.

### ✅ What Was Built

**`strategy.py` (new module)**
- `ReallocationProposal`: a single proposed transfer (`from_department`, `to_department`, `amount`, `reason`)
- `StrategicPlanner`:
  - `propose_reallocations(low_threshold=0.3, high_threshold=0.85)`: finds departments at or below `low_threshold` utilization (donors) and at or above `high_threshold` (recipients), then greedily matches the largest donors to the largest shortfalls. A donor never gives away more than `available() - reserve_pct * allocated` (default reserve `20%`) - "underspending so far" isn't "safe to zero out." A recipient's need is computed as exactly enough to bring it back down to `high_threshold`, not further.
  - `apply_reallocations(proposals)`: moves `allocated` between the named departments and persists
  - `rebalance()`: propose + apply in one call, for a caller (e.g. an automated periodic job) that trusts the heuristic outright rather than reviewing first
- Deliberately keys off **budget** utilization, not capacity utilization - there's no "hire more staff with money" mechanic in this system, so capacity isn't the right signal for a *budget* move even though `CapacityManager` computes a similar-looking number

**`main_v2.py`**
- New `strategy [--apply]` command: dry-run by default (prints proposals with their reasoning), `--apply` actually executes them

**`test_strategic_planning.py` (new)** — four scenarios, all passing and idempotent (self-cleaning, isolated `BudgetManager` instances throughout):
1. A department at 5% utilization and one at 95% produce exactly one proposal for the exact computed shortfall (`$1,176.47`, verified against the formula by hand)
2. A donor with a huge available balance next to a recipient with an enormous need still only gives up to its reserve-protected limit (`$750`, not more)
3. Two departments both sitting in the middle (50%/40%) produce zero proposals
4. `apply_reallocations()`/`rebalance()` actually mutates `allocated` on both departments and persists - confirmed by re-reading the file with a fresh `BudgetManager`

### 🔧 How This Was Found And Validated

Followed the roadmap directly this time rather than a bug-hunt: with Phases 2-4's loose ends from today closed, the daily task's own phase list named Phase 5 ("strategic planning, compensation, etc.") as the next unclaimed area, and `budgets.py`'s already-computed utilization signal was the obvious concrete thing to act on. Validated end-to-end via the real CLI in a temp directory: manually created a 96%-utilized `engineering` next to a 3%-utilized `design`, ran `strategy` (dry run, showed the exact proposal), then `strategy --apply` and confirmed via `status` that `engineering` dropped to exactly `85%` (the threshold, not below it) and the `[!] Over-budget: engineering` flag from checkpoint 3 disappeared.

### 🔧 Design Decisions

- **Reserve-protected donors, exact-shortfall recipients.** Giving away 100% of a donor's unspent budget just because it's underspending *today* would be short-sighted; the `reserve_pct` exists because "no work happened yet" isn't the same as "will never need this money." Recipients only get exactly enough to reach the threshold, not an arbitrary amount, so `apply()` doesn't overcorrect.
- **Dry-run by default in the CLI**, matching the caution used everywhere else this system asks for money to move (`reserve_funds`, `approve_decision`) - reallocating a department's budget is a real decision, not something that should happen silently on every `strategy` invocation without `--apply`.

### ✅ Validation

- `python -m py_compile` clean
- End-to-end CLI run in a temp directory: `strategy` (empty state → no-op), manual imbalance setup, `strategy` (dry run, correct proposal), `strategy --apply`, `status` confirming the exact resulting percentages and the over-budget flag clearing
- `test_strategic_planning.py`: all 4 scenarios pass, run twice back-to-back to confirm idempotency
- Full suite (15 test files now): all pass

### 📝 Next Steps

- Phase 5's other named area, "compensation": today's `cost_per_hour` is a flat `$100` default for every `DepartmentHeadAgent` regardless of the agent's own `skill_level`/`agent_type` - a real compensation model would derive it from the agent's profile
- Optionally migrate the eight pre-DI test files to use full injection now that the capability exists
- `main_v2.py`'s task pipeline and `workflows.py`'s workflow pipeline are still two entirely separate systems

### 📂 Files Modified

- `strategy.py` (new)
- `main_v2.py` (new `strategy [--apply]` command)
- `test_strategic_planning.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 FOURTEENTH CHECKPOINT TODAY: PHASE 5, PART 2 - AGENT COMPENSATION

**Summary:** The previous checkpoint's "Next Steps" named Phase 5's other listed area directly: "compensation" - every `DepartmentHeadAgent` billed at a flat `$100/hr` regardless of whether it represented a CEO or a junior coordinator. Derived compensation from the agent's own profile instead.

### ✅ What Changed

**`agent_state.py`**
- New `AgentProfile.hourly_rate()`: `BASE_HOURLY_RATE_BY_TYPE` (`LeaderAgent` $250, `SpecialistAgent` $180, `ManagerAgent` $150, `CoordinatorAgent` $120, unmapped types fall back to the old flat `$100`) times a `skill_level` multiplier (`0.6 + 0.2 * skill_level`: skill 1 → `0.8x`, skill 5 → `1.6x`)

**`task_executor_v2.py`**
- `DepartmentHeadAgent.__init__`'s `cost_per_hour` now defaults to `None` and, when not explicitly given, resolves to `self.agent_state.profile.hourly_rate()` - reordered the constructor so `agent_state` is resolved *before* the rate is computed, since the rate needs the profile

**`test_compensation.py` (new)** — five scenarios, all passing and idempotent:
1. Higher-seniority `agent_type`s earn more at the same skill level (`CoordinatorAgent < ManagerAgent < SpecialistAgent < LeaderAgent`)
2. Higher `skill_level` earns more within the same type
3. An unrecognized `agent_type` falls back cleanly to the flat rate, no crash
4. A `DepartmentHeadAgent` with no explicit `cost_per_hour` bills at its own profile's derived rate end to end (spend matches `hours * hourly_rate()` exactly)
5. An explicit `cost_per_hour` still overrides the derived rate unconditionally

### 🔧 Two Existing Tests Broke, As Expected, And Were Fixed Correctly

`test_executor_hours_threading.py` and `test_department_head_isolation.py` both construct agents through `TaskExecutor` without an explicit `cost_per_hour`, so they'd been implicitly relying on the old flat `$100` default. Both failed immediately after this change - exactly as anticipated before making it, since every *other* test explicitly passes `cost_per_hour=100`/`=50`. Fixed by computing the expected fallback rate from `AgentProfile(...).hourly_rate()` directly in each test (`$180/hr` for the `ManagerAgent`/skill-3 fallback profile) instead of hardcoding a number - so these tests stay correct if the rate table in `agent_state.py` ever changes, rather than needing a manual update again.

### 🔧 Design Decisions

- **The rate table is a deliberately simple, editable set of module-level constants**, not a config-driven system - compensation policy is exactly the kind of thing that's fine to hardcode once and adjust by editing four numbers, unlike per-department budgets (which do need to vary per deployment and so live in `config.json`).
- **Verified the two breakages by running the full suite immediately after the change**, not by reasoning about it in the abstract - confirmed the prediction (which tests would break) matched what actually broke before touching either file.

### ✅ Validation

- `python -m py_compile` clean
- `test_compensation.py`: all 5 scenarios pass, run twice back-to-back to confirm idempotency
- Full suite (16 test files now): all pass, including the two fixed pre-existing tests
- End-to-end CLI run in a temp directory (`submit --hours 2` for both `engineering` and `design`, `process`, `status`) confirmed both departments now show `$360` spent (`2h * $180/hr` fallback rate) instead of the old flat `$200`

### 📝 Next Steps

- **Found while validating, out of scope for this checkpoint:** `config.json`'s richer per-department agent definitions (e.g. `engineering_head`: `skill_level: 4`) are never actually loaded into the registry - `DepartmentHeadAgent`'s fallback profile hardcodes `skill_level=3`/`ManagerAgent` regardless of what `config.json` says for that specific department head. Compensation now correctly derives from *whatever* profile an agent has, but nothing currently seeds the *richer* profile `config.json` already describes.
- Optionally migrate the eight pre-DI test files to use full injection now that the capability exists
- `main_v2.py`'s task pipeline and `workflows.py`'s workflow pipeline are still two entirely separate systems

### 📂 Files Modified

- `agent_state.py` (`AgentProfile.hourly_rate()`, rate table constants)
- `task_executor_v2.py` (`DepartmentHeadAgent` derives `cost_per_hour` from the profile by default)
- `test_executor_hours_threading.py` / `test_department_head_isolation.py` (updated to compute the expected fallback rate instead of hardcoding `$100`)
- `test_compensation.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 FIFTEENTH CHECKPOINT TODAY: config.json'S AGENT PROFILES WERE NEVER LOADED

**Summary:** Flagged as a discovered-but-out-of-scope gap at the end of the previous checkpoint: validating compensation showed `engineering_head` and `design_head` both getting the exact same generic `skill_level=3` fallback profile, despite `config.json` defining `skill_level: 4` for both (and different `max_concurrent_tasks`, capabilities, and constraints per department). Nothing had ever read `config.json`'s `"agents"` section into the registry - every department head was, for compensation and decision-making purposes, identical regardless of what `config.json` said about it.

### ✅ What Changed

**`departments.py`**
- New `DepartmentManager.get_agent_config(agent_id)`: looks up `config.json`'s `"agents"` section by exact id (`"engineering_head"`, etc. - the same id `DepartmentHeadAgent` already constructs as `f"{department}_head"`), returns `None` if this specific agent isn't named there

**`task_executor_v2.py`**
- `DepartmentHeadAgent.__init__`'s fallback-profile branch now checks `get_agent_config()` first: if `config.json` defines this agent, builds its `AgentProfile` from that (real `skill_level`, `agent_type`, `expertise_areas`, `capabilities`, `constraints`, `max_concurrent_tasks`); only falls through to the generic stub (`skill_level=3`, `ManagerAgent`, minimal capabilities) for a department `config.json` doesn't name

**`test_config_agent_profiles.py` (new)** — three scenarios, all passing and idempotent:
1. `engineering_head` loads `config.json`'s real `skill_level` (`4`, not the generic fallback's `3`), `max_concurrent_tasks` (`4`), and capabilities (`code_review`, etc.) - and its derived `cost_per_hour` reflects that real skill level (`$210/hr`, not the `$180/hr` a skill-3 profile would produce)
2. `engineering` and `design` get *different* profiles from each other (`max_concurrent_tasks` 4 vs. 3) - this was the actual bug: every department head collapsed into one identical generic profile
3. A department `config.json` doesn't name still falls back to exactly the old generic stub, unchanged - purely additive

### 🔧 Why This Didn't Break Anything Already Passing

Checked before writing a single line: every one of the fifteen existing test files that construct a `DepartmentHeadAgent`/`TaskExecutor.execute()` directly uses a fictional `qa_*`-prefixed department name, never a real one (`engineering`, `design`, etc.) - `config.json` has no entry for any of those, so `get_agent_config()` returns `None` for all of them and every existing test's fallback-stub-based expectations are completely undisturbed. Confirmed by running the full suite immediately after the change, before writing the new test.

### ✅ Validation

- `python -m py_compile` clean
- End-to-end CLI run in a temp directory: `submit --hours 2` for both `engineering` and `design`, `process`, `status` showed `$420` spent for each (`2h * $210/hr`, up from the pre-fix `$360` at the generic skill-3 rate) and `data/agent_states.json` confirmed both registered at `skill_level: 4`
- `test_config_agent_profiles.py`: all 3 scenarios pass, run twice back-to-back to confirm idempotency
- Full suite (17 test files now): all pass unmodified, confirming zero impact on every pre-existing test

### 📝 Next Steps

- Only the five built-in department heads have `config.json` entries; `ceo`, `tech_lead`, and `product_coordinator` are defined there too but nothing in `task_executor_v2.py` ever constructs a `DepartmentHeadAgent` for those roles specifically (there's no leader/specialist/coordinator execution path, just department heads)
- Optionally migrate the earlier pre-DI test files to use full injection now that the capability exists
- `main_v2.py`'s task pipeline and `workflows.py`'s workflow pipeline are still two entirely separate systems

### 📂 Files Modified

- `departments.py` (`get_agent_config()`)
- `task_executor_v2.py` (`DepartmentHeadAgent` prefers `config.json`'s own profile over the generic stub)
- `test_config_agent_profiles.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 SIXTEENTH CHECKPOINT TODAY: WORKFLOW STEPS ACTUALLY GET DONE NOW

**Summary:** The biggest remaining gap standing between "a tested state machine" and "an autonomous business simulation": `workflow complete <instance_id> <step_id>` marked a step done by recording a hand-typed placeholder (`{"completed_via": "cli"}`) - no department, no agent, no LLM call, no budget draw, ever actually did the work. `main_v2.py`'s task pipeline (`submit`/`process`) and `workflows.py`'s workflow pipeline had been two entirely separate systems all day, flagged as a next step in four earlier checkpoints. Bridged them.

### ✅ What Changed

**`workflows.py`**
- New `WorkflowEngine.execute_step(instance_id, step_id, executor)`: looks up the step's real department and description, calls `executor.execute(department, description)`, and records the *actual* returned result via the existing `complete_step()` - instead of a caller supplying a placeholder
- `executor` is duck-typed (any object with `execute(department, description) -> dict`) rather than importing `task_executor_v2.TaskExecutor` directly - keeps `workflows.py` from taking on a hard dependency on the execution layer just to describe workflow shape, while still working directly with the real `TaskExecutor`

**`main_v2.py`**
- `workflow_complete()` now constructs a `TaskExecutor` and calls `workflow_engine.execute_step()` instead of hand-building a placeholder result - a step's completion now runs through the *exact same* budget/capacity/decision-engine gates every other task in the system goes through

**`test_workflow_execution.py` (new)** — three scenarios, all passing and idempotent, using a `FakeExecutor` (no real LLM/budget dependency, so the bridge mechanics are tested in isolation from the real execution layer):
1. `execute_step()` calls the executor with the step's real `owner_department` and a description built from the step's name/description, not a placeholder
2. The step's stored result is the executor's actual return value
3. An unknown instance or step id fails cleanly (`False`, no crash) and never calls the executor at all

### 🔧 How This Was Validated (And What It Revealed)

Ran the real bridge - `TaskExecutor`, real `LLMProvider`, real budgets - end to end via the CLI in a temp directory, not just the fake-executor unit test:
- `bug_fix`'s "Bug Triage" step, owned by `support`: `workflow complete` actually spun up `support_head` (loading its real `config.json` profile from checkpoint 15), ran the mock LLM, and drew exactly `$180` (`1h * $180/hr`, `support_head`'s real derived rate) from `support`'s budget - visible immediately in `status`
- `feature_request`'s "Design Specification" step (`requires_approval`, `$3,000` reservation from checkpoint 2): executing it drew a *separate* `$210` (`design_head`'s own per-task labor cost) on top of the still-held `$3,000` reservation, and approving afterward correctly settled to `$3,210` total (`$210` execution + `$3,000` confirmed reservation) - the two budget mechanisms (a workflow step's own line-item cost vs. the department agent's per-task labor cost) compose additively without double-charging or conflict, which is the economically sensible outcome, not a bug to fix

### 🔧 Design Decisions

- **Duck-typed executor, not an import.** `WorkflowEngine.execute_step()` never imports `TaskExecutor` - it just calls `.execute(department, description)` on whatever it's given. This is exactly the pattern `budgets.py`/`performance.py` already use for injectable dependencies, applied here to avoid a real architectural coupling (workflows describing shape vs. task_executor doing work) rather than just for test isolation.
- **`execute_step()` performs work, `approve_step()` still grants approval - deliberately not merged.** A step requiring approval still needs both calls in sequence. Collapsing them would mean "the work got done" and "a human/role signed off on it" become the same action, which defeats the purpose of `requires_approval` existing at all.

### ✅ Validation

- `python -m py_compile` clean
- `test_workflow_execution.py`: all 3 scenarios pass (fake executor, no shared state)
- Full end-to-end CLI validation of the *real* bridge: `bug_fix`'s triage step (real budget draw, confirmed via `status`) and `feature_request`'s approval-gated design step (confirmed the two budget mechanisms compose correctly)
- Full suite (18 test files now): all pass

### 📝 Next Steps

- `workflow_next()` still only *shows* the next step - a caller has to separately call `workflow complete` to actually run it. Could auto-execute non-approval steps on `next` directly, closing the loop further
- Only the five built-in department heads have `config.json` profiles; there's still no execution path at all for `ceo`/`tech_lead`/`product_coordinator` roles
- Optionally migrate the earlier pre-DI test files to use full injection now that the capability exists

### 📂 Files Modified

- `workflows.py` (`WorkflowEngine.execute_step()`)
- `main_v2.py` (`workflow_complete()` uses the real executor bridge)
- `test_workflow_execution.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 SEVENTEENTH CHECKPOINT TODAY: CLOSING A TESTING DEBT, NOT ADDING A FEATURE

**Summary:** Sixteen checkpoints today layered feature after feature onto `main_v2.py`'s core task pipeline (`submit_task`, `process_tasks`, `list_tasks`, `show_task`, `show_status`), and every single one of them was validated by a manual end-to-end CLI run in a temp directory - genuinely useful for catching integration bugs (it caught two real ones earlier today), but none of it left behind an automated regression test. This was a deliberate pause to pay down that debt rather than reach for another feature.

### ✅ What Was Built

**`test_main_cli_core.py` (new)** — seven scenarios, all passing and idempotent, covering the five core functions directly (not through a subprocess):
1. `submit_task()` with no `--dept`/`--hours` correctly routes the department (keyword match) and estimates hours (heuristic default)
2. `process_tasks(parallel=True)` actually executes queued tasks and marks them `completed` with a real result
3. `process_tasks(parallel=False)` (the sequential path) does the same
4. `process_tasks()` with nothing queued is a clean no-op (`"No queued tasks."`, no crash)
5. `list_tasks(status=...)` correctly filters - all/queued/completed views each show exactly the right rows
6. `show_task()` displays real task details and reports a missing task cleanly rather than crashing
7. `show_status()` reflects real, accumulated task/budget/capacity counts after a mixed sequence of submits and a process run

### 🔧 Design Decisions

- **Call the functions directly, not through a subprocess.** Every earlier CLI validation today shelled out to a fresh `python3 main_v2.py ...` process specifically to test process-boundary behavior (persistence, in particular). This test has no such requirement - it's testing the functions' own logic - so it imports `main_v2` and calls `submit_task()`/`process_tasks()`/etc. directly, using `contextlib.redirect_stdout` to capture and assert on their printed output. Much faster, and there's no reason to pay the subprocess cost when there's nothing about process boundaries to prove.
- **A custom `IsolatedCwd` context manager, not a bare `tempfile`/`os.chdir` pair repeated seven times.** Copies `config.json` into a fresh temp directory, `os.chdir`s into it, and restores the original directory and cleans up afterward - the same isolation approach `test_effort_estimation.py`'s fifth scenario used earlier today, extracted into something reusable across all seven scenarios here.
- **Verified the isolation claim, not just assumed it.** Ran `test_main_cli_core.py` alone (not the full suite) and diffed `git status` before/after - confirmed it leaves the tracked `data/agent_states.json` and every scratch file untouched. The pollution visible when running the full 19-file suite together comes entirely from the other eighteen (pre-existing) files, which still rely on the shared global singletons and their own manual cleanup - a fact worth recording plainly rather than letting it look like this new file caused it.

### ✅ Validation

- `python -m py_compile` clean
- `test_main_cli_core.py`: all 7 scenarios pass, run twice back-to-back to confirm idempotency
- Full suite (19 test files now): all pass
- Confirmed via `git status` diffing that this specific file, run alone, touches zero shared or scratch files

### 📝 Next Steps

- `workflow_next()` still only shows the next step rather than auto-executing non-approval ones - considered today, deliberately left as-is: it would collapse the current `next`/`complete` separation, which mirrors `submit`/`process`'s intentional queued-vs-processed distinction, for a marginal convenience gain
- No execution path exists for `ceo`/`tech_lead`/`product_coordinator` roles specifically, only the five department heads
- Optionally migrate the earlier pre-DI test files to use full injection now that the capability exists

### 📂 Files Modified

- `test_main_cli_core.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 EIGHTEENTH CHECKPOINT TODAY: RETIRING THE MANUAL CLEANUP RITUAL

**Summary:** "Optionally migrate the earlier pre-DI test files to use full injection" has been on the Next Steps list since checkpoint 9 and deferred every time since as lower priority than whatever feature was next. Reframed it while thinking about whether `data/budgets.json`/`data/workflows.json`/`data/performance_metrics.json` should finally be added to `.gitignore` (to stop needing the `git checkout --`/`rm -f` ritual repeated after all seventeen prior checkpoints): gitignoring them would be the wrong fix. In a real deployment those files hold genuine state - budget spend history, workflow instances - exactly as real as `data/agent_states.json`/`data/tasks.json`, which *are* tracked. The actual problem was that four of today's test files still exercised the shared global singletons directly instead of injected instances, which is what caused the pollution requiring cleanup in the first place. Fixed the actual problem instead of hiding it.

### ✅ What Changed

**`test_resource_gating.py`, `test_analytics_wiring.py`, `test_effort_metrics.py`, `test_executor_hours_threading.py`**
- Each now constructs its own isolated `AgentRegistry`/`BudgetManager`/`CapacityManager`/`PerformanceAnalytics` (module-level, shared across that file's own test functions) and threads them into every `DepartmentHeadAgent`/`TaskExecutor` construction via a small `_agent()`/`_executor()` helper, instead of relying on the shared global defaults
- Each cleans up its own scratch files at the end of `main()`
- Assertions and printed output are byte-for-byte unchanged - confirmed by diffing behavior before/after the migration on every one of the twenty scenarios across these four files

**`test_budgets.py`, `test_performance_resources.py`, `test_workflow_budget.py`, `test_workflow_retry.py`**
- These already used isolated `data_file` paths (from earlier checkpoints) but never cleaned them up afterward. Added the missing `pathlib.Path(...).unlink(missing_ok=True)` cleanup to each.

### 🔧 What's Left, And Why It's Fine To Leave

`test_agent_decisions.py` and `test_performance.py` (both from Day 1/Day 2, before today) still use the shared global registry/analytics singletons *by original design* - they're explicitly testing persistence and cross-invocation state, which is the whole point of those singletons existing. Migrating them to isolated instances would defeat their own purpose, not fix a gap. `test_workflows.py` (also pre-existing) drives the global `workflow_engine` and, through it, the global `budget_manager` for the feature-request template's costed steps - same reasoning. These three are the only remaining sources of the (much smaller now) cleanup ritual, and they're not bugs.

### ✅ Validation

- `python -m py_compile` clean on all eight modified files
- Full suite (19 test files) run twice back-to-back: all pass both times, identical output
- `git status` diffed after each run: pollution reduced from ~12 stray/modified files down to exactly the 3 expected ones (`data/agent_states.json` modified, `data/budgets.json`/`data/workflows.json` created) - all traceable to the three pre-existing files named above, none to anything touched today

### 📝 Next Steps

- `workflow_next()` still only shows the next step rather than auto-executing non-approval ones (deliberately left as-is, per checkpoint 17's reasoning)
- No execution path exists for `ceo`/`tech_lead`/`product_coordinator` roles specifically
- `README.md` and the other top-level docs (`SUMMARY.md`, `SESSION_SUMMARY.md`, etc.) haven't been touched since before today's eighteen checkpoints - worth a pass to reflect what actually exists now

### 📂 Files Modified

- `test_resource_gating.py` / `test_analytics_wiring.py` / `test_effort_metrics.py` / `test_executor_hours_threading.py` (migrated to full dependency injection)
- `test_budgets.py` / `test_performance_resources.py` / `test_workflow_budget.py` / `test_workflow_retry.py` (added missing scratch-file cleanup)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 NINETEENTH CHECKPOINT TODAY: THE README DOCUMENTED A SYSTEM THAT NO LONGER EXISTS

**Summary:** The previous checkpoint's Next Steps flagged it directly: `README.md` hadn't been touched since before today. Checking just how stale it was turned up something worse than "outdated" - it documented `python main.py submit ...` and referenced `task_executor.py`, and **neither file exists in this repo.** `main.py`/`task_executor.py` were the pre-`_v2` originals; the repo only has `main_v2.py`/`task_executor_v2.py` now. Anyone following the README's own Quick Start would hit "file not found" on the very first command.

### ✅ What Changed

**`README.md`** — full rewrite, `main_v2.py` as the only entry point:
- Features list rewritten to describe what the system actually does today (compensation, real budgets, capacity, persisted budget-gated workflows, strategic reallocation, combined analytics) instead of the original v1 feature set
- A CLI reference table covering all thirteen commands/subcommands, including every `workflow` subcommand and `strategy`, none of which existed in the old doc
- A worked example session, run for real end-to-end (not written from memory) to get exact output
- `config.json`'s `departments`/`agents` sections documented with real examples
- An architecture table mapping every module (including today's three new ones - `budgets.py`, `workflows.py`'s current form, `strategy.py`) to its responsibility
- A "how a task actually runs" walkthrough of the five-step `DepartmentHeadAgent.run()` pipeline built across today's checkpoints
- A Testing section explaining the DI-vs-shared-singleton split from the previous checkpoint
- Extending/Troubleshooting sections rewritten against the current commands

### 🔧 Two Inaccuracies Caught By Verifying Rather Than Writing From Memory

Drafted the example session's numbers first, then ran the actual commands to check them - caught two mistakes before they shipped:
1. Guessed engineering's spend at `$3,570`; the real run showed `$3,465` - a 16.0h task doesn't trigger approval-required billing (the threshold is strictly `estimated_hours > 16`, so exactly `16.0` doesn't cross it), so both tasks bill through the flat `estimated_hours * cost_per_hour` path, not the approval path a draft comment claimed
2. The `strategy` command's sample output was invented, not run - replaced with real output from an actual reallocation (`engineering -> research: $2,352.94`, verified against a genuine 95%-utilized `research` department)

### 🔧 Design Decisions

- **Document the real DI/shared-singleton split plainly, not just "run the tests."** The Testing section explains *why* some tests use isolated instances and others deliberately don't (from the previous checkpoint's reasoning) - a future contributor reading only the README, not eighteen `DAILY_PROGRESS.md` checkpoints, should understand the pattern without archaeology.
- **Verify example output by running it, not by reasoning about what it should be.** Exactly the lesson from checkpoints 5 and 7 today, applied to documentation instead of code - a plausible-looking number is not the same as a correct one.

### ✅ Validation

- Every command shown in the README's example session was actually run in an isolated temp directory to confirm its output, including a deliberately-constructed budget imbalance to get real `strategy` output
- No code changed, so no test suite impact - confirmed `git status` shows only `README.md` modified

### 📝 Next Steps

- The other top-level docs (`SUMMARY.md`, `SESSION_SUMMARY.md`, `IMPROVEMENTS.md`, `QUICKSTART.md`, `UPGRADE_GUIDE.md`, `TEST_REPORT.md`) are likely similarly stale (several predate `main_v2.py` too) - not addressed today; `README.md` was the one a new reader would hit first
- No execution path exists for `ceo`/`tech_lead`/`product_coordinator` roles specifically
- `workflow_next()` still only shows the next step rather than auto-executing non-approval ones (deliberately left as-is)

### 📂 Files Modified

- `README.md` (full rewrite)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 TWENTIETH CHECKPOINT TODAY: FINISHING THE DOCUMENTATION SWEEP

**Summary:** The previous checkpoint's Next Steps flagged the other top-level docs as "likely similarly stale." Checked all seven: three (`SESSION_SUMMARY.md`, `TEST_REPORT.md`, `IMPROVEMENTS_APPLIED.md`) are honestly dated snapshots ("Date: 2026-09-07/08") that don't claim to describe the current system, so their staleness is benign, same as any past `DAILY_PROGRESS.md` entry - left untouched. Two (`QUICKSTART.md`, `SUMMARY.md`) presented undated, "what you have"/evergreen framing while actually describing `main.py` and Windows `.bat` launchers that don't exist. One (`IMPROVEMENTS.md`) is a legitimate historical design-rationale document (mirroring `UPGRADE_GUIDE.md`, left alone) but still had a "Current:" code example that could mislead a reader taking it at face value.

### ✅ What Changed

**`QUICKSTART.md`** — rewritten in full, same treatment as `README.md`: every `main.py` → `main_v2.py`, the "Files" list updated to the real current module set (`budgets.py`, `workflows.py`, `strategy.py`, `performance.py`, `agent_state.py`), and the architecture diagram updated to mention capacity/budget/decision checks instead of the old "5 staff members simulate" description. Kept intentionally short - a quickstart doesn't need README's depth, just correct commands.

**`SUMMARY.md`** — added a banner at the top marking it a historical day-one snapshot (it references `main.py`, `task_executor.py`, and Windows `.bat` files that don't exist, plus a roadmap superseded by everything actually built since), pointing to `README.md`/`QUICKSTART.md` for current docs and `DAILY_PROGRESS.md` for history. Body left otherwise unedited - not worth fully rewriting a document that substantially duplicates `README.md`'s purpose; two "current state" documents to keep in sync forever is worse than one clearly-marked historical one.

**`IMPROVEMENTS.md`** — same banner treatment: marked as the original v1→v2 design proposal (its "Current:" examples describe pre-`_v2` behavior), pointing forward to `README.md`/`DAILY_PROGRESS.md`.

### 🔧 Design Decisions

- **Not every stale doc gets a full rewrite.** `README.md`/`QUICKSTART.md` are what a new reader opens first and are meant to be followed literally - they earned the full rewrite. `SUMMARY.md`/`IMPROVEMENTS.md` are better treated as historical records once something else (README) is the accurate reference - a clear banner fixes the misleading part without taking on permanent duplicate-maintenance debt.
- **A date in the title is what makes staleness honest rather than misleading.** `SESSION_SUMMARY.md`/`TEST_REPORT.md`/`IMPROVEMENTS_APPLIED.md` all needed zero changes for exactly this reason - nobody reads a dated snapshot expecting it to be current.

### ✅ Validation

- No code changed; `git status` confirms only the four `.md` files touched
- `QUICKSTART.md`'s commands and claims mirror the previous checkpoint's already-verified `README.md` content (effort-estimate heuristic, `status`/`report` output, architecture pipeline)

### 📝 Next Steps

- No execution path exists for `ceo`/`tech_lead`/`product_coordinator` roles specifically
- `workflow_next()` still only shows the next step rather than auto-executing non-approval ones (deliberately left as-is)
- `main_v2.py`'s task pipeline and `workflows.py`'s workflow pipeline remain two separate systems for anything beyond a single `execute_step()` call

### 📂 Files Modified

- `QUICKSTART.md` (full rewrite)
- `SUMMARY.md` / `IMPROVEMENTS.md` (historical-snapshot banners added)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 TWENTY-FIRST CHECKPOINT TODAY: A REAL BUG FOUND BY REVIEWING, NOT BUILDING

**Summary:** Twenty checkpoints of rapid feature work is a lot of surface area to have never deliberately re-read for correctness. Switched modes: instead of the next feature, did a targeted review of `workflows.py`'s budget-reservation logic - the highest-risk, most-composed piece of code from today (touched by checkpoints 2, 8, 9, 10, 11, and 16). Found a real, serious bug on the first thing checked.

### 🐛 The Bug

`WorkflowEngine.get_next_step()` re-runs its entire reservation logic every time it's called, with no check for whether the step it's about to "advance to" is already `IN_PROGRESS` from a prior call. Calling it a second time on the same still-pending step - e.g. a user simply re-running `workflow next <instance_id>` to remind themselves what's next, never having advanced anything - re-attempted `reserve_funds()` for the step's full `estimated_cost` a second time. Since the *existing* reservation is already subtracted out of `DepartmentBudget.available()`, that second attempt failed for lack of double the headroom, and the step was wrongly flipped to `BLOCKED` with the whole workflow `ESCALATED` - corrupting a perfectly healthy, affordable step into a stuck one, with no code change or budget event to explain why.

Found by manually probing the exact call pattern ("what happens if I call this twice") rather than by any test - every one of today's existing workflow tests happened to call `get_next_step()` exactly once per step before completing or approving it, so the bug had zero test coverage despite `get_next_step()` being exercised by six separate checkpoints.

### 🐛 A Second, Related Finding: `WorkflowEngine` Had No Budget Injection

While isolating a test to investigate the bug cleanly, discovered `WorkflowEngine` never got the dependency-injection treatment `DepartmentHeadAgent`/`TaskExecutor` got in checkpoint 9 - `get_next_step()`/`approve_step()`/`retry_blocked_step()` all hardcoded the shared global `budget_manager`. This meant `test_workflow_budget.py`/`test_workflow_retry.py`'s "isolated" `WorkflowEngine(data_file=...)` instances were never actually isolated on the budget side - only the workflow-instance data was isolated; every dollar amount in those tests was silently being read from and written to the real shared `data/budgets.json`. My initial bug-reproduction attempt used an isolated `BudgetManager` I'd constructed myself but never actually wired in, which is exactly what made the bug invisible on the first (flawed) probe - it silently checked the wrong object.

### ✅ What Changed

**`workflows.py`**
- `WorkflowEngine.__init__` gains `budget_manager=None`, the same DI pattern as everything else today; every internal `budget_manager.` call now goes through `self.budget_manager.`
- `get_next_step()`: if the computed next step's status is already `IN_PROGRESS`, return it immediately without touching the budget at all - fixes the bug directly

**`test_workflow_budget.py` / `test_workflow_retry.py`**
- Now construct and inject their own isolated `BudgetManager`, closing the gap that made them look isolated without actually being isolated

**`test_workflow_idempotent_advance.py` (new)** — three scenarios, all passing and idempotent:
1. Five repeated `get_next_step()` calls on the same step leave the reservation at exactly its original amount the whole time - never grows, never collapses to zero, never blocks
2. The step still approves normally afterward, converting the (undisturbed) reservation to real spend
3. Confirms the injected `BudgetManager` is what actually gets mutated, and the shared global singleton is never touched - the exact isolation check the first (flawed) probe got wrong

### ✅ Validation

- `python -m py_compile` clean
- The exact failure was reproduced first (properly isolated this time), confirmed by the fix, then re-verified through the *real* CLI: `workflow next` called three times in a row on a feature-request's "Design Specification" step stayed stable and still approved cleanly afterward
- `test_workflow_idempotent_advance.py`: all 3 scenarios pass, run twice back-to-back
- Full suite (20 test files now): all pass

### 📝 Next Steps

- The same "called twice" review angle is worth applying to other today's-built call paths (e.g. `DepartmentHeadAgent.run()` called concurrently for the same agent, `retry_blocked_step()` called while a retry is already in flight) rather than assuming today's other checkpoints are equally clean
- No execution path exists for `ceo`/`tech_lead`/`product_coordinator` roles specifically
- `workflow_next()` still only shows the next step rather than auto-executing non-approval ones (deliberately left as-is)

### 📂 Files Modified

- `workflows.py` (budget-manager DI, idempotent `get_next_step()` fix)
- `test_workflow_budget.py` / `test_workflow_retry.py` (now inject an isolated `BudgetManager`)
- `test_workflow_idempotent_advance.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 TWENTY-SECOND CHECKPOINT TODAY: A SECOND, MORE SERIOUS CONCURRENCY BUG

**Summary:** The previous checkpoint's own Next Steps said to apply the same "called twice" review angle elsewhere rather than assume the rest of today's work was equally clean. Took that literally and looked at `TaskExecutor.execute_parallel()` - the one feature that predates today entirely (Day 1's "parallel execution") but which today's checkpoints (budget spend, workload tracking, analytics recording) gave real, observable failure consequences for the first time. Found a second, more serious bug: silent data loss under concurrent load, with zero errors reported to the caller.

### 🐛 The Bug

`TaskExecutor.get_agent_for_department()` caches one `DepartmentHeadAgent` per department and reuses it across every worker thread in the pool. Two tasks routed to the *same* department in the same `execute_parallel()` batch therefore call `run()` on the exact same agent object concurrently. Every mutation inside `run()` - `self.agent_state.add_task()`/`remove_task()`, the budget check and spend, `agent_state.record_performance()`, `analytics.record_task()` - is a non-atomic read-modify-write on state shared by every thread touching that department, with no lock anywhere.

Confirmed with a concrete repro: 30 tasks submitted to one department, processed with 8 worker threads. `execute_parallel()` reported **zero errors** - every task individually "succeeded" - but `analytics.get_agent_metrics()` showed only **28** `tasks_completed`, and the department's budget was short by exactly the two missing tasks' cost. Two completions' bookkeeping vanished into a lost-update race with no trace of failure anywhere a caller would see.

### ✅ What Changed

**`task_executor_v2.py`**
- `DepartmentHeadAgent.__init__` gains `self._lock = threading.Lock()`
- `run()` is now a thin wrapper that acquires the lock and delegates to a new `_run_locked()` holding the original body - same fix as checkpoint 21's `get_next_step()`, but here the fix is "serialize this agent's work" rather than "make this call idempotent," since the correctness problem is genuinely about protecting one agent's mutable state across threads

**`test_concurrent_same_department.py` (new)** — three scenarios, all passing and idempotent:
1. 30 concurrent same-department tasks (8 workers) record exactly 30 completions and exactly `30 * hourly_rate` spent - not fewer, and workload settles back to exactly `0`
2. The same stress scenario repeated three times stays correct each time - a race that only shows up occasionally would still be a real bug, so "passed once" wasn't good enough
3. Four different-department tasks still complete well under a wall-clock bound that would only be possible if they ran concurrently, confirming the fix serializes only *same*-department work and doesn't collapse the whole feature into sequential execution

### 🔧 Design Decisions

- **Whole-method lock, not fine-grained locks scattered across `agent_state.py`/`budgets.py`/`performance.py`.** All the at-risk mutations funnel through this one method for a given agent; locking at that single choke point guarantees nothing is missed, at the cost of serializing a real (non-mock) LLM call's network latency for same-department tasks too. That's the correct tradeoff: correctness over a micro-optimization that would need three separate modules' internals touched and re-verified to get right, and different-department tasks - the common case - are unaffected.
- **Verified the fix doesn't just fix task 1 - reran the exact repro three times, plus a wall-clock check that cross-department parallelism survived.** The stress test is randomized-timing-dependent by nature; a single passing run proves less than three, and "the bug is gone" isn't the same claim as "concurrent code still runs concurrently."

### ✅ Validation

- `python -m py_compile` clean
- The exact 30-task repro re-run three times after the fix: `tasks_completed`, `workload`, and `spent` exactly correct every time (previously non-deterministic and short)
- Re-verified through the real CLI: 10 tasks submitted to `engineering` in one batch, processed in parallel, `report` showed exactly `Total Tasks: 10` and `Budget Spent: $2,100.00` (`10 * $210/hr`, `engineering_head`'s real config-derived rate) - no loss
- `test_concurrent_same_department.py`: all 3 scenarios pass, run twice back-to-back
- Full suite (21 test files now): all pass

### 📝 Next Steps

- No execution path exists for `ceo`/`tech_lead`/`product_coordinator` roles specifically
- `workflow_next()` still only shows the next step rather than auto-executing non-approval ones (deliberately left as-is)
- Two real bugs found by deliberate review in two consecutive checkpoints suggests a third pass is worth doing before assuming the review is complete - `agent_decisions.py`'s `find_best_delegate()` and `OrganizationDecisionMaker` haven't been looked at with this lens yet

### 📂 Files Modified

- `task_executor_v2.py` (per-agent lock around `run()`)
- `test_concurrent_same_department.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 TWENTY-THIRD CHECKPOINT TODAY: REVIEWING agent_decisions.py

**Summary:** Continuing the review thread from the previous two checkpoints' Next Steps, read `agent_decisions.py` end to end - `AgentDecisionEngine.decide()`, `find_best_delegate()`, and `OrganizationDecisionMaker` - none of which had been looked at with a "find the bug" lens today, only exercised through their existing tests. One clear, safe cleanup; two findings documented but deliberately not changed, because "fix" would mean guessing at intended business logic rather than correcting an objectively wrong value.

### ✅ What Changed

**`agent_decisions.py`**
- `decide()`'s final `DecisionResult` had `decision="execute" if not needs_approval else "execute"` - both branches of that ternary produce the identical string. Simplified to `decision="execute"`. Purely cosmetic: `approval_required=needs_approval` (a separate field, correctly set) is what `task_executor_v2.py`'s `run()` actually branches on, so this never affected behavior - confirmed by re-running the full suite before and after with identical results.

### 🔍 Two Findings, Documented But Not Changed

- **`should_execute()` returning `False` with no available delegate silently falls through to executing anyway.** `decide()`'s "can't execute at all" branch explicitly escalates when `find_best_delegate()` returns nothing; the "can execute but shouldn't" branch has no matching `else` - if there's no one to delegate to, control just falls past the `if` into the "we're executing" section below, producing an ordinary `execute` decision with no trace that the agent's own preference said no. This could be a bug (the two branches are asymmetric for no clear reason) or could be the intended real-world fallback ("nobody else can take it, so do it despite low affinity or a full plate") - it's genuinely ambiguous without knowing which the original design meant, and either fix (add an escalate `else`, or leave it and just note it in the reasoning string) changes actual decision outcomes rather than correcting a value that's obviously wrong. Left alone rather than guessed at.
- **`can_execute()`'s `needs_approval_over_50k` constraint checks `context.task_id.startswith("high_budget")`** - a string-prefix convention from Day 1's test fixtures. `task_executor_v2.py`'s real `decide_on_task()` constructs `task_id` as `f"task_{int(time.time())}"`, which never matches that prefix, so this constraint is permanently dead in the actual running system - real budget enforcement happens entirely through today's `budgets.py`/`BudgetManager` path instead. Not fixed (removing dead code that predates today isn't the same kind of low-risk cleanup as the ternary above, and the constraint mechanism itself - `AgentProfile.constraints` as free-text strings matched by convention - is a broader design question, not a one-line correction).

### 🔧 Design Decisions

- **Not every finding from a review pass gets changed.** The previous two checkpoints fixed confirmed bugs with objectively wrong output (lost data, corrupted state) where the correct behavior was unambiguous. These two findings are different in kind - correcting them means choosing an intended behavior the original author never wrote down, which is a design decision for whoever owns this system, not a bug fix. Recording them clearly here is more honest than picking one interpretation and shipping it as if it were obviously right.

### ✅ Validation

- `python -m py_compile` clean
- Full suite (21 test files) re-run before and after the one change, byte-for-byte identical pass results, confirming the ternary simplification changed nothing observable

### 📝 Next Steps

- The two documented findings above are decisions for a human to make, not further autonomous fixes
- No execution path exists for `ceo`/`tech_lead`/`product_coordinator` roles specifically (this review pass reconfirms `OrganizationDecisionMaker` is exercised only by tests, never by the real system)
- `workflow_next()` still only shows the next step rather than auto-executing non-approval ones (deliberately left as-is)

### 📂 Files Modified

- `agent_decisions.py` (dead ternary simplified)
- `DAILY_PROGRESS.md` (this report)

---

## 🎯 TWENTY-FOURTH CHECKPOINT TODAY: THE CONCURRENCY FIX HAD ITS OWN RACE CONDITION

**Summary:** Stress-tested checkpoint 22's own fix rather than trusting a single clean run - and it wasn't actually clean. Running the exact 15-department, 5-tasks-each concurrent load repeatedly (not once) failed roughly 1 in 4 times, in a way checkpoint 22's per-agent lock should have prevented. The lock itself was correct; what wasn't protected was *creating* the locked object in the first place.

### 🐛 The Bug

`TaskExecutor.get_agent_for_department()` caches one `DepartmentHeadAgent` per department with a plain `if department not in self.agents: self.agents[department] = DepartmentHeadAgent(...)` - classic check-then-act, no lock. Two worker threads racing to process the *first* task ever routed to a brand-new department can each see "not cached yet" and each construct their own separate `DepartmentHeadAgent` - each with its own separate `threading.Lock()` from checkpoint 22. Two objects for "the same" department don't share a lock, so that fix did nothing to protect them from each other. `AgentRegistry.register()` had the identical check-then-act pattern one layer down, for the same reason.

Confirmed by running the checkpoint-22 repro (30 same-department tasks) many times cleanly, then testing a *different* shape - 15 brand-new departments, 5 tasks each, 16 workers - which failed about 1 run in 4: a department's own recorded completions short by exactly the number of racing duplicate-agent creations, or the shared `expense_log` missing an entry.

### ✅ What Changed

**`task_executor_v2.py`**
- `TaskExecutor.__init__` gains `self._agents_lock = threading.Lock()`
- `get_agent_for_department()` now uses double-checked locking: the fast path (agent already cached) never touches the lock; only first-creation re-checks inside it

**`agent_state.py`**
- `AgentRegistry.__init__` gains `self._register_lock = threading.Lock()`; `register()` gets the same double-checked-locking treatment, for defense in depth at the actual source of the shared state - not just the one call path (`DepartmentHeadAgent.__init__`) that happens to be protected transitively by the `TaskExecutor` fix today

**`test_concurrent_first_creation.py` (new)** — two scenarios, all passing and idempotent:
1. The 15-brand-new-departments/5-tasks-each/16-workers scenario run 5 times in a row: every run gets exactly 75 total completions, exactly 75 `expense_log` entries, and - checked individually, not just as an aggregate - every single department gets exactly its own 5, not just the right sum
2. 50 concurrent calls to `get_agent_for_department()` for one never-before-seen department, checked directly: exactly one `DepartmentHeadAgent` object (by identity, not just by department name) is ever created

### 🔧 Design Decisions

- **Distrust a single clean run of a concurrency fix.** Checkpoint 22's fix was correct as far as it went and passed its own test every time - the bug it missed was in a different part of the same code path, only visible under a different load shape (many first-time departments, not many repeats of one). "The lock exists and the test passes" isn't the same claim as "this is race-free" - only running many trials of several different shapes earns that.
- **Double-checked locking, not a lock held for the whole method.** The common case (an already-cached agent, which is nearly every call after the first) never touches the lock at all; only the narrow first-creation window pays for it.
- **Fixed it at both the call site and the source.** `TaskExecutor`'s fix alone would have covered the one path exercised today, but `AgentRegistry.register()`'s identical unprotected pattern is a landmine for any future caller that doesn't happen to go through `TaskExecutor` first - fixed there too rather than declaring it out of scope.

### ✅ Validation

- `python -m py_compile` clean
- The exact bug reproduced first (roughly 1-in-4 failure rate across 15 manual runs), then the fix verified against 15 consecutive clean runs of the same load with zero failures
- `test_concurrent_first_creation.py`: both scenarios pass, run twice back-to-back
- Full suite (22 test files now): all pass

### 📝 Next Steps

- A third stress shape worth trying before assuming this area is now clean: many *different* department names created concurrently while an *existing* department is simultaneously under heavy same-department load, mixing both race windows in one run
- No execution path exists for `ceo`/`tech_lead`/`product_coordinator` roles specifically
- The two `agent_decisions.py` findings from the previous checkpoint remain open design questions, not further autonomous fixes

### 📂 Files Modified

- `task_executor_v2.py` (`TaskExecutor._agents_lock`, double-checked locking in `get_agent_for_department()`)
- `agent_state.py` (`AgentRegistry._register_lock`, double-checked locking in `register()`)
- `test_concurrent_first_creation.py` (new)
- `DAILY_PROGRESS.md` (this report)

---

# Daily Progress Report - September 9, 2026

## 🎯 PHASE 3 (RESOURCES): BUDGET & CAPACITY MANAGEMENT

**Summary:** Day 2 implementation. Phases 1, 2, and 4 (agent specialization, workflows, analytics) were already in place but agents could execute, delegate, and get approved for work as if money and headcount were unlimited. Today's work grounds those decisions in finite resources: department budgets that can run out, and staffing capacity that can be over- or under-utilized.

### ✅ What Was Built

**`budgets.py` (~275 lines) — new module**

- `ExpenseRecord`: a single committed spend (department, amount, category, task/agent references, timestamp)
- `DepartmentBudget`: allocation vs. spend vs. *reservations* for one department
  - `available()` / `utilization_pct()` / `can_afford()`
  - `reserve()` / `release_reservation()` / `commit_reservation()` — lets a workflow approval gate hold funds before they're actually spent, so two concurrent requests can't both pass a check against the same uncommitted dollars
- `BudgetManager`: registry + JSON persistence (`data/budgets.json`), mirroring the pattern in `agent_state.AgentRegistry` and `performance.PerformanceAnalytics`
  - `allocate()`, `request_expense()`, `reserve_funds()`, `confirm_reservation()`, `cancel_reservation()`
  - `approve_decision(decision, department)`: bridges `agent_decisions.DecisionResult` into a real budget check instead of the mocked `budget_available: float` the CEO's `OrganizationDecisionMaker.approve_decision()` currently takes
  - `organization_summary()`, `over_budget_departments()` for org-wide rollups and alerts
- `CapacitySnapshot` / `CapacityManager`: reads the *existing* `agent_registry` (no new state to keep in sync) to report per-department headcount vs. workload
  - `snapshot()`, `is_over_capacity()`, `organization_report()`
  - `recommend_actions()`: flags departments to hire into (over-utilized) or reassign work out of (idle), same shape as `performance.get_recommendations()`

**`config.json`**
- Added `monthly_budget` to each department (engineering $50k, sales $35k, design $30k, support $25k, research $20k) so `BudgetManager` has real starting allocations to seed from instead of requiring manual setup.

**`test_budgets.py` (~165 lines)** — five scenarios, all passing:
1. Allocation, spending, and rejecting a request that would overspend
2. Reserve → confirm / the reservation blocking a second request that would exceed what's left
3. Organization-wide summary and the over-budget-department alert
4. A `DecisionResult` requiring approval getting checked against a real department budget
5. Capacity snapshot + recommendation on an isolated agent registry (busy vs. idle agent)

### 🔧 Design Decisions

- **Reservations, not just check-then-spend.** A naive `if amount <= available: spend()` has a race between an agent's decision and a leader's approval. Modeling reservations as first-class (`DepartmentBudget.reserved`) means a workflow's approval step can hold funds the moment a request is made, not just when it's granted.
- **Capacity reads agent_state, doesn't duplicate it.** `CapacityManager` computes snapshots from `agent_registry.all()` (`max_concurrent_tasks`, `current_workload`) rather than tracking a second copy of headcount — one source of truth for "how busy is this agent."
- **Test isolation.** `test_budgets.py` uses its own data files (`data/test_budgets.json`, `data/test_agent_states.json`, cleaned up after each run) instead of the shared `data/agent_states.json`/`data/budgets.json`, so running the demo doesn't leave fake `capacity_test` agents or throwaway ledgers in the committed state.
- **Left `agent_decisions.py` untouched.** Rather than changing `OrganizationDecisionMaker.approve_decision()`'s signature (which `test_agent_decisions.py` already exercises with a raw float), `BudgetManager.approve_decision()` is an additive bridge — lower risk, and the two can be reconciled once budgets are wired into the actual task execution path.

### ✅ Validation

- `python -m py_compile` clean on all `.py` files in the repo
- `python3 test_budgets.py`: all 5 scenarios pass
- Re-ran `test_agent_decisions.py`, `test_performance.py`, `test_workflows.py`: still pass, confirming nothing in the existing system was touched

### 📝 Next Steps

- Wire `BudgetManager`/`CapacityManager` into `task_executor_v2.py` so department heads actually check budget/capacity before executing or delegating (currently `budgets.py` is a standalone, tested module — not yet called from the execution path)
- Use `reserve_funds()`/`confirm_reservation()` inside `workflows.py`'s existing "Budget Approval" step instead of the current no-op approval gate
- Reconcile `OrganizationDecisionMaker.approve_decision()`'s mocked cost/budget with `BudgetManager.approve_decision()`
- Add a spend/capacity view to `performance.generate_report()` so a single report covers quality, cost, and resource utilization

### 📂 Files Modified

- `budgets.py` (new)
- `test_budgets.py` (new)
- `config.json` (added `monthly_budget` per department)
- `DAILY_PROGRESS.md` (this report)

---

# Daily Progress Report - September 8, 2026

## 🎯 PHASE 1 & 2 FOUNDATION: COMPLETE

**Summary:** Day 1 implementation of agent specialization, autonomous decision-making, workflow orchestration, and performance analytics. System now has foundational architecture for autonomous business simulation.

### ✅ Major Components Delivered

#### Phase 1: Agent Specialization

1. **agent_state.py** (~250 lines)
   - `AgentProfile`: Defines agent archetype, expertise, capabilities, constraints
   - `PerformanceMetrics`: Tracks quality, speed, cost, error rate, satisfaction
   - `RelationshipScore`: Trust scores and collaboration history with other agents
   - `AgentState`: Complete agent including profile, metrics, relationships, workload
   - `AgentRegistry`: Persistent registry for all agents with load/save

2. **agent_decisions.py** (~200 lines)
   - `DecisionContext`: Task information requiring decision
   - `DecisionResult`: Decision with reasoning and confidence
   - `AgentDecisionEngine`: Autonomous decision-making logic
     - `can_execute()`: Capability and capacity checks
     - `should_execute()`: Preference and affinity-based decisions
     - `find_best_delegate()`: Ranking algorithms for task delegation
     - `requires_approval()`: Determines approval requirements
     - `decide()`: Main decision workflow
   - `OrganizationDecisionMaker`: Leadership-level decision approval

3. **task_executor_v2.py** (Enhanced - ~200 additions)
   - Integrated AgentState with task execution
   - Autonomous decision-making in DepartmentHeadAgent
   - Performance tracking per task (quality, cost, time)
   - Workload management and availability tracking
   - Agent learning preference updates
   - Full test suite demonstrating decisions

#### Phase 2: Workflow Orchestration

1. **workflows.py** (~400 lines)
   - WorkflowTemplate: Reusable workflow definitions
   - WorkflowInstance: Running instances with state
   - WorkflowStep: Individual tasks with dependencies
   - WorkflowEngine: Orchestrates multi-step processes
   - Approval gates and step sequencing
   - Pre-built templates:
     - Feature Request (7-step process)
     - Bug Fix (4-step fast track)
   - Full status tracking and rejection handling

#### Phase 4: Performance Analytics

1. **performance.py** (~350 lines)
   - AgentMetrics: Per-agent performance tracking
   - DepartmentMetrics: Aggregated department stats
   - SystemMetrics: Organization-wide KPIs
   - PerformanceAnalytics: Analysis engine
   - Top performer ranking by multiple metrics
   - Automatic recommendations for optimization
   - JSON persistence and trend analysis

#### Configuration

1. **config.json - Agent Definitions**
   - 8 agent profiles defined:
     - **LeaderAgent**: CEO (strategy, budget allocation)
     - **ManagerAgents**: 5 department heads (delegation, quality control)
     - **SpecialistAgent**: Tech lead (architecture, mentoring)
     - **CoordinatorAgent**: Product coordinator (cross-functional workflow)
   - Expertise areas, capabilities, constraints, capacity limits

### 📊 Comprehensive Metrics

| Metric | Value |
| -------- | ------- |
| **Files Created** | 5 new core modules |
| **Lines of Code** | 1,400+ lines |
| **Test Files** | 3 comprehensive test suites |
| **Code Quality** | Clean, well-documented, typed |
| **Compilation** | ✅ 100% pass |
| **Test Coverage** | All major features demonstrated |
| **Git Commits** | 2 commits (2 kB total) |
| **Time Spent** | ~2.5 hours |

**System Components Implemented:**

- Agent specialization architecture ✅
- Autonomous decision-making engine ✅
- Workflow orchestration engine ✅
- Performance tracking & analytics ✅
- Integration with existing task executor ✅
- Multi-agent testing framework ✅

### 🔧 Technical Details

**Key Features Implemented:**

- Dataclass-based state management (immutable, serializable)
- JSON persistence for agent profiles and metrics
- Performance tracking with running averages
- Relationship trust scores with collaboration history
- Skill-level matching and workload constraints
- Multi-factor decision ranking (skill, affinity, workload, trust)
- Support for agent types: Leader, Manager, Specialist, Coordinator

**Design Decisions:**

- Used dataclasses for clean, type-safe state objects
- Registry pattern for agent discovery and persistence
- Affinity learning as +1 to -1 scale for task type preferences
- Approval gates based on skill level, complexity, and cost thresholds
- Delegation algorithm ranks candidates by multiple factors (not just skill)

### 🔗 Integration Points

- **core.py**: Will integrate AgentRegistry with EventBus
- **task_executor_v2.py**: Will use AgentDecisionEngine for task routing
- **main_v2.py**: CLI will load agents from registry
- **llm_provider.py**: Agent skill levels will influence provider selection

### 📝 Phase 1 - Day 2 Update: INTEGRATION COMPLETE

**Completed:**

1. ✓ Integrated AgentState with task_executor_v2.py
2. ✓ Updated DepartmentHeadAgent to use decision engine
3. ✓ Added performance tracking to task execution
4. ✓ Created comprehensive test suite (test_agent_decisions.py)
5. ✓ Validated end-to-end autonomous decisions

**New Features:**

- DepartmentHeadAgent now makes autonomous decisions (execute/delegate/escalate)
- Performance metrics tracked per task execution
- Agent learning preferences updated based on results
- Workload management integrated
- Relationship trust system working
- Full test demonstration of all systems

**Test Results:**

- Agent profile registration: PASS
- Decision-making scenarios: PASS
- Performance tracking: PASS
- Delegation logic: PASS
- Relationship management: PASS
- JSON persistence: PASS

### 📝 Next Steps (Tomorrow)

**Phase 1 - Day 3:**

1. Integrate agent learning from existing task results
2. Build approval workflow integration with TaskExecutor
3. Test multi-agent delegation chains
4. Create performance analytics dashboard

### 💡 Key Achievements

✨ **Agents now have:**

- Identity and expertise profiles
- Memory of past performance
- Learned preferences for task types
- Relationships and trust with other agents
- Capacity constraints and availability tracking
- Autonomous decision-making capability

🧠 **Decision logic enables:**

- Smart delegation based on multiple factors
- Approval routing based on complexity/cost
- Escalation when no suitable agent found
- Learning from task results over time

### ⚠️ Known Gaps (Addressed Tomorrow)

- Agent initialization in existing system
- Tie-in with EventBus for decision logging
- Task result feedback loop for performance updates
- Relationship updates after collaboration

---

**Status:** ✅ **COMPLETE** - Phase 1 foundation established

**Next Session:** Integrate with existing task executor and test autonomous decisions

**Commit Message:** `[PHASE-1] Agent specialization foundation: archetypes, state management, decision engine`
