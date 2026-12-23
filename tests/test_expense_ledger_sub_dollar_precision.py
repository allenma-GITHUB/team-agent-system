#!/usr/bin/env python3
"""
The individual expense ledger (`main_v2.budget_expenses()`'s CLI output and
`static/dashboard.html`'s `loadBudgetExpenses()`) prints every
`BudgetManager.ExpenseRecord` - `labor`/`workflow_step` entries that are
routinely tens or hundreds of dollars, mixed with `llm_tokens` entries that
are routinely a fraction of one, at this system's placeholder
$0.00001/token rate (`task_executor_v2._charge_token_cost()`). Checkpoint 68
already fixed exactly this "sub-$1 total rounds to a misleading $0.00" gap
for the *aggregated* Spend By Category rollup (`performance._format_amount()`,
`dashboard.html`'s `amount >= 1 ? money : moneyPrecise` ternary) - but the
per-expense ledger views were added later (checkpoints ~119-121) and never
got the same treatment, even though they mix the exact same two magnitudes
in the exact same list.

Confirmed live before this fix, via a real end-to-end `submit`/`process`
run (no mocked BudgetManager, no hand-built ExpenseRecord) inside an
isolated temp directory:

    engineering  llm_tokens     $0.00  agent=engineering_head task=0001 - 120 tokens via mock
    engineering  labor          $105.00  agent=engineering_head task=0001 - ...

A genuinely-charged $0.0012 llm_tokens expense (`request_expense()` itself
returned `ok=True` - this money really did land in the department's `spent`)
printed as "$0.00" - byte-for-byte identical to a declined or nonexistent
charge, the exact "convenient fiction" this project's conventions warn
against. The real, unmodified `loadBudgetExpenses()` source has the
identical gap: a hand-fed /api/budget-expenses payload with a $0.0001 entry
rendered `$0` (`money()`'s 0-decimal-place formatting).

Fixed: `main_v2.budget_expenses()` now formats each amount with
`performance._format_amount()` - the same helper `generate_report()`'s
Spend By Category section already uses (2 decimals at $1 or more, 5 below
it) - instead of a bare `f"${e.amount:,.2f}"`. `dashboard.html`'s
`loadBudgetExpenses()` now applies the same `amount >= 1 ? money :
moneyPrecise` ternary its own sibling, `loadReport()`'s Spend By Category
bars, already uses. Neither change touches amounts that were already >= $1
(labor/workflow_step entries keep rendering exactly as before - pinned
below), and neither changes what gets charged, logged, or persisted -
display only, same as checkpoint 68's own fix.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import contextlib
import io

import main_v2
from agent_state import (BASE_HOURLY_RATE_BY_TYPE, DEFAULT_BASE_HOURLY_RATE,
                          SKILL_MULTIPLIER_BASE, SKILL_MULTIPLIER_PER_LEVEL)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


class IsolatedCwd:
    """Same technique tests/test_cli_budget_unknown_department_note.py uses:
    a throwaway temp directory with its own config.json and data/, so this
    never touches the repo's own tracked data/*.json."""

    def __enter__(self):
        self._original_cwd = os.getcwd()
        self._tmpdir = tempfile.mkdtemp()
        shutil.copy(os.path.join(REPO_ROOT, "config.json"), self._tmpdir)
        os.chdir(self._tmpdir)
        return self._tmpdir

    def __exit__(self, *exc):
        os.chdir(self._original_cwd)
        shutil.rmtree(self._tmpdir, ignore_errors=True)


def _captured(fn, *args, **kwargs):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        result = fn(*args, **kwargs)
    return result, buf.getvalue()


