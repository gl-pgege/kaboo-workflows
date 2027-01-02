"""A memory past ``compact_at`` is replaced by a masked copy once the run finishes.

Every finished call but the newest ``keep_recent_turns`` is masked. The run
keeps the whole transcript, so a second call in the same run sees everything; a
memory under ``compact_at`` stays as it is; a call paused on an interrupt is
kept whole; without a context window (the default policy) nothing is masked.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from strands import Agent
from strands.hooks import HookRegistry
from strands.hooks.events import AfterInvocationEvent, BeforeInvocationEvent

from kaboo_workflows._context import HistoryExchange, set_history_exchange
from kaboo_workflows.hooks import HistoryHook, HistoryPolicy
from kaboo_workflows.hooks._transcript import mask_transcript
from tests.fakes import FakeModel

BIG = json.dumps({"queryExecutionId": "q-1", "padding": "x" * 2000})
PLACEHOLDER = "Result cleared (athena___run_query, queryExecutionId=q-1): call it again to see it."
COMPACTING = HistoryPolicy(compact_at_tokens=100, compact_to_tokens=50, keep_recent_turns=1)
"""Any memory of one full call (about 550 tokens) is past ``compact_at``; the newest call stays whole."""


def _result(tool_use_id: str, text: str) -> dict[str, Any]:
    return {
        "toolResult": {"toolUseId": tool_use_id, "status": "success", "content": [{"text": text}]}
    }


def _call(n: int, *, result: str = BIG, name: str = "athena___run_query") -> list[Any]:
    """A finished call: its brief, reasoning and a tool call, the result, a report."""
    return [
        {"role": "user", "content": [{"text": f"brief {n}"}]},
        {
            "role": "assistant",
            "content": [
                {"reasoningContent": {"reasoningText": {"text": "thinking", "signature": "s"}}},
                {"text": f"checking {n}"},
                {"toolUse": {"toolUseId": f"c{n}", "name": name, "input": {"n": n}}},
            ],
        },
        {"role": "user", "content": [_result(f"c{n}", result)]},
        {"role": "assistant", "content": [{"text": f"report {n}"}]},
    ]


def _masked_call(n: int) -> list[Any]:
    return [
        {"role": "user", "content": [{"text": f"brief {n}"}]},
        {
            "role": "assistant",
            "content": [
                {"text": f"checking {n}"},
                {
                    "toolUse": {
                        "toolUseId": f"c{n}",
                        "name": "athena___run_query",
                        "input": {"n": n},
                    }
                },
            ],
        },
        {"role": "user", "content": [_result(f"c{n}", PLACEHOLDER)]},
        {"role": "assistant", "content": [{"text": f"report {n}"}]},
    ]


def _paused_call(n: int) -> list[Any]:
    """A call stopped on an ask_user interrupt: its last tool call has no result."""
    question = {"toolUse": {"toolUseId": f"q{n}", "name": "ask_user", "input": {"question": "?"}}}
    return [*_call(n)[:3], {"role": "assistant", "content": [question]}]


def _mask(messages: list[Any], **overrides: Any) -> list[Any]:
    options: dict[str, Any] = {
        "min_chars": 1500,
        "kept": set(),
        "tools": {"athena___run_query", "ask_user"},
        **overrides,
    }
    return mask_transcript(messages, **options)


def _result_texts(messages: list[Any]) -> list[str]:
    return [
        b["toolResult"]["content"][0]["text"]
        for m in messages
        for b in m["content"]
        if "toolResult" in b
    ]


def test_a_finished_call_keeps_brief_text_calls_and_report_but_not_results_or_reasoning() -> None:
    assert _mask(_call(1)) == _masked_call(1)


@pytest.mark.parametrize(
    ("call", "overrides"),
    [
        pytest.param(_call(1, result="3 rows"), {}, id="shorter-than-min-chars"),
        pytest.param(_call(1), {"kept": {"athena___run_query"}}, id="keep-tools"),
        pytest.param(_call(1, name="researcher"), {}, id="delegate-report"),
    ],
)
def test_some_results_survive_masking(call: list[Any], overrides: dict[str, Any]) -> None:
    assert _result_texts(_mask(call, **overrides)) == _result_texts(call)


def test_masking_drops_the_structured_copy_of_every_result() -> None:
    call = _call(1, result="3 rows")
    call[2]["content"][0]["toolResult"]["structuredContent"] = {"rows": 3}

    masked = _mask(call)

    assert _result_texts(masked) == ["3 rows"]
    assert all(
        "structuredContent" not in b.get("toolResult", {}) for m in masked for b in m["content"]
    )


def test_a_call_paused_on_an_interrupt_is_kept_whole() -> None:
    assert _mask([*_call(1), *_paused_call(2)]) == [*_masked_call(1), *_paused_call(2)]


def test_masking_a_masked_transcript_changes_nothing() -> None:
    once = _mask([*_call(1), *_call(2)])

    assert _mask(once) == once


@pytest.mark.parametrize(
    ("keep_recent", "masked"),
    [(0, 3), (1, 2), (2, 1), (3, 0), (5, 0)],
)
def test_the_newest_keep_recent_calls_are_kept_whole(keep_recent: int, masked: int) -> None:
    calls = [_call(1), _call(2), _call(3)]

    result = _mask([m for call in calls for m in call], keep_recent=keep_recent)

    expected = [*(_masked_call(n + 1) for n in range(masked)), *calls[masked:]]
    assert result == [m for call in expected for m in call]


# ── HistoryHook compacting past compact_at ───────────────────────────────────


@pytest.fixture(autouse=True)
def _isolate_exchange() -> Iterator[None]:
    set_history_exchange(None)
    yield
    set_history_exchange(None)


def _fire(hook: HistoryHook, agent: Agent, event_type: Any) -> None:
    registry = HookRegistry()
    registry.add_hook(hook)
    registry.invoke_callbacks(event_type(agent=agent))


def _agent() -> Agent:
    return Agent(model=FakeModel(), callback_handler=None)


def test_a_memory_past_compact_at_is_written_back_masked_and_the_run_keeps_it_whole() -> None:
    exchange = HistoryExchange()
    set_history_exchange(exchange)
    agent = _agent()
    agent.messages = [*_call(1), *_call(2)]

    _fire(HistoryHook("k", enabled=True, policy=COMPACTING), agent, AfterInvocationEvent)

    assert exchange.outbound["k"] == [*_call(1), *_call(2)]
    assert exchange.written_back()["k"] == [*_masked_call(1), *_call(2)]


def test_a_memory_under_compact_at_stays_as_it_is() -> None:
    exchange = HistoryExchange(persisted={"k": _masked_call(1)})
    set_history_exchange(exchange)
    agent = _agent()
    agent.messages = [*_call(1), *_call(2)]
    roomy = HistoryPolicy(compact_at_tokens=100_000, compact_to_tokens=50_000, keep_recent_turns=1)

    _fire(HistoryHook("k", enabled=True, policy=roomy), agent, AfterInvocationEvent)

    assert "k" not in exchange.persisted
    assert exchange.written_back()["k"] == [*_call(1), *_call(2)]


def test_compaction_keeps_the_newest_keep_recent_turns_whole() -> None:
    exchange = HistoryExchange()
    set_history_exchange(exchange)
    agent = _agent()
    agent.messages = [*_call(1), *_call(2), *_call(3), *_call(4)]
    policy = HistoryPolicy(compact_at_tokens=100, compact_to_tokens=50, keep_recent_turns=2)

    _fire(HistoryHook("k", enabled=True, policy=policy), agent, AfterInvocationEvent)

    assert exchange.persisted["k"] == [*_masked_call(1), *_masked_call(2), *_call(3), *_call(4)]


def test_a_second_call_in_the_same_run_is_seeded_with_the_whole_transcript() -> None:
    set_history_exchange(HistoryExchange())
    hook = HistoryHook("k", enabled=True, policy=COMPACTING)
    first = _agent()
    first.messages = [*_call(1), *_call(2)]
    _fire(hook, first, AfterInvocationEvent)

    second = _agent()
    _fire(hook, second, BeforeInvocationEvent)

    assert second.messages == [*_call(1), *_call(2)]


def test_an_agent_loads_its_memory_as_kept_and_compacts_it_for_when_the_run_finishes() -> None:
    # Memory is loaded exactly as the host keeps it; the masked copy replaces it only once a run
    # finishes (a paused run resumes from exactly what it had).
    exchange = HistoryExchange(inbound={"k": [*_call(1), *_call(2)]})
    set_history_exchange(exchange)
    agent = _agent()
    hook = HistoryHook("k", enabled=True, policy=COMPACTING)

    _fire(hook, agent, BeforeInvocationEvent)
    assert agent.messages == [*_call(1), *_call(2)]

    _fire(hook, agent, AfterInvocationEvent)
    assert exchange.persisted["k"] == [*_masked_call(1), *_call(2)]


def test_without_a_context_window_memory_is_loaded_and_written_back_as_it_is() -> None:
    exchange = HistoryExchange(inbound={"k": _call(1)}, persisted={"k": _masked_call(1)})
    set_history_exchange(exchange)
    hook = HistoryHook("k", enabled=True)
    agent = _agent()

    _fire(hook, agent, BeforeInvocationEvent)
    _fire(hook, agent, AfterInvocationEvent)

    assert agent.messages == _call(1)
    assert exchange.written_back()["k"] == _call(1)
