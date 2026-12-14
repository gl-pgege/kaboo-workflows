"""Thinking that ends an assistant message never reaches the model.

A reply that stops for a tool call but holds only thinking leaves the
conversation with an assistant message ending in ``reasoningContent`` and an
empty result message; Bedrock rejects the next call, and every later turn that
replays it.
"""

from __future__ import annotations

import copy
from typing import Any, cast

from strands import Agent

from kaboo_workflows.hooks import ContextHook
from kaboo_workflows.hooks._transcript import drop_trailing_thinking, join_turns
from kaboo_workflows.testing import ScriptedModel


def _thinking(text: str) -> dict[str, Any]:
    return {"reasoningContent": {"reasoningText": {"text": text, "signature": "sig"}}}


def _use(tool_use_id: str) -> dict[str, Any]:
    return {"toolUse": {"toolUseId": tool_use_id, "name": "run", "input": {}}}


def _result(tool_use_id: str) -> dict[str, Any]:
    return {
        "toolResult": {"toolUseId": tool_use_id, "status": "success", "content": [{"text": "ok"}]}
    }


BROKEN: list[dict[str, Any]] = [
    {"role": "user", "content": [{"text": "build the dashboard"}]},
    {"role": "assistant", "content": [_thinking("first, the model"), _use("t1")]},
    {"role": "user", "content": [_result("t1")]},
    {"role": "assistant", "content": [_thinking("the case switch can't be recalculated")]},
    {"role": "user", "content": []},
]


def test_thinking_with_nothing_after_it_is_dropped_and_the_empty_turns_with_it() -> None:
    fixed = join_turns(drop_trailing_thinking(BROKEN))
    assert fixed == BROKEN[:3]


def test_thinking_before_a_call_or_a_text_stays() -> None:
    kept = [
        {"role": "user", "content": [{"text": "hi"}]},
        {"role": "assistant", "content": [_thinking("plan"), _use("t1")]},
        {"role": "user", "content": [_result("t1")]},
        {"role": "assistant", "content": [_thinking("done"), {"text": "Here it is."}]},
    ]
    assert drop_trailing_thinking(kept) is kept


def test_the_conversation_passed_in_is_not_changed() -> None:
    before = copy.deepcopy(BROKEN)
    drop_trailing_thinking(BROKEN)
    assert BROKEN == before


async def test_a_turn_after_a_thinking_only_reply_reaches_the_model_without_it() -> None:
    model = ScriptedModel(final_text="Carrying on.")
    agent = Agent(
        model=model,
        hooks=[ContextHook()],
        messages=cast(Any, copy.deepcopy(BROKEN)),
        callback_handler=None,
    )

    await agent.invoke_async("go on")

    sent = model.calls[-1]
    for message in sent:
        if message["role"] == "assistant":
            assert "reasoningContent" not in message["content"][-1]
        assert message["content"]


class _ThinkingOnlyThenText(ScriptedModel):
    """First answers with thinking alone yet stops for a tool call, then with text.

    Like Bedrock, it refuses a conversation in which an assistant message ends
    with thinking.
    """

    def __init__(self) -> None:
        super().__init__(final_text="Done.")
        self.sent: list[list[dict[str, Any]]] = []

    async def stream(
        self, messages: Any, tool_specs: Any = None, system_prompt: Any = None, **kwargs: Any
    ):  # type: ignore[override]
        self.sent.append(copy.deepcopy(messages))
        for message in messages:
            content = message.get("content") or []
            if message["role"] == "assistant" and content and "reasoningContent" in content[-1]:
                raise ValueError("The final block in an assistant message cannot be `thinking`.")
        yield {"messageStart": {"role": "assistant"}}
        if len(self.sent) == 1:
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"reasoningContent": {"text": "Next the DCF."}}}}
            yield {"contentBlockDelta": {"delta": {"reasoningContent": {"signature": "sig"}}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": "Done."}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}
        yield {
            "metadata": {
                "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
                "metrics": {"latencyMs": 1},
            }
        }


async def test_a_reply_that_stops_for_a_call_it_never_wrote_does_not_end_the_turn() -> None:
    model = _ThinkingOnlyThenText()
    agent = Agent(model=model, hooks=[ContextHook()], callback_handler=None)

    result = await agent.invoke_async("build it")

    assert "Done." in str(result)
    assert len(model.sent) == 2
