# Research Log

Findings from the daily research pass, newest first. Exists so each run
builds on what the last one learned instead of re-researching the same
ground, and so a decision to *not* adopt something is recorded with its
reasoning rather than relitigated every week.

**Rules for entries**
- Date everything. Star counts, licenses and maintenance status all move.
- Record the **license by name** and flag source-available licenses dressed
  as open source (BSL, SSPL, Elastic, PolyForm, "modified Apache").
- Judge maintenance by **last commit**, not stars. Several 50k-star projects
  in this log are archived or frozen.
- "Nothing changed" is a valid entry. Do not manufacture findings.
- **Research informs design; it never licenses adding a dependency.** The
  zero-dependency constraint is a project decision, not a default to be
  overturned by a good-looking library.

---

## 2027-01-01 — Slice 1: model/provider landscape (NOTHING ACTIONABLE - ALL THREE LINEUPS STILL CURRENT)

Per checkpoint 143's rotation note (`3→5→6→1→4→2`, slice 6/security done
2026-12-31), this session's slice is 1: model/provider landscape -
`llm_provider.py` hardcodes model IDs for all three real providers
(`claude-sonnet-5`/`claude-opus-5`, `gpt-6-sol`/`gpt-6-luna`,
`nvidia/nemotron-3-ultra-550b-a55b`), and a silent deprecation degrades
real tool-calling turns the same way checkpoint 142 found for the OpenAI
lineup a retirement ago.

**Anthropic (`claude-sonnet-5`, `claude-opus-5` - `llm_provider.py` lines
154-155/400-401).** `WebFetch` against `platform.claude.com`'s own model
deprecations table (2027-01-01): both listed `Active`, `Deprecated: N/A`.
Tentative retirement dates are `claude-sonnet-5`: not sooner than June 30,
2027; `claude-opus-5`: not sooner than July 24, 2027 - both roughly six
months out, and Anthropic's own policy gives at least 60 days' notice
before any retirement actually lands. Newer dated snapshots exist in the
same family (`claude-sonnet-5-6`/`claude-opus-5-6`, this session's own
runtime model per its system context) but adopting a newer snapshot ahead
of any deprecation notice is a design preference, not a risk finding -
noted, not actioned, consistent with "research informs design; it never
licenses a change nobody asked for."

**OpenAI (`gpt-6-sol`, `gpt-6-luna` - checkpoint 141/142's lineup).**
`WebSearch` found no evidence either model is itself being retired; both
still appear only as *replacement targets* for other models being retired
(GPT-4o/GPT-4.1 families -> `gpt-6-luna` on January 14, 2027, already
known since checkpoint 141; `gpt-5.1`/`gpt-5.3-codex` -> `gpt-6-sol` and
`gpt-5.4-nano` -> `gpt-6-luna`, both dated April 1, 2027, not January).
Several sources were third-party blogs repeating OpenAI's own
`developers.openai.com/api/docs/deprecations` page rather than independent
confirmations - treated as corroborating, not authoritative, per this
log's existing sourcing standard. Checkpoint 142's `reasoning_effort="none"`
fix for `_call_openai_tools` was not re-verified against new OpenAI
documentation this session (no code or API surface changed since
2026-12-30 that would invalidate it); re-confirming that specific claim
from OpenAI's own current docs, rather than the secondary sources
checkpoint 142 already cited, remains open for a future model/provider
slice if time allows.

**Nvidia (`nvidia/nemotron-3-ultra-550b-a55b` - `llm_provider.py:290`).**
No scheduled deprecation found. `WebSearch` did surface several
`forums.developer.nvidia.com` threads (most recent within the past few
weeks) reporting this exact model/function returning HTTP 400 `"DEGRADED
function cannot be invoked"` on NVIDIA's hosted `build.nvidia.com`
endpoint, sibling models on the same platform reportedly unaffected.
**Checked against this repo's actual code, not just the forum reports**:
`_call_nvidia()` already wraps the whole API call in a bare
`try/except Exception`, already prints a truncated warning and falls back
to `_mock_response()` on any failure (`llm_provider.py:280-308`) - the
exact same shape every other real-provider method in this file uses
(`_call_gemini`, `_call_groq`). A `DEGRADED`/HTTP 400 response from the
SDK raises like any other API error, so it is caught and degraded
identically to an invalid key or a network timeout; nothing in this
repo's code path is broken by it, live or otherwise. **Verdict: not
actionable in code.** This looks like a transient upstream outage on
NVIDIA's free-tier hosted function (user reports, not an announced
retirement) that this project's existing graceful-degradation design
already absorbs without a crash or a fabricated response; there is no
`NVIDIA_API_KEY` configured in this container to confirm live either way,
consistent with every other real-provider check this log has made. Worth
a one-line note for a future slice 1 pass to see whether the forum
reports persist or resolve, not a code change today.

