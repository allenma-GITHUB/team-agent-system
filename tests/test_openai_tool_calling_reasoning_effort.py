#!/usr/bin/env python3
"""
Pins a defect checkpoint 141 introduced when it swapped OPENAI_MODELS_TO_TRY
from non-reasoning models (gpt-4o, gpt-4-turbo) to reasoning models
(gpt-6-sol, gpt-6-luna) and shared that single list between _call_openai
and _call_openai_tools.

OpenAI's own model docs for both gpt-6-sol and gpt-6-luna restrict Chat
Completions function/tool calling to reasoning_effort="none" - the default
is reasoning_effort="medium", under which Chat Completions tool calls
either get dropped or rejected (the documented fix is either the
Responses API, or reasoning_effort="none" on Chat Completions). Checkpoint
141 only updated the model IDs; _call_openai_tools still called
chat.completions.create() with no reasoning_effort at all, so every real
tool-calling turn against the new lineup would silently stop returning
tool_calls or error, for any real OpenAI deployment.

This container has neither OPENAI_API_KEY nor the openai package (see
test_tool_message_translation.py and test_openai_model_deprecation.py's
headers for why), so this test pins the source/behavior that would have
caught this rather than a live call.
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


def test_tool_calling_pins_reasoning_effort_none():
    print_section("1. _call_openai_tools Pins reasoning_effort='none'")

    src = inspect.getsource(LLMProvider._call_openai_tools)
    assert "reasoning_effort" in src, (
        "_call_openai_tools must pass reasoning_effort to chat.completions.create() - "
        "gpt-6-sol/gpt-6-luna default to reasoning_effort='medium', under which Chat "
        "Completions tool calling does not work"
    )
    assert '"none"' in src or "'none'" in src, (
        "reasoning_effort must be set to 'none' - the only value OpenAI's docs say "
        "both gpt-6-sol and gpt-6-luna accept for Chat Completions function calling"
    )


def test_no_tools_call_site_is_untouched():
    print_section("2. _call_openai (No Tools) Is Not Forced Into reasoning_effort")

    # _call_openai never passes tools, so it isn't subject to the Chat
    # Completions function-calling restriction and shouldn't be made to
    # pin a reasoning_effort it doesn't need - the fix belongs only where
    # the actual constraint lives.
    src = inspect.getsource(LLMProvider._call_openai)
    assert "reasoning_effort" not in src, (
        "_call_openai has no tools and no reasoning_effort constraint - "
        "don't carry the tools-only fix over into the plain-generation call site"
    )


def test_both_reasoning_models_in_the_lineup_accept_none():
    print_section("3. Every Model In The Shared Lineup Accepts reasoning_effort='none'")

    # Both models currently in OPENAI_MODELS_TO_TRY (gpt-6-sol, gpt-6-luna)
    # are confirmed, per OpenAI's model docs, to accept reasoning_effort=
    # "none" for Chat Completions tool calling (unlike e.g. gpt-6-astra,
    # which rejects "none" outright). If a future checkpoint adds a model
    # that rejects "none", this is the test that should start failing and
    # force that call site to branch per-model instead of hardcoding one
    # value for every model in the list.
    ids_confirmed_to_accept_none = {"gpt-6-sol", "gpt-6-luna"}
    ids_in_lineup = {model_id for model_id, _ in LLMProvider.OPENAI_MODELS_TO_TRY}

    assert ids_in_lineup == ids_confirmed_to_accept_none, (
        f"lineup changed to {ids_in_lineup}; re-verify each new model accepts "
        f"reasoning_effort='none' for Chat Completions tool calling before trusting "
        f"the single hardcoded value in _call_openai_tools"
    )


if __name__ == "__main__":
    for _ in range(2):  # idempotent: pure source inspection, no state
        test_tool_calling_pins_reasoning_effort_none()
        test_no_tools_call_site_is_untouched()
        test_both_reasoning_models_in_the_lineup_accept_none()

    print("\n✅ All OpenAI tool-calling reasoning_effort tests passed!\n")
