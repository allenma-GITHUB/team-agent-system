#!/usr/bin/env python3
"""
Checkpoint 133: static/dashboard.html's renderTaskDetail() claims (in its own
comment, right above the block it sits in) to mirror main_v2.show_task()
field-for-field - but checkpoint 132 added a new field to that CLI view
(`delegator_token_costs`, one "Delegator Token Spend (<agent_id>): <tokens>
($<cost>)" line per mid-reasoning delegate_to hop) and this file was never
swept to match. The exact "CLI gets it, the web view doesn't" shape
checkpoints 119-121/126 each closed at a different layer - this is that same
gap, now at dashboard.html's own JS instead of web_server.py's Python.

Confirmed live before this fix: running the real extracted renderTaskDetail()
source (under node, same "no JS engine in the committed test suite"
convention as checkpoints 109-111) against a real two-hop sales ->
engineering -> design delegate_to chain's result (the exact shape
test_delegate_to_token_cost_visibility.py's own multi-hop test proves live)
rendered "Delegation Chain: sales_head -> engineering_head -> design_head"
but neither delegator's real, already-charged token spend appeared anywhere
in the output - not the agent_id, not the token count, not the
[NOT CHARGED] note on the declined one. A caller watching the dashboard had
no way to see money the CLI already discloses.

Fixed: renderTaskDetail() gained a `result.delegator_token_costs` block,
placed (matching main_v2.show_task()'s own ordering) right after Delegation
Confidence and before Delegation Declined - one <dt>/<dd> pair holding one
line per entry, joined with <br>, each in "<agent_id>: <tokens> (<cost>)"
shape with the same [NOT CHARGED: ...] <span class="not-charged"> suffix the
existing Tokens Used line already uses for a declined charge.
"""

import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _dashboard_source() -> str:
    return open(os.path.join(_repo_root(), "static", "dashboard.html")).read()


def _node_available() -> bool:
    from shutil import which
    return which("node") is not None