def test_real_submit_and_process_produces_a_fully_precise_llm_tokens_line():
    """End-to-end, no mocking of BudgetManager or ExpenseRecord: a real
    `submit` + `process` cycle genuinely charges a sub-$1 llm_tokens expense
    (confirmed live in this fix's own discovery, see module docstring) and
    a much larger labor expense in the same task. Both must now print at
    full, honest precision for the small one and the familiar 2-decimal
    form for the large one - never a rounded-to-$0 figure for money that
    really was spent."""
    print_section("1. A Real Task's llm_tokens Charge Prints Full Precision")
    with IsolatedCwd():
        _, log = _captured(
            main_v2.submit_task, "Fix a tiny typo", department="engineering", estimated_hours=0.5)
        print(log)
        _, log = _captured(main_v2.process_tasks, parallel=False)
        print(log)
        _, log = _captured(main_v2.budget_expenses, "engineering")
        print(log)

        # recent_expenses() sorts newest-first and `main_v2.budget_manager`
        # is the real module-level singleton (see test_cli_budget_unknown_
        # department_note.py's own comment on this) - its in-memory
        # expense_log persists across IsolatedCwd()s and across this
        # module's own two-pass main() loop, so only the two newest lines
        # (this call's own labor + llm_tokens charges) are this test's.
        lines = [l for l in log.splitlines() if "llm_tokens" in l or " labor " in l]
        this_call = lines[:2]
        token_line = next(l for l in this_call if "llm_tokens" in l)
        labor_line = next(l for l in this_call if " labor " in l)

        # The real charge (tokens * $0.00001) must appear at its own real
        # precision, not rounded down to "$0.00" - and must NOT be the bare
        # 2-decimal "$0.00" this fix replaces.
        assert re.search(r"\$0\.\d{5}\b", token_line), (
            f"llm_tokens line lost its sub-cent precision: {token_line!r}")
        assert "$0.00 " not in token_line, (
            f"llm_tokens line still shows the misleading rounded-to-zero form: {token_line!r}")

        # A genuinely >= $1 entry must still render the familiar 2-decimal
        # form, not gain spurious extra digits.
        assert re.search(r"\$\d+\.\d\d\s", labor_line), f"labor line lost 2-decimal formatting: {labor_line!r}"
        assert re.search(r"\$\d+\.\d{3,}", labor_line) is None, (
            f"labor line gained spurious sub-cent digits: {labor_line!r}")


def test_a_real_multi_dollar_expense_keeps_its_original_form():
    """Regression guard: a labor expense that is itself genuinely >= $1
    (the common case) must keep rendering with the original 2-decimal
    money format - this fix only changes formatting below $1, the same
    scope checkpoint 68's own fix had. Computes the expected figure from
    AgentProfile.hourly_rate() itself rather than hardcoding engineering_
    head's current config.json rate, so this doesn't silently stop
    checking anything if that rate ever changes."""
    print_section("2. Real >= $1 Expenses Keep Their Original 2-Decimal Form")
    from departments import DepartmentManager
    agent_config = DepartmentManager.get_agent_config("engineering_head")
    base = BASE_HOURLY_RATE_BY_TYPE.get(agent_config["type"], DEFAULT_BASE_HOURLY_RATE)
    rate = base * (SKILL_MULTIPLIER_BASE + SKILL_MULTIPLIER_PER_LEVEL * agent_config["skill_level"])
    expected = round(rate * 2.0, 2)

    with IsolatedCwd():
        _, _ = _captured(
            main_v2.submit_task, "A bigger task", department="engineering", estimated_hours=2.0)
        _, _ = _captured(main_v2.process_tasks, parallel=False)
        _, log = _captured(main_v2.budget_expenses, "engineering")
        print(log)
        assert f"${expected:,.2f}" in log, f"expected ${expected:,.2f} in: {log!r}"


# --- dashboard.html ---------------------------------------------------

def _dashboard_source() -> str:
    return open(os.path.join(REPO_ROOT, "static", "dashboard.html"), encoding="utf-8").read()


def _node_available() -> bool:
    from shutil import which
    return which("node") is not None


def _render_expenses_via_node(expenses: list) -> str:
    """Runs the real, unmodified loadBudgetExpenses() (plus the helpers it
    calls: escapeHtml, money, moneyPrecise) under node, with `api()`/`fetch`
    stubbed to hand back a canned /api/budget-expenses payload - same
    extraction technique checkpoints 109-111/133/134 use for
    renderTaskDetail()/loadWorkflows()."""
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

    import json as _json

    script = f"""
const document = {{
  getElementById: (id) => ({{
    set textContent(v) {{}},
    set innerHTML(v) {{ if (id === "expense-list") global.__captured = v; }},
    set hidden(v) {{}},
  }}),
}};
function $(sel) {{ return document.getElementById(sel.replace('#', '')); }}
global.__captured = "";
global.fetch = async (path) => ({{ ok: true, json: async () => ({{expenses: {_json.dumps(expenses)}}}) }});
{extract("escapeHtml")}
{extract("money")}
{extract("moneyPrecise")}
{extract("api")}
{extract("loadBudgetExpenses")}
loadBudgetExpenses().then(() => process.stdout.write(global.__captured));
"""
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(script)
        path = f.name
    try:
        out = subprocess.run(["node", path], capture_output=True, text=True, check=True)
        return out.stdout
    finally:
        os.remove(path)


