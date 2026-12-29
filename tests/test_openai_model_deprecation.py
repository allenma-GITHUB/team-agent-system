#!/usr/bin/env python3
"""
Pins llm_provider.py's OpenAI model lineup against the two confirmed, dated
retirements RESEARCH_LOG.md's 2026-12-27 and 2026-12-29 entries found on
OpenAI's own deprecations page:

  - gpt-4-turbo and gpt-3.5-turbo: shut down 2026-10-23 (already past as of
    this test).
  - gpt-4o / gpt-4.1 / gpt-4o-mini / gpt-4.1-mini: shut down 2027-01-14
    (16 days out as of this commit, 2026-12-29) - recommended replacement
    gpt-6-luna, per OpenAI's own page.

Pre-fix, _call_openai's models_to_try was exactly
[gpt-4o, gpt-4-turbo, gpt-3.5-turbo] and _call_openai_tools kept its own,
separately-hardcoded [gpt-4o, gpt-4-turbo] - two of those three IDs were
already dead and the third had 16 days left, in a container with no
ANTHROPIC/OPENAI_API_KEY and so no test or CI run that would ever exercise
the real API call and notice. This container still has neither key (see
test_tool_message_translation.py's header), so this test pins the model ID
data itself rather than a live call - the same constraint that file
documents.
"""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import inspect

from llm_provider import LLMProvider


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


RETIRED_MODEL_IDS = {
    "gpt-4-turbo",       # shut down 2026-10-23
    "gpt-3.5-turbo",     # shut down 2026-10-23
    "gpt-4o",            # shut down 2027-01-14
    "gpt-4.1",           # shut down 2027-01-14
    "gpt-4o-mini",       # shut down 2027-01-14
    "gpt-4.1-mini",      # shut down 2027-01-14
}


def test_no_retired_model_id_in_the_openai_lineup():
    print_section("1. Retired OpenAI Model IDs Are Not In The Live Lineup")

    ids_tried = {model_id for model_id, _ in LLMProvider.OPENAI_MODELS_TO_TRY}
    print(f"  OPENAI_MODELS_TO_TRY: {ids_tried}")

    overlap = ids_tried & RETIRED_MODEL_IDS
    assert not overlap, f"retired/dead model IDs still in the fallback list: {overlap}"
    assert ids_tried, "the fallback list must not be empty"


def test_both_openai_call_sites_share_one_model_list():
    print_section("2. _call_openai And _call_openai_tools Share One List")

    # Pre-fix each method hard-coded its own tuple; that duplication is
    # exactly how gpt-4-turbo/gpt-3.5-turbo could be retired from one
    # call site's list and missed in the other. Pin that both methods
    # now read the same class-level constant rather than their own
    # literal, so a future retirement can't repeat that drift.
    single_shot_src = inspect.getsource(LLMProvider._call_openai)
    tools_src = inspect.getsource(LLMProvider._call_openai_tools)

    assert "OPENAI_MODELS_TO_TRY" in single_shot_src, \
        "_call_openai must read the shared model list, not its own literal"
    assert "OPENAI_MODELS_TO_TRY" in tools_src, \
        "_call_openai_tools must read the shared model list, not its own literal"


def test_fallback_order_is_capable_model_then_cheap_fallback():
    print_section("3. Fallback Order: Best Model First, Cheap Fallback Second")

    # Matches this file's pre-fix intent (best model tried first, a
    # cheaper/faster model as the fallback) - not a new policy, just
    # re-pinned against the current model names so the shape survives
    # the next rename too.
    ids_in_order = [model_id for model_id, _ in LLMProvider.OPENAI_MODELS_TO_TRY]
    assert ids_in_order[0] == "gpt-6-sol"
    assert "gpt-6-luna" in ids_in_order
    assert ids_in_order.index("gpt-6-sol") < ids_in_order.index("gpt-6-luna")


if __name__ == "__main__":
    for _ in range(2):  # idempotent: pure data/source inspection, no state
        test_no_retired_model_id_in_the_openai_lineup()
        test_both_openai_call_sites_share_one_model_list()
        test_fallback_order_is_capable_model_then_cheap_fallback()

    print("\n✅ All OpenAI model-deprecation tests passed!\n")