def _render_via_node(result: dict) -> str:
    """Runs the real, unmodified renderTaskDetail() (plus its two small
    helpers) under node against a hand-built task, same extraction
    technique as the live repro that found this gap: pull each function's
    source out of the real file by brace-matching, stub the two DOM calls
    it makes, and capture what it would have written into innerHTML."""
    import json
    import tempfile

    src = _dashboard_source()

    def extract(name):
        m = re.search(rf"function {name}\(", src)
        assert m, f"{name}() not found in dashboard.html"
        start = m.start()
        depth = 0
        i = src.index("{", start)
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
    set innerHTML(v) {{ global.__captured = v; }},
  }}),
}};
function $(sel) {{ return document.getElementById(sel.replace('#', '')); }}
global.__captured = "";
{extract("moneyPrecise")}
{extract("escapeHtml")}
{extract("renderTaskDetail")}
renderTaskDetail({json.dumps(result)});
process.stdout.write(global.__captured);
"""
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(script)
        path = f.name
    try:
        out = subprocess.run(["node", path], capture_output=True, text=True, check=True)
        return out.stdout
    finally:
        os.remove(path)


# Pure-Python mirror of the fixed block, pinned by
# test_detail_block_renders_every_delegator_entry() below.
def _delegator_lines_mirror(result: dict) -> list:
    out = []
    for entry in result.get("delegator_token_costs") or []:
        not_charged = entry.get("token_cost_charged") is False
        note = (f' [NOT CHARGED: {entry.get("token_budget_note") or ""}]'
                if not_charged else "")
        out.append(f"{entry['agent_id']}: {entry['tokens_used']} "
                   f"(${entry.get('token_cost', 0):.5f}){note}")
    return out


def test_source_has_a_delegator_token_costs_block():
    """Pins the fix's presence and position in the real file: it must exist,
    guard on a non-empty list (not truthiness of a possibly-absent key, and
    not an empty-list false-positive), and sit between Delegation Confidence
    and Delegation Declined - the same order main_v2.show_task() uses."""
    print_section("1. renderTaskDetail() Has the Delegator Token Spend Block")

    source = _dashboard_source()
    assert "result.delegator_token_costs" in source, (
        "renderTaskDetail() must reference delegator_token_costs at all - "
        "this is the exact field checkpoint 132 added to the CLI/result dict"
    )

    confidence_idx = source.index("Delegation Confidence")
    delegator_idx = source.index("result.delegator_token_costs")
    declined_idx = source.index("Delegation Declined")
    assert confidence_idx < delegator_idx < declined_idx, (
        "must sit between Delegation Confidence and Delegation Declined, "
        "matching main_v2.show_task()'s own field order"
    )

    block = re.search(
        r"if \(result\.delegator_token_costs && result\.delegator_token_costs\.length\) \{(.*?)\n    \}",
        source, re.S,
    )
    assert block, "must guard on a non-empty list, not just key presence"


def test_detail_block_renders_every_delegator_entry():
    """The pure-Python mirror, pinned against exactly the shapes the live
    node repro exercises below: a two-hop chain keeps both entries (in
    outermost-first order, matching Delegation Chain), one with its
    [NOT CHARGED] note surviving, and a task with no delegation at all
    renders nothing."""
    print_section("2. Both Delegators' Entries Render, Declined Note Survives")

    two_hop = {
        "delegator_token_costs": [
            {"agent_id": "sales_head", "tokens_used": 1010, "token_cost": 0.0101,
             "token_cost_charged": True},
            {"agent_id": "engineering_head", "tokens_used": 2020, "token_cost": 0.0202,
             "token_cost_charged": False, "token_budget_note": "budget exhausted"},
        ],
    }
    no_delegation = {"tokens_used": 50, "token_cost": 0.0005, "quality_score": 3.0}

    two_hop_lines = _delegator_lines_mirror(two_hop)
    no_delegation_lines = _delegator_lines_mirror(no_delegation)

    print(f"  two-hop lines    : {two_hop_lines}")
    print(f"  no-delegation    : {no_delegation_lines}")

    assert two_hop_lines == [
        "sales_head: 1010 ($0.01010)",
        "engineering_head: 2020 ($0.02020) [NOT CHARGED: budget exhausted]",
    ]
    assert no_delegation_lines == []


def test_live_two_hop_chain_renders_in_the_real_dashboard_js():
    """Full-stack confirmation, same shape as the repro that found this gap:
    runs the REAL dashboard.html source (not the mirror) under node against
    the real two-hop sales -> engineering -> design delegate_to result
    test_delegate_to_token_cost_visibility.py's own multi-hop test proves
    live, and checks the rendered HTML actually contains both delegators'
    figures - not just that the source contains the right-looking string."""
    print_section("3. Live Node Repro Against a Real Two-Hop Result")

    if not _node_available():
        print("  node not available in this environment - skipping live render, "
              "source/mirror checks above still cover the fix")
        return

    task = {
        "id": "t1", "status": "completed", "department": "sales",
        "description": "Ship a new product surface", "created_at": "now",
        "result": {
            "summary": "done", "analysis": "ok", "quality_score": 4.0,
            "tokens_used": 9, "token_cost": 0.00009, "token_cost_charged": True,
            "delegation_chain": ["sales_head", "engineering_head"],
            "delegator_token_costs": [
                {"agent_id": "sales_head", "tokens_used": 1010, "token_cost": 0.0101,
                 "token_cost_charged": True},
                {"agent_id": "engineering_head", "tokens_used": 2020, "token_cost": 0.0202,
                 "token_cost_charged": False, "token_budget_note": "budget exhausted"},
            ],
        },
    }

    html = _render_via_node(task)
    print(f"  rendered HTML:\n{html}\n")

    assert "Delegator Token Spend" in html
    assert "sales_head: 1010 ($0.01010)" in html
    assert "engineering_head: 2020 ($0.02020)" in html
    assert "[NOT CHARGED: budget exhausted]" in html
    # Regression guard: before the fix, the agent_id only ever appeared via
    # Delegation Chain's arrow-joined list, never alongside a token figure.
    assert "1010" in html and "2020" in html


def test_task_with_no_delegation_renders_no_delegator_block():
    """A normal, non-delegated task (the overwhelmingly common case) must
    not grow a stray empty block - same absence-means-never-computed
    convention as every other optional field here."""
    print_section("4. A Non-Delegated Task Renders Nothing For This Field")

    if not _node_available():
        print("  node not available in this environment - skipping")
        return

    task = {
        "id": "t2", "status": "completed", "department": "engineering",
        "description": "Fix a flaky test", "created_at": "now",
        "result": {"summary": "done", "analysis": "ok", "quality_score": 4.0,
                   "tokens_used": 50, "token_cost": 0.0005, "token_cost_charged": True},
    }
    html = _render_via_node(task)
    assert "Delegator Token Spend" not in html


def main():
    print("\n" + "=" * 60)
    print("  DASHBOARD DELEGATOR TOKEN COST VISIBILITY TEST")
    print("=" * 60)

    test_source_has_a_delegator_token_costs_block()
    test_detail_block_renders_every_delegator_entry()
    test_live_two_hop_chain_renders_in_the_real_dashboard_js()
    test_task_with_no_delegation_renders_no_delegator_block()

    print("\n" + "=" * 60)
    print("  ALL TESTS PASSED")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
