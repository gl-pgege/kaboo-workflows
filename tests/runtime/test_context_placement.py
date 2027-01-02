"""The run's context opens the person's message, after any tool results the message carries.

A model needs a call's results first in the message after it. A new message that skipped waiting calls
goes in the same message as their results, so the context must follow the results, not lead them.
"""

from __future__ import annotations

from typing import Any

from kaboo_workflows.hooks.context_hook import with_context


def _result(use_id: str) -> dict[str, Any]:
    return {
        "toolResult": {"toolUseId": use_id, "status": "error", "content": [{"text": "Skipped"}]}
    }


def test_the_context_opens_a_plain_message():
    messages = [{"role": "user", "content": [{"text": "hi"}]}]
    assert with_context(messages, "CTX")[0]["content"] == [{"text": "CTX"}, {"text": "hi"}]


def test_the_context_follows_the_results_a_message_opens_with():
    messages = [
        {"role": "user", "content": [{"text": "change it"}]},
        {
            "role": "assistant",
            "content": [{"toolUse": {"toolUseId": "a", "name": "t", "input": {}}}],
        },
        {"role": "user", "content": [_result("a"), {"text": "actually, don't"}]},
    ]

    placed = with_context(messages, "CTX")

    assert placed[2]["content"] == [_result("a"), {"text": "CTX"}, {"text": "actually, don't"}]
    assert messages[2]["content"] == [_result("a"), {"text": "actually, don't"}]