**Verdict: nothing to change in `llm_provider.py` this session.** All
three real-provider model IDs are confirmed current as of 2027-01-01;
the one live issue found (Nvidia's hosted endpoint) is an upstream
availability problem this project's own fallback design already handles
correctly, not a code defect. Today's build task came from priority 3
(a demonstrated defect in an unaudited corner - `performance.py`'s report
generator) rather than from this research pass, per the routine's own
"if research turns up nothing actionable, audit and build anyway" rule.
Next in rotation: slice 4 (durable execution/persistence - relevant only
if Postgres is ever on the table; standing answer has been "not yet" each
time it's come up).

---

## 2026-12-31 — Slice 6: security advisories (NOTHING ACTIONABLE, ONE PATTERN CHECKED AND DOCUMENTED)

Per checkpoint 142's rotation note (`3→5→6→1→4→2`, slice 5/observability
done 2026-12-30), this session's slice is 6: security advisories touching
anything this project runs, or any pattern it uses.

**`fcntl.flock`-based locking (this project's own pattern, checkpoints
100-142).** `WebSearch` for recent advisories against file-locking in
Python turned up CVE-2025-68146, CVE-2026-22701, and PYSEC-2026-1374/1375
- all against **`filelock`**, a third-party PyPI package, not against
stdlib `fcntl` itself: TOCTOU/symlink races in how `filelock` creates or
opens its lock files (`SoftFileLock`, and `UnixFileLock` when an attacker
can plant a file at the lock path first). This project depends on neither
`filelock` nor any PyPI package (zero-dependency, by design) - it calls
`fcntl.flock()` directly on a `Path(...).with_suffix(".lock")` it opens
itself in `budgets.py`/`workflows.py`/`agent_state.py`/`performance.py`'s
`_locked()`. **Checked rather than assumed clear**: PYSEC-2026-1375's own
advisory text names the exact mechanism - `fcntl.flock()` only serializes
concurrent *holders* of an already-open file descriptor; it does nothing
about a symlink planted at the lock path *before* `open()` resolves it.
This project's `_locked()` implementations have that identical shape
(`open(self.lock_file, "a+")` then `flock()`), so the same race exists in
principle. **Verdict: not actionable here.** This project's threat model
has no privilege or trust boundary for it to cross - `data/*.lock` lives
in this project's own `data/` directory, written and read by the one
local OS user running the CLI/dashboard, not shared with an untrusted
party who could plant a symlink there first. The advisory's real target
(`filelock`) is library code meant to be safe for arbitrary callers,
including ones running as a different, less-trusted user than whoever
owns the lock directory; this project has no such caller. Documented here
so a future session doesn't need to re-derive this when `filelock`'s next
CVE shows up in the same search - the question was already asked and
answered, not skipped.

**stdlib `json` vs. `orjson` (third-party, not used here).** A widely
reported December 2026 disclosure (Trail of Bits/OpenAI) found unpatched
flaws in `orjson` - a hash-collision key-substitution bug
(CVE-2026-111182) and two serialization bugs affecting deeply nested
arrays and NumPy float64 arrays. Not applicable: this project uses only
stdlib `json`, never `orjson`, consistent with the zero-dependency rule.
Mentioned here only because the researchers' own remediation advice was
"migrate to Python's standard `json` module" - confirmation this
project's existing choice is the one being recommended as the safer
fallback, not a reason to change anything.

**CPython security releases (3.14.11 / 3.15.3, reported around
2026-12-08).** General CPython security fixes (unrelated to `json` or
`subprocess` specifically - one named fix strips `sys.path[0]` from
`tar`/`gzip`/`zipfile` CLI tools, none of which this project uses). This
container runs Python 3.13.18. No project file pins an interpreter version
(no `pyproject.toml`/`requirements.txt` - zero-dependency, nothing to
pin), so keeping the interpreter patched is an environment/ops decision
outside this repo's code, not something a session here can action.

**Verdict: nothing to change in this codebase.** Both halves of this
check (the locking pattern we actually use, and the JSON library we
actually use) came back either genuinely inapplicable or already doing
the recommended thing. Next in rotation: slice 1 (model/provider
landscape, last fully checked 2026-12-29/12-30 for the OpenAI lineup
specifically - still the highest-value recurring check given how
directly a silent provider break hits this system).

---

## 2026-12-30 — Scoped check: gpt-6-sol/gpt-6-luna tool-calling constraints (ONE REAL GAP FOUND, FIXED) + Slice 5 re-check: observability (STILL UNCHANGED)

**Scoped to today's build, before writing it**: checkpoint 141 (2026-12-29)
swapped `llm_provider.py`'s `OPENAI_MODELS_TO_TRY` from non-reasoning
models (`gpt-4o`, `gpt-4-turbo`) to reasoning models (`gpt-6-sol`,
`gpt-6-luna`), shared between `_call_openai` and the tool-calling
`_call_openai_tools`. That checkpoint verified the model IDs themselves
are real and current (`WebSearch` against `developers.openai.com/api/docs/
models/gpt-6-sol` and `.../gpt-6-luna` directly) but did not check whether
either model's *tool-calling* behavior differs from the non-reasoning
models it replaced - reasoning models are a different calling convention,
not just a different string. Checked that specifically this session,
since `_call_openai_tools` is exactly the code path affected.

**Finding: it does, and it broke something.** `WebSearch` against OpenAI's
own model docs for both IDs, corroborated by Vercel AI Gateway's and
OpenRouter's parameter tables and a community bug report for the
equivalent gpt-5.6 generation: both `gpt-6-sol` and `gpt-6-luna` default
to `reasoning_effort="medium"`, and **Chat Completions function/tool
calling for both is restricted to `reasoning_effort="none"`** - any other
value either drops `tool_calls` from the response or is rejected outright
(OpenAI's own documented fix is either the Responses API, or
`reasoning_effort="none"` on Chat Completions). `_call_openai_tools`
still called `chat.completions.create()` with no `reasoning_effort` at
all, so every real tool-calling turn against the new lineup would have
been silently broken for any deployment with a configured
`OPENAI_API_KEY` - the exact "deprecation/model-swap degrades the system
silently" risk this research slice exists to catch, just one call
signature deeper than checkpoint 141 checked. Also checked, so the fix
isn't applied blind: both `gpt-6-sol` and `gpt-6-luna` are confirmed to
*accept* `reasoning_effort="none"` (unlike GPT-6 Astra, which rejects
`none` outright per OpenRouter's table) - so the single hardcoded value
is safe for the two models actually in the lineup today, not assumed
safe for any future model that might be added.

Also re-confirmed `gpt-6-sol` itself (not `gpt-6.2-sol`, which several
lower-quality aggregator sites floated) is OpenAI's real, current default
snapshot name, directly from `developers.openai.com/api/docs/models/
gpt-6-sol` - one search surfaced a naming conflict between `gpt-6-sol`
and `gpt-6.2-sol` across different secondary sources, so this didn't take
checkpoint 141's identification on faith a second time either.

**Fixed this session** - see `DAILY_PROGRESS.md` checkpoint 142.

**Slice 5 re-check (observability), scheduled next after slice 3's
2026-12-29 agent-frameworks check in the `3→5→6→1→4→2` cycle — note for
whoever reads 2026-12-29's entry next: it is headed "Slice 2" but its
actual content is the slice-3 topic (agent frameworks); that looks like a
mislabel, not a real slice-2 (MCP spec) check, and this entry's "next
slice" derivation follows the *content* (slice 3 done) rather than the
label. Flagging the mislabel here instead of silently re-deriving and
saying nothing, since a second silent mis-derivation is exactly how a
rotation pointer gets permanently lost — re-verify independently before
trusting this note too.**

`WebSearch` for OTel GenAI semantic-convention stabilization and Langfuse
changes since 2026-12-25's ("BOTH UNCHANGED") and 2026-12-18's (structural
repo-move) checks. **Nothing new found.** Every source returned is dated
through September 2026 at the latest; none reports a stability-label
change from Development, and none mentions a Langfuse update newer than
2026-12-25's check. The `semantic-conventions-genai` repo split
(semconv v1.42.0, 2026-06-12) already recorded at 2026-12-18 is still the
most recent structural fact available. **Verdict unchanged**: still
Development status, still a watch item for this project's own `_emit()`
event-naming vocabulary, not an action item — this project has no
OpenTelemetry instrumentation and the zero-dependency constraint keeps
adopting the SDK itself out of scope regardless.

**No dependency change.**

Sources: [GPT-6 Sol model docs](https://developers.openai.com/api/docs/models/gpt-6-sol.md), [GPT-6 Luna model docs](https://developers.openai.com/api/docs/models/gpt-6-luna.md), [OpenRouter: OpenAI GPT-6 Sol](https://openrouter.ai/openai/gpt-6-sol/llms.txt), [Vercel AI Gateway: gpt-6-luna](https://vercel.com/ai-gateway/models/gpt-6-luna), [OpenRouter GPT-6 migration cookbook](https://openrouter.ai/docs/cookbook/evaluate-and-optimize/model-migrations/gpt-6), [OpenAI community: gpt-5.6 Chat Completion reasoning effort bug](https://community.openai.com/t/gpt-5-6-chat-completion-reasoning-effort-bug-behavior-change/1386454.md), [OTel GenAI semantic conventions status (dev.to)](https://dev.to/azena-ai/opentelemetrys-genai-semantic-conventions-are-not-stable-yet-heres-what-actually-shipped-in-2026-3mke), [semantic-conventions-genai repo](https://github.com/open-telemetry/semantic-conventions-genai)

---

## 2026-12-29 — Slice 1 re-confirmation (unscheduled, fed today's build) + Slice 2: agent frameworks modeling an org (STILL NO)

**Unscheduled slice-1 re-check, done because checkpoint 140's Next Steps flagged it as "still open, still real priority for a near-term session"**: checkpoint 139 (2026-12-27) found `gpt-4-turbo`'s OpenAI shutdown (Oct 23, 2026, already past) but left a secondary, unconfirmed report of a Jan 14, 2027 retirement for `gpt-4o`/`gpt-4o-mini`/`gpt-4.1`/`gpt-4.1-mini` as "not yet confirmed on OpenAI's own deprecations page." Confirmed this session via `WebSearch` against `developers.openai.com/api/docs/deprecations` directly (the page itself was unreachable with `WebFetch` - `developers.openai.com` is outside this session's allowed network hosts - so this relies on the search snippet's direct quotes from that page plus four independent secondary sources that all agree: dev.to (two independent posts), chatfin.ai, codersera.com, digitalapplied.com):

- **`gpt-4-turbo` and `gpt-3.5-turbo`: both shut down 2026-10-23.** (`gpt-3.5-turbo` is newly confirmed this session - checkpoint 139 only checked `gpt-4-turbo`. OpenAI's own model page for `gpt-3.5-turbo` lists it "Shut down," recommending `gpt-4o-mini" - itself one of the four models below, retiring in the same window.)
- **`gpt-4o`, `gpt-4.1`, `gpt-4o-mini`, `gpt-4.1-mini` (and their dated snapshots and fine-tunes): shut down 2027-01-14.** Recommended replacement per OpenAI's own table: `gpt-6-luna`. As of this session (2026-12-29) that is **16 days away**.
- Checked what `gpt-6-luna`/`gpt-6-sol` actually are before using either as a replacement, rather than taking the deprecation table's name on faith: both are real, current, documented model IDs on `developers.openai.com/api/docs/models/` (GPT-6 Astra is the flagship, launched Sept 3, 2026, succeeding GPT-5.6 Sol; GPT-6 Sol and GPT-6 Luna are the mid-tier/efficient-tier siblings, "half the cost of the 5.6 series" per TechCrunch).

**Net effect as of this commit, before today's fix**: of the three model IDs `_call_openai`'s fallback chain tried, two (`gpt-4-turbo`, `gpt-3.5-turbo`) were already dead and the third (`gpt-4o`) had 16 days left - the exact "deprecation degrades the whole system to mock silently" operational risk this slice exists to catch, now materialized rather than hypothetical. Not a live defect in this container specifically (no `OPENAI_API_KEY` is configured here, so the mock path is all that ever actually runs - same caveat checkpoint 138's entry noted), but it would bite any real deployment with a configured OpenAI key the moment `gpt-4o` itself goes dark, with no error surfaced beyond the provider silently downgrading to mock mid-run. **Fixed this session** - see `DAILY_PROGRESS.md` checkpoint 141.

**Slice 2 (scheduled next in the 3→5→6→1→4→2 cycle): agent frameworks that model an org.** `WebSearch` for frameworks modeling departments/budgets/capacity as a simulated organization turned up only 2026 enterprise-strategy commentary (Oliver Wyman on agents creating absorbed capacity rather than net value, a Salesforce piece floating org "digital twins" as a future direction, TechRepublic/vmblog pieces on AI agents competing for departmental budget line items) - framing and forecasting, not a shipped tool. **Still no.** Unchanged from every prior check of this slice.

Sources: [OpenAI: Retiring GPT-4o and older models](https://openai.com/index/retiring-gpt-4o-and-older-models), [GPT-4o and GPT-4.1 Leave OpenAI's API on January 14, 2027 (dev.to)](https://dev.to/gabrielanhaia/gpt-4o-and-gpt-41-leave-openais-api-on-january-14-2027-you-have-92-days-2n9b), [OpenAI API deprecations 2026-2027 (dev.to)](https://dev.to/max_bob/openai-api-deprecations-2026-2027-every-shutdown-date-and-recommended-replacement-gpt-4o-2ffm), [OpenAI Retires GPT-4o From the API on 14 Jan 2027 (ChatFin)](https://chatfin.ai/blog/openai-retires-gpt-4o-gpt-4-1-api-14-january-2027/), [GPT-4o Deprecation Migration Guide (CodersEra)](https://codersera.com/blog/gpt-4o-gpt-4-1-api-shutdown-migration-2026/), [GPT-6 Sol model docs](https://developers.openai.com/api/docs/models/gpt-6-sol.md), [GPT-6 Luna model docs](https://developers.openai.com/api/docs/models/gpt-6-luna.md), [OpenAI launches GPT-6 Astra (TechCrunch via search)](https://techcrunch.com/?p=3167633), [Oliver Wyman - What does an agentic IT organization look like](https://www.oliverwyman.com/content/dam/ow/en/documents/2026/what-does-an-agentic-it-organization-look-like.pdf)

---

## 2026-12-28 — Slice 4 re-check: durable execution / persistence (STDLIB `sqlite3` CHECKED, LICENSE LANDSCAPE CONFIRMED, VERDICT UNCHANGED)

Checked the current CPython 3.13/3.14 `sqlite3` docs directly rather than relying on memory. No WAL-specific change in 3.14's "What's New" - WAL mode itself isn't new, it's been available via `PRAGMA journal_mode=WAL` since SQLite 3.7.0 (2010) and exposed to `sqlite3` callers unchanged for years; nothing in this search surfaced a 3.13.x or 3.14 change to it. What *is* moving is transaction-control defaults: 3.12 added the keyword-only `autocommit` parameter/attribute to `Connection`, and the 3.14 docs still show its default as `LEGACY_TRANSACTION_CONTROL` (not yet flipped to `False` as CPython has said for several releases it eventually will) - `isolation_level` ("DEFERRED"/"EXCLUSIVE"/"IMMEDIATE"/`None`) still governs behavior only while a connection stays on that legacy default. Separately, 3.13 deprecated positional use of most `connect()` parameters, with full keyword-only enforcement (except `database`) landing in 3.15. None of this is a reason to move now, but it is the concrete fact behind this slice's standing architectural note: WAL mode's multi-reader/single-writer model is still the stdlib's own answer to exactly the cross-process torn-write problem `budgets.py`/`workflows.py`/`agent_state.py`/`performance.py` have now spent four checkpoints (137-140) hand-rolling `fcntl.flock` fixes for, file by file, and `sqlite3` reaching it needs nothing beyond what's already imported - this remains worth a line in any future "if we ever outgrow flat JSON files" note, not a trigger to act today.

Re-confirmed "still no" on a stdlib durable-execution primitive rather than assuming it: no module in 3.13/3.14's stdlib provides checkpoint/resume/replay semantics; the closest thing found was a python.org Discourse thread proposing a `@durable` decorator that compiles generators into picklable state machines - a discussion proposal, not a shipped feature, not worth tracking further until it lands (if it ever does).

On the framework side, judged by license name and last commit rather than stars: **Temporal**'s server repo (`temporalio/temporal`) is MIT-licensed per its own README, with a server module version published as recently as December 2026 - active, no license change (exact last-commit timestamp not independently nailed down this session; the search tool available couldn't fetch GitHub commit history directly). **Restate**'s server is **Business Source License 1.1** (converts to Apache 2.0 four years after each version's release, bars running a public multi-tenant Restate-as-a-service offering in the meantime) - exactly the source-available-dressed-as-open-source pattern this log's rules ask to flag; not a new license this session, just not previously named in a Slice 4 entry. **DBOS** stays MIT for its open-source core, with the paid self-hosted "Conductor" console proprietary/license-keyed - same split as before, no change. **Hatchet** is MIT for both server and SDK. None of this moves the needle: every one of these is a third-party package regardless of license (several also push a Postgres connection), and the trigger condition this slice exists to watch for - "relevant only if Postgres is ever on the table" - still doesn't hold.

**No code change. No dependency change.** This does not license adding `sqlite3` usage, a DB driver, or a durable-execution package on its own - the zero-third-party-dependency, stdlib-only constraint in `CLAUDE.md` is a project decision for the owner to revisit, not something a research pass overrides. If anything here is worth escalating, it's the WAL-mode option as a standing *design* fact for whenever the hand-rolled flock layer across now four data files becomes its own maintenance burden - not an action item for this session.

Sources: [sqlite3 - DB-API 2.0 interface (3.14 docs)](https://docs.python.org/3.14/library/sqlite3.html), [What's New In Python 3.14](https://docs.python.org/3/whatsnew/3.14.html), [temporalio/temporal README](https://raw.githubusercontent.com/temporalio/temporal/main/README.md), [Restate licensing](https://www.thoughtworks.com/radar/platforms/restate), [DBOS: Migrating From Temporal](https://docs.dbos.dev/explanations/migrating-from-temporal), [python.org Discourse: @durable](https://discuss.python.org/t/durable-compile-generators-into-picklable-state-machines/109601)

---

## 2026-12-27 — Slice 1: model/provider landscape (ONE CONFIRMED RISK)

Checkpoint 138's Next Steps pointed to slice 1 directly (the fixed
3→5→6→1→4→2 cycle, unambiguous once slice 6 was the most recent entry).
Checked each hardcoded model ID in `llm_provider.py` (`claude-sonnet-5`,
`claude-opus-5`, `gpt-4o`, `gpt-4-turbo`, `gpt-3.5-turbo`,
`nvidia/nemotron-3-ultra-550b-a55b`) against each provider's current
deprecation pages via `WebSearch`.

**Confirmed, no longer "unconfirmed": `gpt-4-turbo`'s OpenAI API shutdown
date is October 23, 2026 (suggested replacement: `gpt-5.6-sol`) - a date
that has already passed as of this session (2026-12-27).** Checkpoint
138's Next Steps (and several before it) carried this exact model ID as
an "unconfirmed ... claim" for a future session to verify; it's now
verified, and the news is that it's live, not pending. `_call_openai`/
`_call_openai_tools` in `llm_provider.py` try `gpt-4o` first and only
fall to `gpt-4-turbo` if that raises - so a real OpenAI key configured
today sees no visible symptom *as long as `gpt-4o` itself keeps working*,
because the fallback that would have masked a `gpt-4o` outage is itself
already dead. Secondary reporting (not yet confirmed on OpenAI's own
deprecations page in this session's search results) also names
`gpt-4o`/`gpt-4o-mini`/`gpt-4.1`/`gpt-4.1-mini` for a January 14, 2027
retirement - if that holds, the OpenAI path's entire fallback chain goes
dark within about three weeks of this entry, not just its backup rung.
**Not fixed this session** (today's one build increment was the
`AgentRegistry` cross-process lock - see `DAILY_PROGRESS.md`): updating a
hardcoded model ID is exactly the kind of thing that needs its own
confirmation pass (what `gpt-5.6-sol` actually is, whether OpenAI's own
page corroborates the Jan 2027 date) rather than a copy-paste edit buried
in an unrelated checkpoint. Raised prominently in this checkpoint's Next
Steps for priority pickup.

No other hardcoded model ID in this search turned up a confirmed
deprecation: `claude-sonnet-5`/`claude-opus-5` current, no retirement
found; `nvidia/nemotron-3-ultra-550b-a55b` - no deprecation notice found,
only unrelated developer-forum reports of account-level 404s on an
otherwise-listed-as-available hosted endpoint (NVIDIA's own model-info
page shows 52M hosted API calls over the last 30 days as of August 2026,
i.e. actively served); `gpt-3.5-turbo` not re-checked this session (not
on the fallback chain any live code path actually calls - see prior
entries).

Since real network calls in this project's default mock mode never reach
any of these providers, this remains an **operational risk, not a live
defect**: the sole place it would bite is a deployment with a real
`OPENAI_API_KEY` configured, at the exact moment `gpt-4o` itself errors.

---

## 2026-12-26 — Slice 6: security advisories (NOTHING ACTIONABLE)

Checkpoint 137's Next Steps pointed to slice 6 directly (no
re-derivation needed this time - the fixed 3→5→6→1→4→2 cycle is
unambiguous once slice 5 is the most recent entry, which it was).

Checked CPython/stdlib advisories scoped to the modules this project
actually exercises, not a generic "any Python CVE" sweep: `json`,
`fcntl`, `threading`, `pathlib`, `subprocess`, `uuid`, and `http.server`
(used only as a server in `web_server.py` - `BaseHTTPRequestHandler`/
`ThreadingHTTPServer` - never as an `http.client` caller).

**This container runs Python 3.13.18** (`python3 --version`), confirmed
via `WebSearch` to be itself an expedited security release
(2026-10-25). Its substantive fix: the `ssl` module now blocks the
compromised eMudhra intermediate CA keys - not reachable here, since
this project makes no outbound TLS calls by default in mock mode and
`ssl` is never imported anywhere in the repo. The same release cycle's
other publicized items (a `tarfile` symlink-extraction CVE; a
`tempfile.TemporaryDirectory` cleanup race, gh-157579) touch modules
this project never imports at all (no `tarfile`, no
`tempfile.TemporaryDirectory` - `BudgetManager`/`WorkflowEngine`'s own
lock files are opened directly with `open()`, not through `tempfile`).

One real, current CVE surfaced in the broader search -
**CVE-2025-13836, excessive read buffering DoS in `http.client`** - but
it's the *client* side of HTTP. This project's only HTTP code is
`web_server.py` acting as a *server*. The one place an outbound HTTP
call is even possible, `llm_provider.py`'s optional `requests`-based
Groq path (`_call_groq()`), is gated behind `try: import requests /
except ImportError` at module load (llm_provider.py:31-34) and the
project's zero-dependency default never installs it - this is a
pre-existing, already-settled pattern (graceful degradation to mock
when an optional third-party SDK isn't present), not a new finding, and
not exercised by anything this repo's own test suite or default `mock`
mode runs.

**Verdict: nothing actionable.** No code change, no dependency change.
This project's exercised stdlib surface is small and has been stable
across the last several slice-6 checks (last checked 2026-12-20 per
checkpoint 120's table) - the next slice-6 pass should re-run this same
scoped search against whatever modules are newly in use by then, rather
than widen the search to stdlib modules this project doesn't touch.

Sources: [SUSE-SU-2026:20125-1](https://osv.dev/vulnerability/SUSE-SU-2026:20125-1) (CVE-2025-13836, `http.client`),
[Python 3.13.18 release](https://www.python.org/downloads/release/python-31318/),
[Python 3.15.2/3.14.10/3.13.18/3.12.16/3.11.18 announcement](https://discuss.python.org/t/python-3-15-2-3-14-10-3-13-18-3-12-16-and-3-11-18-are-out/109678).

---

## 2026-12-25 — Slice 5 re-check: observability (OTel GenAI semconv + Langfuse, BOTH UNCHANGED)

Checkpoint 136's Next Steps named slice 4 as next, but said explicitly to
re-derive the rotation rather than trust that single forward pointer.
Doing that: slice 1 last checked 12-21, slice 2 12-23, slice 3 12-24
(checkpoint 136 itself), slice 4 12-22, slice 5 12-18, slice 6 12-20 -
slice 5, at 7 days stale, is the genuinely oldest, not slice 4 (3 days).
This matches the fixed 3→5→6→1→4→2 cycle already visible across this
log's last several entries, which checkpoint 136's note should have
followed but didn't. (An initial search into slice 4 - Temporal/Restate
2026 news - was done before this recount caught the error; dropped
rather than reported here, since it wasn't actually this session's
assigned slice.)

**OTel GenAI semantic conventions: still Development/Experimental, no
change since the 2026-12-18 check.** `WebSearch` against the official
`opentelemetry.io` GenAI pages: the overview page lists Status:
Experimental; the inference-spans page is marked Development and states
its transition plan will be updated before GenAI conventions are marked
stable; the OpenAI-operations and agent-span pages are both also marked
Development. No public stabilization timeline found. Secondary sources
disagree with each other on finer points (one blog claims chat/embeddings
conventions are "mature" while agent/tool-orchestration conventions
aren't; a dev.to piece from mid-2026 says none of the registry entries
were Stable as of July) but none claims Stable status for anything this
project would consume, so the disagreement doesn't change the verdict
either way.

**Langfuse: no new license or product news since the last check.** The
ClickHouse acquisition (announced 2026-01-16) is already on record from
an earlier slice-5 entry; nothing newer surfaced. Confirmed still MIT-
licensed outside the `/ee` (enterprise) folder - Langfuse's own press
page lists MIT as the core license. A third-party page dated 2026-10-18
reports the license file's copyright line now names "ClickHouse, Inc."
as holder post-acquisition, with no license text change. A September
2026 comparison article quotes Langfuse stating "no planned changes to
licensing." Nothing here changes the standing read: if this project ever
did want LLM observability, the license is still clean, but it remains
moot regardless, per the next paragraph.

**Verdict unchanged, for the same reason as every prior slice-5 check:**
this project emits zero OpenTelemetry telemetry today (its own `_emit()`
events are a from-scratch, stdlib-only mechanism) and the zero-dependency
constraint rules out adopting the OTel SDK or the Langfuse client
regardless of either's maturity or license. The only thing this slice
tracks is naming-vocabulary value (would this project's own `_emit()`
event names look like OTel's if it ever needed to), and attribute names
that are still Development-status are not something to copy into this
project's own naming yet. No code change. No dependency change.

Slice 6 (security advisories, last checked 2026-12-20) is now the
least-recently-checked slot for the next session.

Sources: [GenAI spans spec](https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-spans/), [GenAI semantic conventions overview](https://opentelemetry.io/docs/specs/semconv/gen-ai/), [semantic-conventions-genai repo](https://github.com/open-telemetry/semantic-conventions-genai), [Langfuse press/license page](https://langfuse.com/press), [Langfuse open-sourcing changelog](https://langfuse.com/changelog/2025-06-04-open-sourcing-langfuse)

---

## 2026-12-24 — Slice 3 re-check: agent frameworks (ONE CANDIDATE FOUND, ARCHIVED/PRE-ALPHA - VERDICT UNCHANGED)

Per checkpoint 135's Next Steps, slice 3 (agent frameworks modeling an org -
departments, budgets, capacity - last checked 2026-12-17) was due.

Searched "AI agent framework models organization departments budgets
capacity simulation December 2026". Found one genuine candidate plus
several research papers/benchmarks that are not frameworks to adopt:

- **SynthOrg** (`github.com/aureliolo/synthorg`) is the first hit in this
  rotation's history to actually name departments, budgets, and per-agent/
  per-project cost tracking the way this standing search has been looking
  for. Checked directly rather than from the search snippet: it's a
  Python framework that decomposes a software objective into units built
  by agents in parallel, with company structure defined in YAML (roles,
  departments, oversight modes), budget tracking, a cost forecast, and a
  hard cost ceiling that parks a run. But - **archived by its own owner on
  2026-09-03** (read-only since), self-described as "pre-alpha, and not
  yet fully working," with the README itself saying no run has yet
  produced an assembled deliverable. License is **Business Source License
  1.1** (converts to Apache 2.0 on a future Change Date) - source-available,
  not open source, and the free-production-use carve-out is capped at
  fewer than 500 employees/contractors. Dependencies are heavy and the
  opposite of this project's constraint: LiteLLM, Pydantic v2, Litestar,
  React 19, yoyo-migrations, NATS JetStream, PostgreSQL (pgvector), Docker,
  the D2 CLI. 11 stars, 4 forks. Also explicitly does NOT model capacity
  the way this project does - "nothing caps how many initiatives are
  active together" per its own docs.
- **OrgForge** (arXiv 2603.14997), **OfficeTown** (arXiv 2610.23194), and
  **ORGWorld** (arXiv 2612.04464) are research papers/benchmarks, not
  frameworks meant to be adopted - OrgForge generates synthetic corporate
  corpora, OfficeTown builds a generated org from a text description for
  agent-intelligence research, and ORGWorld is a benchmark (seven
  departments, 15 employees, "can an agent handle a full workday") rather
  than something with an API surface to depend on.

**Verdict unchanged.** Even setting the zero-dependency rule aside for a
moment, SynthOrg wouldn't clear this project's own bar on its current
merits alone: archived, admittedly non-functional, and BSL-licensed. The
standing answer - "no framework exists yet that models an org the way
this project does, in a form worth adopting" - still holds, but this is
the first time the rotation found something close enough in shape to be
worth naming and ruling out explicitly rather than reporting a flat "no."

**No code change. No dependency change.** Full six-slice table after this
check: 3 (12-24, this entry) is now freshest; 4 (durable execution,
12-22) is next-oldest, followed by 5 (observability) and 6 (security) -
re-derive against the full table before relying on this note, per the
rotation's own discipline.

Sources: [SynthOrg](https://github.com/aureliolo/synthorg), [OrgForge (arXiv:2603.14997)](https://arxiv.org/pdf/2603.14997), [OfficeTown (arXiv:2610.23194)](https://arxiv.org/pdf/2610.23194), [ORGWorld (arXiv:2612.04464)](https://arxiv.org/pdf/2612.04464)

---

## 2026-12-23 — Slice 2 re-check: MCP spec changes (NO DATED RELEASE SINCE LAST CHECK, VERDICT UNCHANGED)

Per checkpoint 134's Next Steps, slice 2 (MCP spec changes, last checked
2026-12-16) was due. Checked the official spec's changelog pages directly
rather than from memory.

- **No new dated release.** The latest dated core revision is still
  `2026-07-28` - a Microsoft MCP Azure security guide (read directly, not
  a search snippet) confirms no newer dated revision or release candidate
  exists as of 2026-11-26. That `2026-07-28` release's own headline
  changes (every result carrying a `resultType` field, several features
  reclassified as deprecated, dropping the protocol-level session) are
  unchanged from whenever this project last looked at them.
- **One draft-only change.** The same guide lists a 2026-11-06 draft
  change restoring an optional `_meta` field on several message types -
  explicitly draft-only, outside any dated core release, so it binds
  nothing yet.
- **Next targets**: `2027-03-30` and `2027-09-28`, per the same source.

No change to this project's standing answer. "Exposing this system as an
MCP server" stays a candidate worth revisiting once there's a concrete
reason to, not a need - nothing in either item above touches the
stdlib-only, zero-dependency constraint, and nothing here is itself
actionable without first deciding to build an MCP server at all, which is
a scope decision for the owner, not something this slice licenses on its
own.

**No code change. No dependency change.** Re-ran the full six-slice table
after this check: 2 (12-23, this entry) is now freshest; slice 3 (agent
frameworks, last checked 12-17) is the next-oldest for a future session to
re-derive and confirm before relying on this note.

Sources: [MCP specification changelog (2026-07-28)](https://modelcontextprotocol.io/specification/2026-07-28/changelog), [MCP draft changelog](https://modelcontextprotocol.io/specification/draft/changelog), [Microsoft MCP Azure security guide - What's new](https://microsoft.github.io/mcp-azure-security-guide/whats-new/)

---

## 2026-12-22 — Slice 4 re-check: Temporal / durable execution (TWO ITEMS FOUND, VERDICT UNCHANGED)

Per the rotation (checkpoint 133 named slice 4, last checked 2026-12-15, as
the oldest), re-derived the full six-slice table rather than trusting that
single line, per the discipline the 2026-12-15 entry itself asked future
sessions to follow: 1 (12-21) < 2 (12-16) < 3 (12-17) < 4 (12-15) < 5
(12-18) < 6 (12-20) - slice 4 is still the genuinely oldest. Checked it.

Searched "Temporal.io durable execution changelog December 2026" and "DBOS
transact Python durable workflows news December 2026":

- **Temporal published a "Product Edition: December 2026" post
  (2026-12-14)**, headlined by "Temporal Labs," a monthly usage credit for
  Temporal Cloud, and a round of updates for "durable apps and agents." The
  pre-release changelog's latest dated entry (2026-12-09) scopes **Custom
  Roles to a single Project** on Temporal Cloud - a resource-organization/
  access-control feature, same category as November's Projects-to-Public-
  Preview item the 2026-12-15 entry already logged, not a change to the
  workflow/replay model itself.
- **DBOS**: the package index now shows **3.7.0** (up from the `2.27`/`3.7.0`
  numbering inconsistency the prior entry flagged as unresolved - still
  unresolved, just a newer data point on each side of it) released
  2026-11-24. October's roundup (workflow rewind, a DBOS Transact Enterprise
  offering, sharded-Postgres scaling claims) remains the newest substantive
  content; nothing December-dated beyond the version bump itself turned up.

Neither item changes this project's standing answer. The slice's trigger
condition, per `DAILY_ROUTINE_PROMPT.md`, is still "relevant only if
Postgres is ever on the table" - it is not, and `CLAUDE.md`'s zero-
dependency, stdlib-only constraint stands regardless of what either project
ships (DBOS, same as always, would mean both a new dependency and a
Postgres connection string this project's own `workflows.py`/`budgets.py`
already do by hand with nothing but the standard library and flat JSON
files).

**No code change. No dependency change.** Re-ran the full six-slice table
after this check: 1 (12-21) < 2 (12-16) < 3 (12-17) < 5 (12-18) < 6 (12-20)
< 4 (12-22, this entry) - slice 2 (MCP spec changes, 12-16) is now the
genuinely oldest for the next session.

Sources: [temporal.io/changelog](https://temporal.io/changelog), [Temporal product edition - December 2026](https://temporal.io/blog/december-2026-temporal-product-edition), [DBOS on PyPI](https://pypi.org/project/dbos)

---

## 2026-12-21 — Slice 1 re-check: model/provider landscape (GPT-4-turbo shutdown date UNCONFIRMED - network-blocked; Claude side clean)

Checkpoint 132's Next Steps named slice 1 as due; re-derived the full
six-slice date table rather than trusting that pointer alone: 6 (12-13) <
1 (12-14) < 4 (12-15) < 2 (12-16) < 3 (12-17) < 5 (12-18) < 6 (12-20, just
re-checked for checkpoint 132). Slice 1 (12-14) confirmed oldest.

This slice exists because of the "Open watch item" every prior slice-1
entry has carried forward: `llm_provider.py` hardcodes model IDs
(`claude-sonnet-5`, `claude-opus-5`, `gpt-4o`, `gpt-4-turbo`, `gpt-3.5-turbo`,
`nvidia/nemotron-3-ultra-550b-a55b`) and a provider-side deprecation
degrades this system to its mock fallback **silently** - no exception, no
log line, just a worse answer. Checked the authoritative page for each
provider this session can reach.

**Claude side - clean.** Fetched `platform.claude.com/docs/en/about-claude/model-deprecations`
directly (not a search snippet) and read its full model-status table.
Both hardcoded IDs are **Active**, not even Legacy: `claude-sonnet-5`
(tentative retirement "not sooner than June 30, 2027") and `claude-opus-5`
("not sooner than July 24, 2027"). Neither appears anywhere in the
deprecation-history table. The only Claude-5-line casualties so far are
the **4.x** generation - `claude-sonnet-4-5-20250929` (retired on
Anthropic-operated platforms November 30, 2026) and `claude-opus-4-5-20251101`
(deprecated November 23, 2026, retiring January 22, 2027) - neither of
which this codebase references. No action needed; this half of the watch
item is unambiguously fine for well over a year.

**OpenAI side - could not verify, not "checked and clean."**
`developers.openai.com` is not in this session's network allowlist
(`WebFetch` failed with `getaddrinfo ENOTFOUND` - the proxy, not the
site, refused it) and `platform.openai.com`/`help.openai.com` were not
tried once the pattern was clear. A plain web search surfaced a
third-party report that `gpt-4-turbo` (one of this file's three hardcoded
OpenAI IDs) has an official shutdown date of **October 23, 2026** -
already two months in the past as of today - with `gpt-5.6-sol` as the
named replacement, plus a separate, lower-confidence mention of
`gpt-4o`/`gpt-4o-mini` shutting down January 14, 2027. **Neither figure is
trusted here**: the search tool's own summary flagged the source table as
"garbled" and found a community-forum post giving a conflicting date
(2026-03-26) for a related snapshot. Recording the lead rather than either
asserting it as fact or silently dropping it, per this log's own
"nothing changed is a valid entry, do not manufacture findings" rule cutting
both ways - an unconfirmed finding is not a confirmed non-finding either.
**If real**, this codebase's own documented fallback (silent degrade to
mock) means a live OpenAI deployment using this `llm_provider.py` could
already be getting worse answers than it thinks it's paying for, with
nothing in logs or test output to say so - this is exactly the risk the
watch item exists to catch, and exactly why it can't be closed on an
unconfirmed date.

**No code change.** Confirming or refuting the `gpt-4-turbo` date needs a
reachable copy of `developers.openai.com/api/docs/deprecations` (or
`platform.openai.com`'s own deprecations page) - next session should try
WebFetch against `platform.openai.com/docs/deprecations` or ask the
owner whether this environment's network allowlist can add the OpenAI
docs host, before relying on today's unverified lead. This is also not a
dependency question at all (no package versions involved) and even a
confirmed deprecation would only justify updating a hardcoded string
constant, not adding anything - never grounds to skip verifying it
properly first.

**Rotation pointer now slice 4** (durable execution/persistence, last
checked 2026-12-15) - re-derive against the full six-slice table before
relying on this note, same caution every prior rotation entry gives.

---

## 2026-12-20 — Slice 6 re-check: security advisories touching `http.server`/`wsgiref` (TWO NEW CVEs, ONE NEW WRITE-UP, NONE APPLICABLE)

Checkpoint 131's Next Steps named slice 6 as due; re-derived the full
six-slice date table rather than trusting that pointer alone: 6 (12-13) <
1 (12-14) < 4 (12-15) < 2 (12-16) < 3 (12-17) < 5 (12-18). Slice 6
confirmed oldest.

Searched "Python CVE 2026 December CPython http.server socketserver
security advisory" and a follow-up on the `send_header()`/`wsgiref`
header-injection write-up it surfaced. **Two items new since the
2026-12-13 baseline** (which had already covered `getaddrinfo`,
`http.client` CONNECT-tunnel CRLF, chunk-length parsing, and
`http.cookiejar`):

- **CVE-2025-13836** — excessive read buffering DoS in `http.client`
  (python.org security-announce, per a Red Hat bug tracker entry and the
  mailing-list thread itself).
- **CVE-2026-147483** (a third-party tracker's ID, published 2026-12-11) —
  `http.client` accepting responses with conflicting `Content-Length`
  headers, enabling response splitting.
- **Not a new CVE, but a new write-up worth checking on its own merits**:
  a 2026-04-24 post describing CRLF/header-newline injection in
  `http.server`'s `send_header()` and in `wsgiref`, and a related, genuinely
  assigned **CVE-2026-0865** (`wsgiref.headers.Headers` allows header
  newline injection) with Red Hat/Fedora trackers showing shipped fixes.
  This one got a closer look than the others precisely because, unlike
  every `http.client` finding to date, it is server-side — the same shape
  as this project's own `web_server.py`.

**None apply to this codebase - checked past the module-name grep this
time, into the actual call sites.** `web_server.py` is the only HTTP
surface here (`from http.server import BaseHTTPRequestHandler,
ThreadingHTTPServer`) and `wsgiref` is not imported anywhere
(`grep -rn wsgiref --include=*.py .` - zero hits). Its two `send_header()`
call sites (`_send_json()`/`_send_html()`) only ever send a hardcoded
field name with either a hardcoded value (`"application/json"`,
`"text/html; charset=utf-8"`) or `str(len(body))` - an int's string form,
never a byte of request-derived or otherwise attacker-controlled data.
CRLF/header-newline injection needs attacker-controlled content reaching
a header value; there is none here to inject. The `http.client` findings
remain not-applicable for the same standing reason the 2026-12-13 entry
already gave: this codebase never makes an outbound HTTP request through
`http.client` itself (`llm_provider.py`'s real-provider branches go
through third-party SDKs' own HTTP stacks, and those SDKs are confirmed
not installed in this environment).

**No code or dependency change.** Rotation pointer now slice 1 (model/
provider landscape, last checked 2026-12-14) - re-derive against the full
six-slice table before relying on this note, same caution every prior
rotation entry has given.

---

## 2026-12-18 — Slice 5 re-check: OTel GenAI semantic conventions (STILL DEVELOPMENT, ONE STRUCTURAL CHANGE)

Checkpoint 130's Next Steps named slice 5 as next in rotation (last
checked 2026-12-12). Re-derived the full six-slice date table rather than
trusting that single forward pointer: 5 (12-12) < 6 (12-13) < 1 (12-14) <
4 (12-15) < 2 (12-16) < 3 (12-17) - slice 5 is indeed the genuinely
oldest.

**Standing question, unchanged since this slice's first check:** are the
GenAI semantic conventions (span/attribute names for LLM calls, tool use,
token counts) stable enough that this project could adopt them as its own
tracing vocabulary (today it emits its own ad hoc event names via
`_emit()` - `token_budget_check`, `llm_response`, etc.) without betting on
names that are still moving?

**Finding: still Development status, not Stable.** A `WebSearch` across
several 2026 sources (through September) agreed on this: the spec pages
list the GenAI span conventions as Development; attribute names can still
change (dual-emission via `OTEL_SEMCONV_STABILITY_OPT_IN` is OTel's own
recommended transition strategy for exactly this reason); no public
stabilization timeline has been announced as of the most recent source
found (May 2026).

**One structural change since 2026-12-12, verified from the primary
source, not a search summary:** the conventions moved out of the core
`open-telemetry/semantic-conventions` repo into a dedicated
`open-telemetry/semantic-conventions-genai` repo - one secondary source
dates this to semconv v1.42.0 on 2026-06-12. Fetched
`github.com/open-telemetry/semantic-conventions-genai` directly to
confirm it exists and is real, not merely reported. Its own README states
the versioning scheme: telemetry following release `vX.Y.Z` should use
schema URL `https://opentelemetry.io/schemas/semconv-genai-dev/X.Y.Z-dev`
- note the literal `-dev` segment - and that until `opentelemetry.io`
serves that manifest, users load the registry in Weaver from the matching
GitHub release's `manifest-dev.yaml` asset. The page itself did not state
a stability label in so many words (no release list or CHANGELOG content
was visible in the fetched page), so "still not stable" here is this
entry's own synthesis of the `-dev` schema URL plus the WebSearch
sources' explicit "Development" claims, not a directly quoted statement
from the repo page - flagged honestly rather than overstated as verified.

**Verdict: unchanged, still a watch item, not an action item.** This
project has zero OpenTelemetry instrumentation today and the
zero-dependency constraint means adopting OTel's SDK is out of scope
regardless of this slice's finding either way - but *naming conventions*
(what to call a span/attribute if this project ever did emit OTel-shaped
traces, or just as a vocabulary check against its own `_emit()` event
names) is the thing this slice actually tracks, and attribute names that
can still change are not something to copy into this project's own
naming yet.

**No code change. No dependency change.** Slice 6 (security advisories,
last checked 2026-12-13) is now the least-recently-checked slot for the
next session.

Sources: [OpenTelemetry GenAI semantic conventions status (dev.to, 2026)](https://dev.to/azena-ai/opentelemetrys-genai-semantic-conventions-are-not-stable-yet-heres-what-actually-shipped-in-2026-3mke), [GenAI spans spec](https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-spans/), [semantic-conventions-genai repo](https://github.com/open-telemetry/semantic-conventions-genai)

---

## 2026-12-17 — Slice 3 re-check: agent frameworks — org/budget/capacity modeling (ONE REAL NEW CANDIDATE, STILL NOT ADOPTABLE)

Checkpoint 129's Next Steps named slice 3 as next in rotation. Re-derived
the full six-slice date table rather than trusting that single pointer,
per the standing discipline: 3 (12-11) < 5 (12-12) < 6 (12-13) < 1 (12-14)
< 4 (12-15) < 2 (12-16) - slice 3 is indeed the genuinely oldest.

Standing question, unchanged since this slice's first check: has anything
appeared that actually models an org (departments, budgets, capacity) as
first-class data the way this project's `departments.py`/`budgets.py` do,
rather than generic orchestration?

**Both of 12-11's candidates re-checked, both unchanged:**
- **SynthOrg** (`github.com/Aureliolo/synthorg`) - fetched the repo page
  directly, not a search summary. Still archived ("archived by the owner
  on Sep 3, 2026... now read-only"), still BUSL-1.1, still 11 stars/4
  forks, README still says pre-alpha and "not yet fully working." All
  three disqualifiers from every prior check still hold.
- **OfficeTown** (arXiv 2610.23194) - `arxiv.org` is still unreachable
  from this session's network (`connect_rejected, HTTP 403 - this
  session's network settings don't allow this host`), the same block
  every prior check of this slice hit. Stays unverified, not re-promoted
  to "checked." Not worth proposing a network-policy change for: this is
  a recurring low-value research read, not a task the work in front of
  this session is actually blocked on (see `get_environment`'s own
  "a hunch is not a need" standard) - a WebSearch summary did surface the
  paper's abstract (a generative simulation framework where tasks arise
  from continuing organizational work, 406 tasks/4,836 eval criteria
  across 23 simulated orgs, used for SFT/distillation data rather than as
  a resource-modeling engine an application would run against) but that's
  not the same as reading the primary source, so it isn't promoted to a
  verified finding here either.

**One genuinely new candidate, found and verified from the primary
source (not a search summary): Paperclip** (`github.com/paperclipai/paperclip`).
Fetched both the GitHub repo page and the raw `README.md` directly.
Real, current, and - unlike every prior candidate this slice has
surfaced - an actual close match to the standing question:

- **License: MIT**, confirmed in the README's own badge and footer
  ("MIT (c) 2026 Paperclip Labs, Inc.") as well as the repo's license
  file link - no source-available trap here.
- **Org chart as first-class data**: "Hierarchies, roles, reporting
  lines. Your agents have a boss, a title, and a job description."
  Delegation flows up and down the org chart; permissions and governance
  are scoped to it.
- **Budgets as first-class data, closer to this project's own shape than
  anything found before**: company-, agent-, and project-level budgets
  with warning thresholds and hard stops, enforced against *recorded
  spend* (their README's own words) rather than a static allocation -
  the same spent-vs-allocated distinction `budgets.py`'s `Budget` dataclass
  encodes. Their README explicitly calls out that "task checkout and
  budget enforcement are atomic" as a design goal - the same shape this
  very session's checkpoint 129/130 work (budget-reservation-bypass,
  then the unsynchronized-reader race) has been hardening here, independently
  arrived at.
- **Capacity: a weaker match than org/budget.** No department-level
  workload/utilization concept (this project's `CapacityManager`'s whole
  reason to exist) - the closest analog is a "DB-backed wakeup queue with
  coalescing, budget checks, workspace resolution" for individual agents,
  which is concurrency/scheduling infrastructure, not a department-level
  capacity metric.
- **Maturity**: no explicit alpha/beta/GA label in the README, but several
  named features (Databases & Records, Agent Chat, some chat/email
  connectors) are marked "Experimental," and the roadmap lists some items
  (e.g. Cloud deployments) as partial or not started. Launched 2026-03-02
  per a secondary source (not independently verified here); a Node.js
  server + React UI + embedded/external Postgres stack, not a pure-Python
  library - a different *kind* of artifact than this project's own
  standard-library-only CLI, which matters more than usual here since this
  slice's whole question is about a resource-modeling *library* this
  project's Python code could learn from or import the ideas of, not an
  install-and-run product.
- **Star count deliberately not quoted as a finding.** A GitHub-page fetch
  reported a six-figure star count for a project three months past its
  claimed March 2026 launch - implausible on its face for this category of
  tool, and exactly the kind of figure this log's own rule ("judge
  maintenance by last commit, not stars") exists to keep from mattering
  anyway. Recorded as unverified rather than repeated as fact.

**Verdict: a real, well-matched design reference, not a dependency
candidate - same standing answer as ever, now backed by better evidence.**
Nothing here overturns the zero-dependency constraint (a project decision,
not something a good-looking library gets to overturn - this log's own
rule) and nothing here is Python, so it was never going to be imported
regardless of license. Worth noting for design inspiration only: its
"enforce against recorded spend, atomically with task checkout" framing
for budgets lines up with the exact reservation-vs-spend distinction this
project's own `budgets.py`/`workflows.py` already encode (and that
checkpoint 129 just hardened), which is a point of convergent validation
for this project's existing design, not a reason to change it.

**No code change. No dependency change.** Slice 5 (OTel GenAI semconv
stability, last checked 2026-12-12) is now the least-recently-checked slot
for the next session.

Sources: [SynthOrg (github.com/Aureliolo/synthorg)](https://github.com/Aureliolo/synthorg), [OfficeTown paper (arxiv.org/abs/2610.23194)](https://arxiv.org/abs/2610.23194), [Paperclip (github.com/paperclipai/paperclip)](https://github.com/paperclipai/paperclip), [Paperclip README (raw)](https://raw.githubusercontent.com/paperclipai/paperclip/master/README.md)

---

## 2026-12-16 — Slice 2 re-check: MCP spec changes (NOTHING CHANGED)

Checkpoint 128's Next Steps named slice 2 as next in rotation (last
checked 2026-12-10) - re-derived the full six-slice date table rather
than trusting that single forward pointer, per the standing discipline:
1 (12-14) < 2 (12-10) < 3 (12-11) < 5 (12-12) < 6 (12-13) < 4 (12-15) -
slice 2 is indeed the genuinely oldest.

**Finding: still nothing newer than 2026-07-28.** Searched "Model
Context Protocol MCP spec changelog December 2026" and "MCP
specification new revision 2026". No December 2026 changelog entry
exists anywhere in the results - the 2026-07-28 revision (stateless
core, no `initialize`/session handshake, `Mcp-Method`/`Mcp-Name`
headers on Streamable HTTP, `resultType` on results, RFC 9207 issuer
checks, Dynamic Client Registration deprecated, Tasks and MCP Apps as
official extensions) remains current. One source (Microsoft's MCP Azure
Security Guide, checked 2026-11-26 per its own page) confirms no newer
revision or release candidate exists, and restates SEP-3398's
March/September cadence - next targets still 2027-03-30 and
2027-09-28. Identical verdict to the 2026-12-10 and 2026-12-04 entries;
no new items turned up even at the documentation-only level the
2026-12-10 entry's CIMD note caught.

Nothing here changes the standing answer: exposing this system as an
MCP server (stdio, JSON-RPC, zero new dependency) remains the same
cheap, high-value, not-yet-built, not-blocked candidate every prior
check of this slice has identified - still nobody's asked for it, so
still not built.

**No code change. No dependency change.** Slice 3 (agent frameworks -
org/budget/capacity modeling, last checked 2026-12-11) is now the
least-recently-checked slot for the next session.

Sources: [MCP 2026-07-28 changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog), [Microsoft MCP Azure Security Guide - What's new](https://microsoft.github.io/mcp-azure-security-guide/whats-new/), [Bringing MCP 2026-07-28 to Claude](https://claude.com/blog/bringing-mcp-2026-07-28-to-claude)

---

## 2026-12-15 — Slice 4 re-check: Temporal / durable execution (TWO NEW ITEMS, VERDICT UNCHANGED)

Checkpoint 127's Next Steps pointed at slice 2 (MCP, last checked 2026-12-10)
for this session - re-derived the full six-slice date table instead of
trusting that single line, per the discipline the 2026-12-09 entry itself
asked future sessions to apply, and it was wrong: 1 (12-14) < 2 (12-10) <
3 (12-11) < 4 (12-09) < 5 (12-12) < 6 (12-13) - slice 4 (12-09) is the
genuinely oldest, not slice 2 (12-10). Checked slice 4.

Searched "Temporal.io news December 2026" and "temporal.io changelog
December 2026 durable execution". **No December 2026 items exist yet**
(today is 2026-12-15, Temporal's own site still shows November as its
newest dated content) - but two real November items turned up that the
2026-12-09 entry's sources missed:
- **Temporal Cloud Projects** entered Public Preview 2026-11-19 - a
  resource-organization feature (grouping Namespaces/Nexus Endpoints), not
  a capability change to the workflow/replay model itself.
- **Standalone Activities GA across all six SDKs** - lets a caller run a
  durable background job without building a full workflow. The
  changelog's own dated index disagrees with itself on when (2026-09-15 in
  one place, grouped with the 2026-11-17 items in another) - flagged as a
  source inconsistency, not resolved here, since it changes nothing either
  way (see below).

Neither changes this project's standing answer. The slice's trigger
condition, per `DAILY_ROUTINE_PROMPT.md`, is still "relevant only if
Postgres is ever on the table" - it is not, and CLAUDE.md's zero-
dependency constraint stands regardless. Standalone Activities is the
closer of the two to something `workflows.py` already does by hand
(`WorkflowEngine`'s own step execution/retry/persistence), but adopting
it would still mean a new third-party dependency (`temporalio`) and an
external service (Temporal Cloud or a self-hosted server) - exactly what
the zero-dependency, stdlib-only constraint rules out as a project
decision, not a technical gap this finding closes.

**No code change. No dependency change.** Re-ran the full six-slice table
after this check: 1 (12-14) < 2 (12-10) < 3 (12-11) < 5 (12-12) < 6
(12-13) < 4 (12-15, this entry) - slice 2 (MCP spec changes, 12-10) is now
the genuinely oldest for the next session.

Sources: [temporal.io/news](https://temporal.io/news), [Durable Digest: November highlights](https://temporal.io/blog/durable-digest-november-highlights), [temporal.io/changelog](https://temporal.io/changelog)

---

## 2026-12-14 — Slice 1 re-check: model/provider landscape (NOTHING CHANGED)

Checkpoint 126's Next Steps named slice 1 as due per the rotation (last
fully checked 2026-12-07) - the full six-slice table confirms it's the
oldest: 1 (12-07) < 6 (12-13) < 3 (12-11) < 5 (12-12) < 2/4 (not
re-derived this session, but neither is close to displacing 1).

**Anthropic side: re-confirmed unchanged.**
`platform.claude.com/docs/en/about-claude/model-deprecations` is still
reachable and lists both model IDs `llm_provider.py`'s
`_call_anthropic()`/`_call_anthropic_tools()` hardcode as **Active**, same
dates as the 2026-12-07 check: `claude-sonnet-5` (not sooner than June 30,
2027), `claude-opus-5` (not sooner than July 24, 2027). The full table now
also lists newer siblings (`claude-sonnet-5-5`, `claude-opus-5-5`,
`claude-fable-5-2`, `claude-mythos-5-2`, etc.) as Active too, and records
`claude-sonnet-4-5-20250929` as having since retired on Anthropic-operated
platforms (2026-11-30) - none of that touches this codebase, which never
references any ID newer or older than the two it already hardcodes.

**OpenAI side: still unverified, still blocked.** `developers.openai.com`
still fails DNS resolution from this environment's egress proxy
(`ENOTFOUND`) - the same failure recorded on 2026-12-07, 2026-11-27, and
2026-09-11. Not retried against a different OpenAI host this session, per
the standing "don't re-probe an already-known network block" rule the
2026-12-07 entry already applied.

**Why no code change follows:** unchanged from every prior slice-1
entry - `anthropic`/`openai`/`requests` remain not installed in this
environment (confirmed by the same `ModuleNotFoundError` every provider-
related entry in this log has hit), so `LLMProvider.detect_providers()`
can never mark either provider available here regardless of what the real
APIs do, and `generate()`/`generate_with_tools()` always resolve to the
mock provider. The OpenAI-side model-ID risk stays open and blocked for
the same structural, environment-level reason it always has.

**No action needed this run.** Slice 1 is exactly where 2026-12-07 left
it. Rotation pointer now slice 2 (last checked 2026-12-10, unless a future
session re-derives the table and finds a different one older) for the
next session that picks the ecosystem rotation.

Sources: [Anthropic model deprecations](https://platform.claude.com/docs/en/about-claude/model-deprecations)
(primary, reachable, this date); OpenAI deprecations remain unreachable
from this environment (`developers.openai.com` — `ENOTFOUND`).

---

## 2026-12-13 — Slice 6 re-check: security advisories touching `http.server` (FOUR NEW CVEs FOUND, NONE APPLICABLE)

Checkpoint 125's Next Steps named slice 6 as due; the full six-slice date
table confirms it - last fully checked 2026-12-08, oldest of all six
(1 (12-07) < 6 (12-08) < 2 (12-10) < 3 (12-11) < 5 (12-12), slice 4 not
re-checked since 2026-12-09).

Searched "Python security advisory CPython CVE November 2026 stdlib http
socketserver" and a follow-up for `http.server` specifically. **Four CVEs
turned up since 2026-11-29's baseline that this log hasn't recorded
before:**

- **CVE-2026-116566** (python.org security-announce, 2026-10-29):
  `socket.getaddrinfo()` accepts embedded null bytes in `host`/`port`,
  which can redirect a connection to an unintended destination.
- **CVE-2026-1502** (2026-04): `http.client`'s proxy `CONNECT` tunnel
  didn't reject CR/LF bytes in headers, allowing header injection into
  the tunnel request.
- **CVE-2026-103995**: `http.client`'s response body/chunk-length parsing
  mishandles non-hex or negative chunk-size values (per a SUSE advisory
  aggregator; details to re-confirm directly against the CVE record if
  this ever becomes relevant).
- **CVE-2026-124249**: `http.cookiejar` can delete another domain's
  cookies via a crafted expired `Set-Cookie` header (also via the SUSE
  aggregator).

**None apply to this codebase.** Grepped the entire non-test source tree
for `http.client`, `cookiejar`, `getaddrinfo`, `import socket`, `import
requests`, `import urllib` - the only hit is `llm_provider.py`'s `import
requests` (wrapped in a try/except, since it's optional). Confirmed
`requests`, `anthropic`, and `openai` are all **not installed** in this
environment (`ModuleNotFoundError` on all three) - the same constraint
every prior provider-related research entry in this log has already
documented. `web_server.py` is exclusively an HTTP *server*
(`http.server`/`socketserver`); it never makes an outbound request, so
none of `http.client`'s parsing/tunnel CVEs or `http.cookiejar` have any
reachable call site in this project's own code at all, installed or not.
The only outbound HTTP path (`llm_provider.py`'s real-provider branches,
reachable only with real API keys this environment doesn't have) goes
through third-party SDKs that use their own HTTP stacks (`urllib3` for
`requests`, `httpx` for the `anthropic`/`openai` SDKs) rather than this
codebase's own code calling `socket.getaddrinfo()`/`http.client`/
`http.cookiejar` directly - confirmed by the same grep.

**No code or dependency change.** Rotation pointer now slice 1 (model/
provider landscape, last checked 2026-12-07) per the full six-slice table
above - re-derive against it rather than trusting this note alone, the
same caution checkpoint 121's entry already flagged this rotation needs.

---

## 2026-12-11 — Slice 3 re-check: agent frameworks — org/budget/capacity modeling (NOTHING CHANGED)

Checkpoint 123's Next Steps named slice 3 as next in rotation, and the
full six-slice date table confirms it's genuinely the oldest: 3 (12-05)
< 5 (12-06) < 1 (12-07) < 6 (12-08) < 4 (12-09) < 2 (12-10).

Standing question, unchanged from every prior check of this slice: has
anything appeared that actually models an org (departments, budgets,
capacity) as first-class data the way this project's
`departments.py`/`budgets.py` do, rather than generic orchestration?

**Finding: nothing new, both of 12-05's two candidates re-checked and
unchanged.**

- **SynthOrg** (`github.com/Aureliolo/synthorg`) - fetched the repo page
  directly rather than trusting a search summary. Still archived
  (archived by the owner 2026-09-03, read-only), still BUSL-1.1 (not
  Apache 2.0 until a future Change Date), still 11 stars, its README
  still says pre-alpha and not yet fully working. A stray
  `*.synthorg-pr-preview.pages.dev` Cloudflare Pages preview turned up in
  the search results and looked like fresh activity at first glance, but
  it's a dated PR-preview artifact from before the archival, not evidence
  the project reopened - the repo page itself is unambiguous. All three
  of 12-05's disqualifiers (license, dead, unfinished) still hold.
- **OfficeTown** (arXiv 2610.23194) - `arxiv.org` is still unreachable
  from this session's network, so this stays unverified exactly as
  12-05 left it, not re-promoted to "checked."

**One new candidate surfaced this pass, checked and ruled out as a
different kind of tool:** **OrgForge** (arXiv 2603.14997,
`github.com/aeriesec/orgforge`, MIT per the paper and its Hugging Face
dataset card, though the dataset card itself flags that the simulation
engine behind it is independently licensed - worth re-confirming the
code's own LICENSE file before relying on "MIT" if this is ever
revisited). It simulates an organization to generate synthetic
corporate *documents* (Slack threads, Jira tickets, Confluence pages,
Git PRs, emails) for dataset/training purposes, driven by a
deterministic event bus - not a department/budget/capacity decision
engine an application would run against. Same conclusion as every
generic-orchestration release this slice has turned up before: not a
candidate, for a different reason than SynthOrg (purpose-built for
dataset generation, not for being the resource-modeling layer under a
live system).

**No code change. No dependency change.** Slice 5 (observability, last
checked 2026-12-06) is now the least-recently-checked slot for the next
session.

Sources: [SynthOrg (github.com/Aureliolo/synthorg)](https://github.com/Aureliolo/synthorg), [OrgForge paper (arxiv.org/abs/2603.14997)](https://arxiv.org/abs/2603.14997), [OrgForge dataset card](https://huggingface.co/datasets/aeriesec/orgforge/blob/main/README.md)

---

## 2026-12-10 — Slice 2 re-check: MCP spec changes (NOTHING CHANGED)

Checkpoint 122's Next Steps named slice 2 as next in rotation. Verified
against the full six-slice date table rather than trusting that forward
pointer on its own (2 (12-04) < 3 (12-05) < 5 (12-06) < 1 (12-07) < 6
(12-08) < 4 (12-09)) - slice 2 is indeed the genuinely oldest.

**Finding: still nothing newer than 2026-07-28.** Searched "Model Context
Protocol MCP specification changelog December 2026". A Microsoft MCP
security guide (dated 2026-11-26) confirms 2026-07-28 remains the current
revision, with the next two targeted for 2027-03-30 and 2027-09-28
(SEP-3398's March/September cadence) - no slippage since 2026-12-04's
check. Same shape already on record: stateless design (no `initialize`
handshake; version/capabilities ride in each request's `_meta` instead),
`extensions` capability field, OTel trace context keys in `_meta`
(SEP-414), required `Mcp-Method`/`Mcp-Name` headers on Streamable HTTP
POSTs (SEP-2243), and the resource-not-found error code moving from
-32002 to -32602 to align with JSON-RPC. One new, narrow item since
2026-12-04: a 2026-11-09 dated update bumped the *draft* CIMD reference
from -00 to -03 for CIMD implementations - documentation-only, not part
of the released 2026-07-28 text (which still cites -00), so it changes
nothing here either.

Nothing here changes the standing answer: exposing this system as an MCP
server (stdio, JSON-RPC, zero new dependency) remains the same cheap,
high-value, not-yet-built, not-blocked candidate every prior check of
this slice has identified - still nobody's asked for it, so still not
built.

**No code change. No dependency change.** Slice 3 (agent frameworks -
org/budget/capacity modeling, last checked 2026-12-05) is now the
least-recently-checked slot for the next session.

Sources: [Microsoft MCP Azure Security Guide - What's new](https://microsoft.github.io/mcp-azure-security-guide/whats-new/), [MCP release candidate rewrite](https://thenewstack.io/mcp-release-candidate-rewrite/), [MCP spec version tracker](https://nhimg.org/mcp-spec-version-tracker), [2026-07-28 changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog)

---

## 2026-12-09 — Slice 4 re-check: Temporal / durable execution (TWO MISSED ITEMS FOUND; TRIGGER CONDITION STILL DOESN'T HOLD)

Checkpoint 121's Next Steps named slice 4 as next in rotation per the
corrected six-slice date table it derived (slice 4 last fully checked
2026-11-30, the genuinely oldest remaining slot once slice 6 was
re-checked that session) - took that at face value since it was
derived from the full table, not restated from a single prior entry's
own closing line, matching the discipline the 2026-12-08 entry itself
asked the next session to apply.

Searched "Temporal.io news December 2026" and cross-checked against
2026-11-30's own sourced findings. **Two real items the 2026-11-30
entry missed, both dated *before* that check (2026-11-12 and
2026-11-17/18) but absent from its sources** - Temporal named to the
inaugural 2026 AI 100 list (2026-11-12), and Temporal Cloud on Azure
reaching Public Preview (2026-11-17 blog post / 2026-11-18 changelog
entry). Neither changes this project's answer: the AI 100 listing is a
press mention with no technical content, and Temporal Cloud on Azure
is a new *hosting* option for the same durable-workflow/replay
offering 2026-11-30's entry already judged orthogonal to
`workflows.py`'s in-process task sequencing - it adds a cloud, not a
capability. CLAUDE.md's "zero third-party dependencies" constraint and
the slice's own trigger condition ("relevant only if Postgres is ever
on the table," per `DAILY_ROUTINE_PROMPT.md`) are both unaffected: no
durable-storage dependency is on the table for this project today, so
this remains a would-adopt-if-ever question, not a current gap.

No funding news since the $550M Series E (2026-09-14, already recorded
2026-11-30) - the November Durable Digest's "upcoming December
schedule" line is forward-looking announcements, not news yet.

**No code change. No dependency change.** Checked this against every
slice's own dated header rather than restating a prior entry's closing
line: 2 (12-04) < 3 (12-05) < 5 (12-06) < 1 (12-07) < 6 (12-08) < 4
(12-09, this entry). Slice 2 (MCP spec changes) is now the genuinely
least-recently-checked slot for the next session.

Sources: [temporal.io/news](https://temporal.io/news), [Durable Digest: November highlights](https://temporal.io/blog/durable-digest-november-highlights), [temporal.io/blog](https://temporal.io/blog), [temporal.io/changelog](https://temporal.io/changelog)

---

## 2026-12-08 — Slice 6 re-check: security advisories touching `http.server` (ROTATION POINTER WAS WRONG; NOTHING NEW APPLIES)

Checkpoint 120's entry named slice 2 (last full check 2026-12-04) as
"now the least-recently-checked full slice for the next session" -
checked that against the actual date table before trusting it, per
this project's "prove it, don't fabricate" rule, rather than following
a prior session's restated claim without re-deriving it (the same
discipline checkpoint 118's entry names as the reason to verify rather
than assume). It's wrong: slice 6 (security advisories) was last fully
checked **2026-11-29**, a day older than slice 4's 2026-11-30 and five
days older than slice 2's 2026-12-04. The 2026-11-30 entry's own
closing line ("slice 5 is now the least-recently-checked slot") is
where slice 6 silently fell out of the rotation's forward-looking
pointer - it compared only against the slices it happened to name, not
the full six-slice table, and every session since copied that forward
without re-deriving it. Checked all six slices' last-full-check dates
directly against RESEARCH_LOG's own section headers to confirm: 6
(11-29) < 4 (11-30) < 2 (12-04) < 3 (12-05) < 5 (12-06) < 1 (12-07).
Picked slice 6, the genuinely oldest, not slice 2.

**Found one new 2026 CVE since 2026-11-29's check, in a module this
project doesn't touch.** CVE-2026-15806: `urllib.request.HTTPPasswordMgr`
sent credentials added for one URL scheme (e.g. `https://`) to requests
against the same host over a different scheme (e.g. `http://`) -
disclosed via an oss-security post, dated after 2026-11-29's check.
Confirmed not applicable: grepped the whole codebase (excluding
`tests/`) for `import urllib`, `HTTPPasswordMgr`, `import webbrowser`,
and the decompression modules (`zlib`/`gzip`/`bz2`/`lzma`) - zero
matches anywhere in shipped code. `web_server.py` only ever acts as an
HTTP *server* (`http.server.ThreadingHTTPServer`); nothing in this
project makes an outbound HTTP request, let alone one carrying stored
credentials. (Tests use `urllib.request.urlopen()` as a plain,
credential-free client against the test server itself - unaffected
either way, and not shipped code regardless.) Also checked two other
2026 advisories search surfaced for unrelated stdlib modules -
CVE-2026-6100 (use-after-free in a decompression module) and
CVE-2026-4786 (command injection via `webbrowser.open()`) - same
result, neither module imported anywhere.

**2026-11-29's original findings re-confirmed inapplicable, nothing new
on them:** CVE-2026-1502 (`http.client` proxy-tunnel CR/LF), CVE-2026-0672
(`http.cookies.Morsel` header injection), CVE-2026-0865
(`wsgiref.headers.Headers` newline injection) - this project uses none
of `http.client` as a client, `http.cookies`, or `wsgiref`. Re-checked
`web_server.py`'s three `send_header()` call sites directly (still only
`_send_json`/`_send_html`): still only static literals or a
server-computed `Content-Length`, nothing request-derived, so the
CRLF-injection class the 2026-11-29 entry described still has no entry
point here. Running Python 3.13.18 in this environment this time
(3.11.18 on 2026-11-29) - newer than every cited CVE's fix version, for
reference, though it doesn't matter given none of the vulnerable code
paths are reachable.

**No code change. No dependency change.** Slice 4 (durable execution,
last full check 2026-11-30) is now the genuinely least-recently-checked
slot - confirmed against the corrected table above, not restated from
a prior entry's own pointer. Flagging this explicitly so the next
session trusts the full date table over whatever the newest entry's
closing line says, the same way this session just did.

Sources: [CVE-2026-1502](https://cve.circl.lu/vuln/CVE-2026-1502), [oss-security: urllib.request.HTTPPasswordMgr cross-scheme credential disclosure (CVE-2026-15806)](https://www.openwall.com/lists/oss-security/2026/08/18/3), [python.org security-announce 2026-04](https://mail.python.org/archives/list/security-announce@python.org/2026/4/), [CVE-2026-3644 http.cookies](https://www.rapid7.com/db/vulnerabilities/cve-2026-3644/), [CVE-2026-0865 wsgiref (Debian tracker)](https://security-tracker.debian.org/CVE-2026-0865)

---

## 2026-12-07 — Slice 1 re-check: model/provider landscape (NOTHING CHANGED)

Slice 1 (last full check 2026-11-27) was the least-recently-checked full
slice per that entry's own closing note - slices 2-5 were all re-checked
more recently (2026-12-04, 2026-12-05, 2026-11-30, 2026-12-06
respectively). Re-verified rather than rotating further, since 10 days
had passed and this slice carries the only still-open item in the
rotation (the OpenAI side).

**Anthropic side: re-confirmed unchanged against the primary source.**
`platform.claude.com/docs/en/about-claude/model-deprecations` is still
reachable. The two IDs `llm_provider.py`'s `_call_anthropic()` hardcodes
are still both **Active**, same dates as 2026-11-27's check:
`claude-sonnet-5` (not sooner than June 30, 2027), `claude-opus-5` (not
sooner than July 24, 2027). No change.

**OpenAI side: still unverified, still blocked.** `developers.openai.com`
still fails DNS resolution from this environment's egress proxy
(`ENOTFOUND`) - the identical failure 2026-11-27 and 2026-09-11 both
recorded. Per the WebFetch tool's own guidance ("if another host has
failed the same way, stop trying more sites"), did not also retry
`help.openai.com`, which failed the same way on 2026-11-27 - no new
information would come from repeating an already-known network block.

**Why no code change follows:** unchanged from 2026-11-27's reasoning -
`anthropic`/`openai`/`requests` are not installed in this environment
(the zero-dependency constraint), so `LLMProvider.detect_providers()`
can never set either provider available regardless of what the real
APIs do, and `generate()` always resolves to `_mock_response()`. The
OpenAI-side model-ID risk stays open and blocked for the same structural
reason it always has; it is not something this environment can resolve
without an allowed network host, and not something the zero-dependency
constraint lets a session work around by installing `openai` to check
directly.

**No action needed this run.** Both halves of slice 1 are exactly where
2026-11-27 left them - confirms the research log isn't silently drifting
on a slice nobody revisits, rather than finding anything new. Slice 2
(2026-12-04) is now the least-recently-checked full slice for the next
session that picks the ecosystem rotation.

Sources: [Anthropic model deprecations](https://platform.claude.com/docs/en/about-claude/model-deprecations)
(primary, reachable, this date); OpenAI deprecations remain unreachable
from this environment (`developers.openai.com` — `ENOTFOUND`).

---

## 2026-12-12 — Slice 5 re-check: OTel GenAI semconv stability (NO CHANGE)

Per checkpoint 124's rotation, slice 5 (observability, last checked
2026-12-06) was due. Re-checked the one open watch item from that
baseline sweep and the 2026-12-06 entry below: whether OTel's GenAI
semantic conventions have reached Stable since. **They have not** -
still Development status as of the most recent sources (a Dash0 guide
updated 2026-09-14 states the only Stable attributes on a GenAI span are
`error.type`/`server.port`/`server.address`, inherited from core
conventions, not anything GenAI-specific; the official
`semantic-conventions-genai` repo, moved out of the main repo at v1.42.0
on 2026-06-12, still carries no 1.0 tag). One source notes a stability
*split by area* - chat/embeddings conventions are described as more
mature than agent/tool-orchestration ones - but that's a gradient within
Development, not a release. The standing conclusion from the 2026-09-11
baseline is unchanged: emit raw OTLP from stdlib `urllib` using `gen_ai.*`
names rather than depend on a convention still this unsettled - if it
churns, the fix is renaming string constants, not vendoring a spec
version. Did not re-check the Langfuse/ClickHouse sink question itself
(see 2026-12-06 below) - no new signal surfaced for it this pass, and it
didn't need re-verifying this soon after that entry. **No code or
dependency change.** Rotation pointer now slice 6 (whatever that slice
covers per the full six-slice table - not re-derived this session;
confirm against the table in a future entry rather than guessing).

Sources: [DEV Community: OpenTelemetry's GenAI semantic conventions are not stable yet](https://dev.to/azena-ai/opentelemetrys-genai-semantic-conventions-are-not-stable-yet-heres-what-actually-shipped-in-2026-3mke), [Dash0: OpenTelemetry GenAI semantic conventions explained (updated 2026-09-14)](https://www.dash0.com/knowledge/opentelemetry-genai-semantic-conventions-explained), [open-telemetry/semantic-conventions-genai](https://github.com/open-telemetry/semantic-conventions-genai).

---

## 2026-12-06 — Slice 5 re-check: observability platform choice (ACQUISITION FOUND, VERDICT UNCHANGED)

Checkpoint 118's Next Steps named slice 4 (durable execution) as the
least-recently-checked slot, but that's not what the rotation's own math
says: slice 4 was fully re-checked 2026-11-30, slice 2 on 2026-12-04, and
slice 3 on 2026-12-05 - all more recent than slice 5's last *full* check,
which is still the 2026-09-11 baseline. 2026-11-28's session only
re-checked one piece of slice 5 (the OTel GenAI semconv stability
question, itself re-confirmed unchanged - still "Development", no
Stable attributes) without re-surveying the observability *platform*
question the baseline actually answered with a Langfuse verdict. That
makes slice 5 the genuinely stalest full slice, not slice 4. Treating
checkpoint 118's restated claim as authoritative without re-deriving it
would have skipped this slice again for a third cycle in a row -
exactly the kind of staleness this log exists to prevent.

**Finding: Langfuse was acquired by ClickHouse, announced 2026-01-16 -
verdict for this project is unchanged.** Confirmed via Langfuse's own
announcement (`langfuse.com/blog/joining-clickhouse`) and ClickHouse's
blog (`clickhouse.com/blog/clickhouse-acquires-langfuse-open-source-llm-observability`),
corroborated by InfoWorld's 2026-01-19 coverage: the Langfuse team joined
ClickHouse, Langfuse Cloud keeps running as a standalone service, and
both parties state core features stay under the existing **MIT** license
(the `ee/`-only carve-out the baseline already noted). The acquisition
is unsurprising in hindsight - Langfuse v3 had already made ClickHouse
its core data layer before the deal, the same reason the baseline
recommends the project's six-container self-hosted stack (web, worker,
Postgres, ClickHouse, Redis, MinIO). This is the same shape of risk
promptfoo's OpenAI acquisition was (2026-03-09, re-checked 2026-11-28,
"resolved, no risk") - a dependency's owner changing doesn't matter if
the license and self-hosting terms survive it, and here they're
reported to. One live discrepancy, not resolved: secondary
pricing-aggregator pages disagree on whether self-hosted SSO/RBAC still
ship free post-acquisition or now sit behind the `LANGFUSE_EE_LICENSE_KEY`
gate alongside SCIM/audit-logging/data-retention-policies (which the
baseline already placed behind that gate) - `langfuse.com` itself
doesn't resolve from this session's network (DNS failure, same
unreachable-host shape as `arxiv.org` in checkpoint 118's slice-3 entry),
so the primary pricing/license-key docs couldn't be read directly to
settle it. Doesn't change the verdict either way: this project still
emits no telemetry of any kind today, so which specific EE features are
gated is a question for whoever eventually turns Langfuse on, not a
blocker now.

**No code change. No dependency change** - this project still has zero
third-party dependencies and emits nothing Langfuse could ingest; the
standing conclusion ("add capability underneath the existing code,
adopt an observability sink only once there's real work to observe")
is unaffected by who owns the vendor. Slice 1 (model/provider landscape,
re-checked 2026-11-27) is now the least-recently-checked full slice for
the next session that picks the ecosystem rotation; slice 4 (2026-11-30),
2 (2026-12-04) and 3 (2026-12-05) all remain fresher than that.

Sources: [Langfuse: Joining ClickHouse](https://langfuse.com/blog/joining-clickhouse), [ClickHouse welcomes Langfuse: The future of open-source LLM observability](https://clickhouse.com/blog/clickhouse-acquires-langfuse-open-source-llm-observability), [ClickHouse buys Langfuse as data platforms race to own the AI feedback loop (InfoWorld, 2026-01-19)](https://www.infoworld.com/article/4118621/clickhouse-buys-langfuse-as-data-platforms-race-to-own-the-ai-feedback-loop.html), [Langfuse pricing - self-host (secondary, unresolved discrepancy)](https://langfuse.com/pricing-self-host.md)

---

## 2026-12-05 — Slice 3 re-check: agent frameworks — org/budget/capacity modeling (TWO REAL CANDIDATES FOUND, NEITHER ADOPTABLE)

Least-recently-checked slice (last dedicated check 2026-10-14, per that
entry and checkpoint 117's Next Steps). Standing question, unchanged from
every prior check of this slice: has anything appeared that actually
models an org (departments, budgets, capacity) as first-class data the
way this project's `departments.py`/`budgets.py` do, rather than generic
orchestration?

**Finding: for the first time in this slice's rotation, two real
candidates turned up** - both worth recording in detail rather than
folding into another "nothing changed."

- **SynthOrg** (`github.com/Aureliolo/synthorg`) - genuinely the closest
  match yet: companies have departments, a hierarchy (including a CEO
  role), department templates, an org-chart dashboard, per-run budget
  settings, and runs that hit a hard cost ceiling park until an operator
  raises it - the same shape of idea as this project's budget-gated
  escalation. Checked directly rather than trusting the search summary:
  **license is BUSL-1.1** (Business Source License), exactly the kind of
  source-available-dressed-as-open-source license this log's own rules
  flag - free only for non-competing orgs under 500 employees/contractors,
  converting to Apache 2.0 on a future Change Date set in the LICENSE
  file, not today. On top of the license trap: the repository was
  **archived by its owner on 2026-09-03** (read-only, no further commits
  possible), has 11 stars, and its own README describes it as
  **pre-alpha and not yet fully working**. Three independent
  disqualifiers (license, dead, unfinished), any one of which would be
  enough on its own.
- **OfficeTown** (arXiv 2610.23194, "Generative Organizations for
  Evolving Agent Intelligence") - a generated organization with 12
  professionals across 7 departments, a staffing target and cap, run
  over a 181-day simulated window. Could not be checked past the search
  summary: `arxiv.org` is not reachable from this session's network
  (DNS resolution fails - would need to be added to the environment's
  allowed hosts to fetch directly). No evidence of a public code release
  surfaced in what *is* reachable, so per this log's own confidence-note
  convention this stays unverified rather than promoted to a finding -
  recorded as a candidate to re-check if network access to arXiv is ever
  granted, not as "checked."

Secondary 2026 framework releases turned up in the same pass (Microsoft
Agent Framework 1.0, Vercel eve 1.0, Embabel 1.0, Koog 1.0, TanStack AI
1.0, Agno v2.6.0) are all generic orchestration/runtime SDKs with no
org/budget/capacity primitives - same conclusion as every prior slice-3
check, not detailed individually here since none is a new candidate.

**No action needed, no code change, no dependency change** - even had
SynthOrg been clean, "research informs design; it never licenses adding
a dependency" per this log's own rule, and the zero-dependency
constraint is unaffected regardless. Slice 4 (durable execution/
persistence, last checked 2026-11-30) and slice 5 (observability, last
partial check 2026-11-28) are now ahead of slice 3 in the
least-recently-checked rotation; slice 6 (security advisories, checked
2026-11-29) and slice 1 (model/provider landscape, checked 2026-11-27)
remain the most recently checked.

Sources: [SynthOrg (github.com/Aureliolo/synthorg)](https://github.com/Aureliolo/synthorg), [OfficeTown abstract (arxiv.org/abs/2610.23194)](https://arxiv.org/abs/2610.23194), [Microsoft Agent Framework 1.0](https://vikasgoyal.github.io/industries/agentic/agentic-ai-2026-04-15.html), [Vercel eve 1.0 GA](https://builtin.com/articles/vercel-eve-agentic-infrastructure-release-20261130)

---

## 2026-12-04 — Slice 2 re-check: MCP spec changes (NOTHING CHANGED)

Least-recently-checked slice in the rotation (last dedicated check
2026-09-18, vs. slice 4 at 2026-11-30, slice 6 at 2026-11-29, slice 1 at
2026-11-27).

**Finding: still nothing newer than 2026-07-28.** The official changelog
and secondary coverage (The Register, WorkOS, the Agentic AI Foundation)
all agree 2026-07-28 remains the current specification as of late
November 2026, with the next revisions targeted for March and September
2027 - no announced date has slipped closer. Same shape already on
record from 2026-09-18's entry: protocol-level sessions removed (version/
client-identity/capability info now rides in each request's `_meta`
instead of an `initialize` handshake), a new `server/discover` call
replacing that handshake, `ping`/`logging/setLevel`/SSE stream
resumability removed outright, Roots/Sampling/Logging/Dynamic Client
Registration deprecated under a 12-month backward-compat window in favor
of Client ID Metadata Documents (CIMD), and server-initiated requests
now restricted to windows where the server is actively processing a
client request. Nothing here changes the standing answer: exposing this
system as an MCP server (stdio, JSON-RPC, zero new dependency) remains
the same cheap, high-value, not-yet-built, not-blocked candidate every
prior check of this slice has identified.

**No code change. No dependency change.** Slice 3 (agent frameworks -
org/budget/capacity modeling, last checked 2026-10-14) is now the
least-recently-checked slot for the next session that picks the
ecosystem rotation.

Sources: [modelcontextprotocol.io/specification/2026-07-28/changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog), [The 2026-07-28 Specification](https://blog.modelcontextprotocol.io/posts/2026-07-28/), [MCP gets an enterprise makeover](https://theregister.com/ai-and-ml/2026/07/29/mcp-gets-an-enterprise-makeover/5280027), [MCP's stateless spec, explained](https://workos.com/blog/mcp-stateless-spec-2026-07-28)

---

## 2026-11-30 — Slice 4, durable execution / persistence (CHECKED, STILL NOTHING ACTIONABLE)

Picked slice 4 over slice 5 (observability) - both were flagged as
least-recently-checked (still reflecting the 2026-09-11 baseline per
2026-11-29's entry), and slice 4 is the one with no partial re-check at all
since then (slice 5's OTel GenAI semconv piece was re-checked 2026-11-28).

Temporal (the project this slice exists to watch, per
`DAILY_ROUTINE_PROMPT.md`: "relevant only if Postgres is ever on the
table") had a genuinely large 2026: a $300M Series D at a $5B valuation
(February), a serverless-workers/workflow-streams announcement at Replay
2026 (May) aimed at AI agent workflows specifically, new integrations with
AWS Strands Agents (June), and a $550M Series E at a $12.55B valuation
(September) with company-reported numbers of 1.9 trillion+ monthly actions
and 43M+ open-source installs. None of this changes the answer for this
project: Temporal's AI-agent push is about orchestrating durable workflows
with retries/replay across process restarts, which is a different problem
than what `workflows.py`'s `WorkflowManager` solves here (in-process
task sequencing with budget/approval gates, not crash-resilient replay) -
and CLAUDE.md's "zero third-party dependencies" standing constraint means
this is a would-adopt-if-ever question, not a current gap. No Postgres (or
any other durable-storage dependency) is on the table for this project
today, so this slice's trigger condition still doesn't hold.

**No code change. No dependency change - research never licenses adding
one regardless of what it finds.** Slice 5 (observability, beyond the
semconv-specific 2026-11-28 re-check) is now the least-recently-checked
slot for the next session that picks the ecosystem rotation.

Sources: [temporal.io/news](https://temporal.io/news), [Temporal raises $300M Series D at a $5B valuation as AI drives demand for Durable Execution](https://temporal.io/blog/temporal-raises-usd300m-series-d-at-a-usd5b-valuation), [Announcing new Temporal capabilities from Replay 2026](https://temporal.io/blog/replay-2026-product-announcements), [Durable Digest: June 2026](https://temporal.io/blog/durable-digest-june-2026), [temporal raises 550m at a 12.55b valuation](https://temporal.io/news/temporal-raises-550m-at-a-12-55b-valuation)

---

## 2026-11-29 — Slice 6, security advisories touching `http.server` (CHECKED, NOT APPLICABLE TO THIS CODEBASE)

Picked slice 6 (security advisories) rather than slice 4 (durable execution -
no Postgres on the table, nothing new to check) or slice 5 (observability -
OTel GenAI semconv was just re-checked 2026-11-28, still "Development"),
since RESEARCH_LOG's own note names slices 4-6 as the least-recently-checked
rotation (no dedicated re-check since the 2026-09-11 baseline), and slice 6
is the one with a concrete, dated thing to look for: `web_server.py`
(`from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer`) is
the one place this project exposes network-facing stdlib code.

**Found real, dated 2026 CVEs in the `http.server`/`http.client`/`wsgiref`
family - none apply to this codebase's reachable paths.** CVE-2026-1502
(CPython, fixed before 3.10.21): CR/LF bytes weren't rejected in
`http.client`'s proxy-tunnel header/host handling - this project never acts
as an HTTP client (no `requests`/`anthropic`/`openai` installed or reachable
in this environment, confirmed in prior checkpoints' research). CVE-2026-0672
(`http.cookies.Morsel` header injection) and CVE-2026-0865
(`wsgiref.headers.Headers` newline injection) - this project uses neither
`http.cookies` nor `wsgiref` anywhere. A researcher write-up (not an official
CVE) also describes CRLF injection in `http.server` itself via header values
built from untrusted input. Checked `web_server.py` directly: all three
`send_header()` call sites (`_send_json`/`_send_html`) pass only static
literals (`"application/json"`, `"text/html; charset=utf-8"`) or a
server-computed `Content-Length` - never anything derived from `self.path`,
request headers, or the request body. No request-derived value reaches a
response header anywhere in this file, so the CRLF-injection class these
advisories describe has no entry point here. Running Python 3.11.18 in this
environment, for reference, though the specific CVE fix-version bar
(3.10.21) doesn't matter given the above.

**No code change results from this.** `http.server`'s own docs already say
it "is not recommended for production use" (the same caveat CVE-2021-28861's
dispute notes) - already a known, accepted limitation of this dev-facing
dashboard server, not a new finding. Noted here so a future session doesn't
re-walk the same advisories from scratch; the next slice-6 check should look
for anything new rather than re-confirming this one.

Sources: [CVE-2026-1502](https://cve.circl.lu/vuln/CVE-2026-1502), [python.org security-announce 2026-04](https://mail.python.org/archives/list/security-announce@python.org/2026/4/), [CVE-2026-3644 http.cookies](https://mail.python.org/archives/list/security-announce@python.org/thread/H6CADMBCDRFGWCMOXWUIHFJNV43GABJ7/), [CRLF injection in CPython's http.server and wsgiref (researcher write-up)](https://aydinnyunus.github.io/2026/04/24/crlf-injection-cpython-http-server-wsgiref/), [CVE-2021-28861 (disputed)](https://www.wiz.io/vulnerability-database/cve/cve-2021-28861)

**Not re-checked this run, so not claimed as current:** slice 4 (durable
execution) and slice 5 (observability, beyond semconv's own 2026-11-28
re-check) still reflect the 2026-09-11 baseline. Next session picking the
research slice should treat those, not slice 6 (re-checked today) or slice 1
(re-checked 2026-11-27), as the least-recently-checked.

---

## 2026-11-28 — Open watch items re-check: promptfoo license, OTel GenAI semconv (BOTH: NOTHING CHANGED)

Picked the two explicit "Open watch items" from the 2026-09-11 baseline sweep
rather than slices 4-6 (durable execution/observability/security advisories),
which were only ever covered in that same one-time baseline and have no
dedicated rotation slot of their own in `DAILY_ROUTINE_PROMPT.md`'s six-slice
list - these two are concrete, dated flags actually meant to be re-checked,
so they take priority over re-surveying three broad areas from scratch.

**promptfoo license post-acquisition: resolved, no risk.** OpenAI announced
the acquisition 2026-03-09; promptfoo's own `promptfoo.dev/blog/promptfoo-joining-openai`
post and OpenAI's acquisition announcement both commit to keeping the
project open source, integrated into OpenAI Frontier rather than folded away.
No source found any license change - this repo doesn't depend on promptfoo
(it's an external CLI, per the baseline's own note), so the only exposure was
"the project disappears or relicenses out from under us," which did not
happen. Nothing to act on; closing this watch item rather than carrying it
forward indefinitely.

**OTel GenAI semconv: still not stable, watch item stays open.** As of the
most recent sources found (through ~September 2026), every `gen_ai.*`
attribute, span, metric and event in the official registry still carries the
"Development" stability badge - none are Stable, and the spec's own pages
still describe a transition plan to be published before stabilization, with
no date given. The June 2026 move to a dedicated `semantic-conventions-genai`
repo (noted in the baseline) hasn't changed that. Unchanged from the
baseline's conclusion: this repo emits no OTel today, so the only
consequence of waiting is that any `gen_ai.*` constants adopted later still
need to be self-sourced strings rather than a dependency's stable contract.

**Not re-checked this run, so not claimed as current:** slices 4 (durable
execution), 5 (observability platform choice), 6 (security advisories) -
these still reflect the 2026-09-11 baseline's findings (DBOS/Langfuse
verdicts, LiteLLM supply-chain compromise) with no dedicated re-check since.
Next session picking the research slice should treat these, not slice 1
(re-checked 2026-11-27) or 2/3 (re-checked 2026-09-18/2026-10-14), as the
least-recently-checked.

Sources: [promptfoo joining openai](https://promptfoo.dev/blog/promptfoo-joining-openai), [openai to acquire promptfoo](https://openai.com/index/openai-to-acquire-promptfoo/), [OpenTelemetry GenAI semantic conventions explained](https://www.dash0.com/knowledge/opentelemetry-genai-semantic-conventions-explained), [OpenTelemetry gen-ai spans spec](https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-spans/index.md)

---

## 2026-11-27 — Slice 1 re-check: model/provider landscape (PARTIAL RISK CLOSED, ONE STILL OPEN)

Re-checked the 2026-09-11 open risk rather than rotating to a never-checked
slice: that entry was the only one flagged as an actual risk (the other two
were "nothing changed"), 2.5 months had passed, and the daily checkpoint
cadence (97-109) had not touched `llm_provider.py`'s model lists in that
time, so it was overdue regardless of rotation order.

**Anthropic side: resolved, verified against the primary source this time.**
`platform.claude.com/docs/en/about-claude/model-deprecations` is reachable
from this environment (unlike the OpenAI hosts below) and gives a dated,
authoritative table. The exact two IDs `_call_anthropic()` hardcodes are
both **Active**:

| API model name | State | Tentative retirement |
|---|---|---|
| `claude-sonnet-5` | Active | not sooner than June 30, 2027 |
| `claude-opus-5` | Active | not sooner than July 24, 2027 |

Newer `claude-sonnet-5-5`/`claude-opus-5-5` exist and are also Active (and
are what this very session is running on/falling back through per its own
system context), but `sonnet-5`/`opus-5` are not deprecated, just not the
newest point release — nothing here requires a code change. The 2026-09-11
entry's "resolve the model IDs against a reachable authoritative source"
build candidate is closed for the Anthropic half.

**OpenAI side: still unverified, still blocked, same as 2026-09-11.**
Both `developers.openai.com` and (tried as an alternate host)
`help.openai.com` fail DNS resolution from this environment's egress proxy
(`ENOTFOUND` — outside the allowed network domains). Per the WebFetch tool's
own guidance, did not try a third OpenAI host after two failed the same way.
Search-result aggregators (not primary source) repeat the same
2026-09-11 picture with no material new information and still disagree with
each other on `gpt-4o`'s exact API retirement date (one claims January 2027,
another claims it already happened); `gpt-4-turbo`/`gpt-3.5-turbo` variants
show up on aggregator-reported "October 2026" and "September 2026"
deprecation-notice dates, unconfirmed against the real deprecations page.
Confidence: unchanged from 2026-09-11 — search-summary-only, not upgraded to
verified.

**Why no code change follows from either finding:** `_call_openai()` and
`_call_anthropic()` are unreachable in this deployment regardless of what
the real APIs do — `anthropic`/`openai`/`requests` are not installed
(confirmed live: `import anthropic`/`import openai`/`import requests` all
raise `ModuleNotFoundError` in this environment), so
`LLMProvider.detect_providers()` can never set `self.available["anthropic"]`
or `["openai"]` True no matter what environment variables are set, and
`generate()` always resolves to `_mock_response()`. This is the same
"not reachable given real caller behavior" reasoning checkpoint 109's
research pass applied to a `task_executor_v2` path — a correct-today,
dead-if-the-landscape-shifts code path doesn't meet this project's
"prove it live" bar for a fix, and the zero-dependency constraint means it
cannot be proven live here without installing a package this project
deliberately excludes. Recorded rather than fixed, same as the 2026-09-11
build candidates #2 (making the mock fallback distinguishable in the
returned dict) and #3 (sourcing model IDs from `config.json`) — both still
open, now explicitly still open rather than silently dropped.

**No action needed this run.** Anthropic risk closed; OpenAI risk stays
open and blocked; the three 2026-09-11 build candidates are still standing
backlog, not forgotten.

Sources: [Anthropic model deprecations](https://platform.claude.com/docs/en/about-claude/model-deprecations)
(primary, reachable, this date);
OpenAI deprecations remain unreachable from this environment
(`developers.openai.com`, `help.openai.com` — both `ENOTFOUND`).

---

## 2026-10-14 — Slice 3: Agent frameworks — org/budget/capacity modeling (NOTHING CHANGED)

Least-recently-checked slice - never dedicated-checked before today (only the 2026-09-11 baseline sweep touched it in passing). Standing question: has anything appeared that actually models an org (departments, budgets, capacity) the way this project does?

**Finding: still no.** No agent framework, open-source or otherwise, treats departments/budgets/capacity/staffing as first-class data. Checked against the baseline's named candidates plus 2026 activity:

- **Microsoft Agent Framework** (MIT, 1.0 GA 2026-04-03) - AutoGen's successor; generic orchestration, no org-structure primitives.
- **CrewAI** (MIT) - 1.15.x line through 2026-07-20 added a "skills" registry; role/goal/backstory is persona flavor, not org modeling.
- **LangGraph** - unchanged from baseline (library MIT; `langgraph-api` server still Elastic 2.0 - the source-available trap flagged previously still applies).
- **OpenAI AgentKit/Agents SDK** - visual builder plus sequential handoffs; no org concept. Swarm remains dead/archived.
- **MetaGPT** (MIT; canonical repo moved `geekan/MetaGPT` → `FoundationAgents/MetaGPT`) - CEO/CTO/PM role-play models a dev team's SDLC, not departments/budgets/capacity.
- **ChatDev** - moved to "ChatDev 2.0 / DevAll" (2026-01-07), now a general zero-code multi-agent platform; the original CEO/CTO virtual-software-company metaphor is frozen on a maintenance-only `chatdev1.0` branch.
- **Anthropic Claude Agent SDK** - subagents/Agent Teams/hooks are generic, nestable orchestration primitives; no org/budget concept.

Two 2026 research papers are the closest things in spirit, but neither is an adoptable framework and neither ships code: **CORPGEN** (Microsoft Research, arXiv:2602.14229, Feb 2026) - digital employees with persistent identity and daily/monthly plans, evaluated on OSWorld Office; no public code found. **MiniCorp** (arXiv listing, Oct 2026) - an office simulator pairing a market model with internal agents, checkpointed/replayable decisions; research-only, no code to evaluate for license or maintenance.

**Confidence note:** several sources above (the MetaGPT repo-move date, some CrewAI/ChatDev specifics) came back via third-party aggregator/blog summaries rather than primary docs or changelogs, not confirmed against a primary source this pass - flagged here rather than upgraded to verified fact, per this log's own convention.

**No action needed.** Nothing found changes the 2026-09-11 baseline conclusion. Zero-dependency stdlib-only stays the design regardless of findings, per project rule.

---

## 2026-09-18 — Slice 2: MCP spec changes (NOTHING CHANGED)

Least-recently-checked slice in the rotation - the baseline sweep (2026-09-11)
answered "MCP is settled" against the **2026-07-28** spec; this is the first
dedicated re-check of that specific claim, one week later.

**Finding: no newer spec version has shipped.** 2026-07-28 remains current -
still the largest revision since MCP's launch (stateless protocol core,
Multi Round-Trip Requests, header-based routing on `Mcp-Method`/`Mcp-Name`,
cacheable list results, authorization hardening toward OAuth/OIDC, Tasks
moved out of core into a formal `io.modelcontextprotocol/tasks` extension,
Roots/Sampling/Logging deprecated under a 12-month backward-compat window,
Dynamic Client Registration deprecated in favor of CIMD). The project's own
roadmap has moved to Working/Interest Groups organized around priority areas
rather than dated releases, so there is no announced date for a next
revision to watch for.

**No action needed.** Exposing this system as an MCP server (over stdio,
JSON-RPC on stdin/stdout, no dependency) remains the same cheap, high-value,
not-yet-built integration the baseline sweep already identified - still not
built, still not blocked on anything.

Sources: [The 2026-07-28 Specification](https://blog.modelcontextprotocol.io/posts/2026-07-28/),
[The 2026-07-28 MCP Specification Release Candidate](https://blog.modelcontextprotocol.io/posts/2026-07-28-release-candidate/),
[The 2026 MCP Roadmap](https://blog.modelcontextprotocol.io/posts/2026-mcp-roadmap/).

---

## 2026-09-11 — Slice 1: model/provider landscape (OPEN RISK FOUND)

First run of the rotating check. **Finding: `llm_provider.py`'s OpenAI model
list is stale relative to the current generation, and at least one nearby ID
has a shutdown date inside the next two months.**

`_call_openai()` tries `gpt-4o` → `gpt-4-turbo` → `gpt-3.5-turbo`;
`_call_openai_tools()` tries `gpt-4o` → `gpt-4-turbo`. What search results
report (see confidence caveat below):

- `chatgpt-4o-latest` — deprecation announced 2025-11-18, **removed from the
  API 2026-02-17**. Not an ID we use, but it means the 4o family is being
  retired.
- `gpt-4-0314` — **shut down 2026-03-26**. `gpt-4-0613` — **scheduled
  shutdown 2026-10-23**, roughly six weeks out. Again not our exact IDs, but
  adjacent.
- Plain `gpt-4o` was reported as continuing in the API past the ChatGPT
  retirement, so it is probably still live — *probably* is doing real work in
  that sentence.
- Currently recommended family is **GPT-5.1** (e.g. `gpt-5.1-chat-latest`).

**Confidence: medium, NOT verified against the primary source.**
`developers.openai.com` is **blocked by this environment's network egress
proxy** (`EGRESS_BLOCKED`), so the authoritative deprecations page could not
be fetched. Everything above is from search-result summaries.

**Why this matters more than it looks:** when every OpenAI model in the list
fails, `_call_openai()` falls back to mock — and `generate()`'s mock fallback
is *silent*. A user with only `OPENAI_API_KEY` set would get mock output
while `get_status()` still named OpenAI as the provider. (`generate_with_tools()`
raises instead of falling back, so the tool path fails loudly — that
asymmetry was deliberate, and this finding is the argument for it.)

**Build candidates arising, for a future run:**
1. Resolve the model IDs against a reachable authoritative source, then
   update both OpenAI model lists — and re-check the Anthropic and NVIDIA IDs
   the same way.
2. Make the silent mock fallback in `generate()` visible in the result, the
   same way `used_tools` made a missing tool path visible. A caller should be
   able to tell that it got mock output because every real model failed.
3. Consider driving model IDs from `config.json` rather than hardcoding them
   in `llm_provider.py`, so a deprecation is a config edit rather than a code
   change.

Sources: [OpenAI API deprecations](https://developers.openai.com/api/docs/deprecations)
(blocked from this environment),
[VentureBeat on the GPT-4o API end date](https://venturebeat.com/ai/openai-is-ending-api-access-to-fan-favorite-gpt-4o-model-in-february-2026),
[OpenAI help centre: retiring GPT-4o](https://help.openai.com/en/articles/20001051-retiring-gpt-4o-and-other-chatgpt-models).

**Note for future runs:** some primary sources are egress-blocked here. Record
whether a finding is primary-source-verified or search-summary-only, and do
not upgrade the second into the first.

---

## 2026-09-11 — Baseline sweep: orchestration, platforms, infrastructure

Prompted by the question of whether an off-the-shelf framework should take
over this project. Three parallel research passes.

### Standing conclusion

**Keep the code; add capability underneath it.** Nothing surveyed models
departments, budgets, capacity or compensation — every platform would force
that domain logic to be re-expressed as nodes, which is precisely the
rigidity Flowise cited when it archived. The domain logic is the asset; the
hole was that agents couldn't *do* anything. Hence the tool-calling work
(checkpoints 34/36) rather than a migration.

### Orchestration frameworks

| Project | License | State (2026-09-11) | Verdict |
|---|---|---|---|
| Pydantic AI | MIT | 19.9k★, active | **Viable** if a framework is ever wanted — owns only the agent loop |
| OpenAI Agents SDK | MIT | 29.3k★, active | **Viable**, same reason. Swarm (its predecessor) is dead |
| Temporal | MIT (server + SDKs) | 23.0k★, active; `temporalio[openai-agents]` GA 2026-03-23 | Real, but heavy for one user — see DBOS below |
| LangGraph | library MIT, **`langgraph-api` Elastic 2.0** | 41.4k★ | **Trap.** The durable server you'd actually want needs a paid key in production |
| Microsoft AutoGen | MIT | 60.9k★ but **last push 2026-04-15**, maintenance mode | Dead end. Successor: `microsoft/agent-framework` (MIT, 1.0 GA 2026-04-03) |
| AG2 | Apache-2.0 | **4.9k★** | AutoGen fork trading on borrowed reputation |
| CrewAI | MIT | 58.4k★, active | Opinionated role-play crews; thin on durability |
| Agno | Apache-2.0 (relicensed Feb 2026) | 42.1k★ | Framework free; **self-hosted control plane is Enterprise-only** |
| AgentScope | Apache-2.0 | 31.3k★, active | Genuinely free; thinner Western community |
| Letta | Apache-2.0 | 24.7k★ | A memory/agent *server*, not an orchestrator |
| Strands | Apache-2.0 | **renamed** `sdk-python` → `harness-sdk` | Rename = churn signal |
| Mastra | Apache-2.0 core + **proprietary `ee/`** | 27.9k★ | TypeScript only — wrong language |

### Self-hosted platforms

- **Archived / dead:** Flowise (archived 2026-08-13 — its sunset note says low-code graph builders "hit the limit" as coding agents got good), AgentGPT (archived 2026-01-28), SuperAGI (last push 2025-01-22).
- **License traps:** n8n is **Sustainable Use License**, non-OSI — internal business use fine, but Projects/RBAC/SSO/log-streaming are Enterprise and 2026 added per-execution fees to self-hosted Business. Dify is "**modified Apache-2.0**" banning multi-tenant operation — a Sustainable-Use clause wearing an Apache hat; 9-container compose, 4–8 GB. Open WebUI stopped being OSI open source at v0.6.6 (Apr 2025). AutoGPT's platform is PolyForm Shield.
- **Clean licenses:** Activepieces (MIT core + proprietary `ee/`), OpenHands (MIT, 87k★, v1.16.0 2026-08-27), AnythingLLM (MIT), Langflow (MIT), Windmill (AGPL).
- **What a platform would actually replace:** scheduler, credential vault, connector catalog, retries, run-history UI. Nothing replaces the domain logic.

### Infrastructure

- **LLM gateway — do NOT adopt LiteLLM.** MIT core, and it does what `llm_provider.py` hand-rolls. But: **2026-03-24 supply-chain compromise** — PyPI `litellm` 1.82.7/1.82.8 shipped a malicious `litellm_init.pth` that executed on *every Python process start* and exfiltrated SSH keys, cloud credentials and `.env` API keys (TeamPCP campaign, via a poisoned Trivy in LiteLLM's CI; yanked in ~3h). Also mid-Rust-migration through Dec 2026. Our five HTTP shapes already work. Alternative if ever needed: **Bifrost** (Apache-2.0, single Go binary, no Python dependency).
- **Observability — Langfuse is the one worth adopting** when there is real work to observe. **MIT for all product features** since June 2025, no seat/retention caps self-hosted; only SCIM, audit logs, project-RBAC and UI customization are EE. Cost: v3+ is **six containers** (web, worker, Postgres, ClickHouse, Redis, MinIO), ~4 vCPU / 8 GB. **Legacy Ingestion API sunsets 2026-11-16** — send OTLP with `x-langfuse-ingestion-version: 4`. Avoid Phoenix (**Elastic 2.0**, not OSI) and Helicone (Apache but maintenance mode since the Mintlify acquisition, March 2026).
- **OTel GenAI semconv is NOT stable.** As of v1.42.0 (2026-06-12) `gen_ai.*` moved to a dedicated repo with no releases/tags; nothing marked Stable as of July 2026, no 1.0, no timeline. Emit raw OTLP from stdlib `urllib` using `gen_ai.*` names — if the convention churns, you change string constants.
- **Durable execution — DBOS over Temporal at this scale.** `dbos` (PyPI, 2.x) is **MIT**, an in-process *library*: `@DBOS.workflow` / `@DBOS.step` decorators plus a Postgres connection string, no new service. Temporal is MIT but a separate cluster + Elasticsearch (~$400–900/mo for a small prod deploy). **Restate's runtime is BSL-1.1**; **Inngest's server is SSPL**. Only relevant once Postgres is on the table.
- **Memory — skip all of them.** Letta/Mem0/Cognee are Apache-2.0 but are services wrapping an embedding table. **Zep retired its self-hosted Community Edition (April 2025, more Feb 2026)** — only Graphiti remains OSS and now needs Neo4j/FalkorDB/Kuzu. Postgres + pgvector is the right shape for one user.
- **Evals — promptfoo**, MIT, used as an *external CLI binary* so it costs nothing in dependency terms. **Acquired by OpenAI (announced 2026-03-09)**, publicly committed to staying open source — worth watching for a license change. DeepEval and Inspect AI are pytest-first, which does not fit this repo's bare-script test convention.
- **MCP is settled.** Spec **2026-07-28** current, SDKs shipped alongside, formal ≥12-month deprecation-to-removal lifecycle, Python SDK stable, 10k+ public servers. Exposing this system as an MCP server remains the cheapest high-value integration — and over stdio it is JSON-RPC on stdin/stdout, ~200 stdlib lines, so it need not cost a dependency either.

### Open watch items

- `llm_provider.py` hardcodes model IDs (`claude-sonnet-5`, `claude-opus-5`, `gpt-4o`, `gpt-4-turbo`, `nvidia/nemotron-3-ultra-550b-a55b`). A deprecation degrades the system to mock **silently**. Re-check periodically.
- promptfoo's license post-acquisition.
- OTel GenAI semconv reaching 1.0.