def _make_expense(amount: float, category: str = "llm_tokens") -> dict:
    return {
        "department": "engineering", "category": category, "amount": amount,
        "timestamp": "now", "agent_id": "engineering_head", "task_id": "0001",
        "description": "120 tokens via mock",
    }


def test_dashboard_source_uses_the_sub_dollar_ternary_for_expenses():
    """Pins the fix's presence in the real file: the expense-list map must
    now branch on `e.amount >= 1`, the same convention loadReport()'s Spend
    By Category bars already use, not a bare money(e.amount) call."""
    print_section("3. loadBudgetExpenses() Uses amount >= 1 ? money : moneyPrecise")

    source = _dashboard_source()
    section = source.split("async function loadBudgetExpenses")[1].split("async function refreshAll")[0]

    assert "money(e.amount)" not in section or "e.amount >= 1 ? money(e.amount)" in section, (
        "regressed: expense amounts must be formatted via the sub-$1-aware ternary")
    assert "e.amount >= 1 ? money(e.amount) : moneyPrecise(e.amount)" in section


def test_dashboard_live_render_shows_full_precision_for_a_sub_dollar_expense():
    print_section("4. Live Node Repro: A Real Sub-$1 Expense Renders Full Precision")
    if not _node_available():
        print("  node not available in this environment - skipping live render, "
              "source check above still covers the fix")
        return

    html = _render_expenses_via_node([_make_expense(0.0001)])
    print(f"  rendered HTML:\n{html}\n")

    assert "$0.00010" in html, f"expected full-precision figure, got: {html!r}"
    assert ">$0<" not in html, f"regressed to the rounded-to-zero form: {html!r}"


def test_dashboard_live_render_keeps_whole_dollar_form_for_a_real_dollar_expense():
    print_section("5. Live Node Repro: A Real >= $1 Expense Keeps Its Original Form")
    if not _node_available():
        print("  node not available in this environment - skipping")
        return

    html = _render_expenses_via_node([_make_expense(210.0, category="labor")])
    print(f"  rendered HTML:\n{html}\n")

    assert "$210" in html
    assert "$210.00000" not in html, f"gained spurious sub-cent digits: {html!r}"


def test_dashboard_live_render_handles_a_mixed_list_correctly():
    """The ledger genuinely mixes both magnitudes in one list (a labor
    charge and an llm_tokens charge for the same task) - confirmed live in
    this fix's own discovery. Each entry must be judged on its own amount,
    not a once-per-render decision."""
    print_section("6. Live Node Repro: A Mixed List Formats Each Entry On Its Own")
    if not _node_available():
        print("  node not available in this environment - skipping")
        return

    html = _render_expenses_via_node([_make_expense(0.0012, category="llm_tokens"),
                                       _make_expense(105.0, category="labor")])
    print(f"  rendered HTML:\n{html}\n")

    assert "$0.00120" in html
    assert "$105" in html
    assert ">$0<" not in html


def main():
    print("\n" + "=" * 60)
    print("  EXPENSE LEDGER SUB-$1 PRECISION TEST")
    print("=" * 60)

    for _ in range(2):  # run twice back-to-back: no hidden cross-run state
        test_real_submit_and_process_produces_a_fully_precise_llm_tokens_line()
        test_a_real_multi_dollar_expense_keeps_its_original_form()
        test_dashboard_source_uses_the_sub_dollar_ternary_for_expenses()
        test_dashboard_live_render_shows_full_precision_for_a_sub_dollar_expense()
        test_dashboard_live_render_keeps_whole_dollar_form_for_a_real_dollar_expense()
        test_dashboard_live_render_handles_a_mixed_list_correctly()

    print("\n✅ All expense ledger sub-$1 precision tests passed!\n")


if __name__ == "__main__":
    main()
