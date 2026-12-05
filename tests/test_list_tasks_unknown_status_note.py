#!/usr/bin/env python3
"""
list_tasks()'s status filter had no way to tell a model "that's not a
real status" from "that status is real but nothing currently matches
it" - the same disclosure gap checkpoint 117 closed one function over
in get_department_capacity(), left open here as a deliberate, named
Next Steps item in that same checkpoint.

all_tasks = [t for t in all_tasks if t.get("status") == status] filters
on a plain string equality with zero validation. A typo ("Queued"), a
hallucinated status ("archived"), and a real status that simply has no
tasks right now ("escalated", in a history with none) all produced the
exact same byte-for-byte payload - confirmed live before touching
anything:

    list_tasks({"status": "escalated"})  -> {"total_matching": 0, "showing": 0, "tasks": []}
    list_tasks({"status": "Queued"})     -> {"total_matching": 0, "showing": 0, "tasks": []}
    list_tasks({"status": "archived"})   -> {"total_matching": 0, "showing": 0, "tasks": []}

A model reading "0 results" from a typo'd filter has no way to tell it
asked the wrong question rather than correctly learning there is
nothing in that state.

Separately: the tool's own description named only three of the four
real status values main_v2.py ever writes ("queued", "completed",
"escalated") - "failed" (written by _task_status_for_result() on a
crashed thread) worked as a filter but was never advertised, so a model
had no way to know to ask for it.

Fix: both the description and a new KNOWN_TASK_STATUSES check now share
one definition. An unrecognized status still filters (so a genuine typo
doesn't silently show everything), but the payload gains a "note"
disclosing exactly why - matching list_tasks's own existing truncation-
note style rather than introducing a new raise (list_tasks has never
raised on bad input, per the Next Steps rationale this checkpoint
closes). A recognized status with zero matches still produces no note -
that case is real and needs no disclosure.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
from pathlib import Path

from tools import KNOWN_TASK_STATUSES, build_readonly_registry


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def _registry_with_tasks(tasks_file: str, tasks: list) -> "ToolRegistry":
    Path(tasks_file).parent.mkdir(parents=True, exist_ok=True)
    Path(tasks_file).write_text(json.dumps(tasks))
    return build_readonly_registry(tasks_file=tasks_file)


def test_typo_and_hallucinated_status_get_the_honest_note():
    print_section("1. A Typo'd Or Hallucinated Status Gets A Disclosure Note")

    tasks_file = "data/test_listnote_mixed.json"
    registry = _registry_with_tasks(tasks_file, [
        {"id": "0001", "description": "a", "department": "engineering",
         "status": "queued", "estimated_hours": 1},
        {"id": "0002", "description": "b", "department": "engineering",
         "status": "failed", "estimated_hours": 1},
    ])

    for bad in ("Queued", "qeued", "archived", "In_Progress"):
        payload = json.loads(registry.execute("list_tasks", {"status": bad}).content)
        print(f"  {bad!r}: total_matching={payload['total_matching']} note={'note' in payload}")

        assert payload["total_matching"] == 0
        assert payload["tasks"] == []
        assert "note" in payload, f"no disclosure for unrecognized status {bad!r}"
        assert bad in payload["note"]
        for known in KNOWN_TASK_STATUSES:
            assert known in payload["note"]


def test_a_real_status_with_genuinely_zero_matches_gets_no_spurious_note():
    """Regression guard: a real status that simply has no matching tasks
    right now must not be contaminated with a note implying it was
    mistyped."""
    print_section("2. A Real Status With Zero Matches Reads Clean - No Note")

    tasks_file = "data/test_listnote_real_empty.json"
    registry = _registry_with_tasks(tasks_file, [
        {"id": "0001", "description": "a", "department": "engineering",
         "status": "queued", "estimated_hours": 1},
    ])

    payload = json.loads(registry.execute("list_tasks", {"status": "escalated"}).content)
    print(f"  escalated (none in this fixture): {payload}")

    assert payload["total_matching"] == 0
    assert payload["tasks"] == []
    assert "note" not in payload


def test_all_four_known_statuses_match_with_no_note():
    """Pins that every status main_v2.py can actually write - including
    'failed', the one the description used to omit - is a recognized
    filter value that produces a clean match with no false disclosure."""
    print_section("3. Every Real Status main_v2.py Writes Is Recognized")

    tasks_file = "data/test_listnote_all_statuses.json"
    registry = _registry_with_tasks(tasks_file, [
        {"id": f"000{i}", "description": s, "department": "engineering",
         "status": s, "estimated_hours": 1}
        for i, s in enumerate(KNOWN_TASK_STATUSES)
    ])

    for status in KNOWN_TASK_STATUSES:
        payload = json.loads(registry.execute("list_tasks", {"status": status}).content)
        print(f"  {status}: total_matching={payload['total_matching']} note={'note' in payload}")

        assert payload["total_matching"] == 1
        assert payload["tasks"][0]["status"] == status
        assert "note" not in payload


def test_unfiltered_list_is_unaffected():
    """No status argument at all must behave exactly as before - this
    fix only ever fires when a status string is actually supplied."""
    print_section("4. Calling Without A Status Filter Is Unaffected")

    tasks_file = "data/test_listnote_unfiltered.json"
    registry = _registry_with_tasks(tasks_file, [
        {"id": "0001", "description": "a", "department": "engineering",
         "status": "queued", "estimated_hours": 1},
        {"id": "0002", "description": "b", "department": "engineering",
         "status": "failed", "estimated_hours": 1},
    ])

    payload = json.loads(registry.execute("list_tasks", {}).content)
    print(f"  no filter: {payload}")

    assert payload["total_matching"] == 2
    assert "note" not in payload


def _cleanup():
    for f in ("data/test_listnote_mixed.json", "data/test_listnote_real_empty.json",
              "data/test_listnote_all_statuses.json", "data/test_listnote_unfiltered.json"):
        Path(f).unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        for _ in range(2):  # run twice back-to-back: no hidden cross-run state
            test_typo_and_hallucinated_status_get_the_honest_note()
            test_a_real_status_with_genuinely_zero_matches_gets_no_spurious_note()
            test_all_four_known_statuses_match_with_no_note()
            test_unfiltered_list_is_unaffected()
    finally:
        _cleanup()

    print("\n✅ All list_tasks unknown-status-note tests passed!\n")
