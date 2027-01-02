"""A masked memory still over ``compact_to`` folds its oldest calls into a summary.

The summary pair leads the memory, the newest calls that fit ``compact_to`` stay
as they were (never fewer than ``keep_recent_turns``), and every ``To remember``
block of a summarised report is carried into the summary verbatim. A summary
that fails leaves the masked memory as it is.

The summary is written while the run goes on: the agent hands back at once with
the masked memory, and the run's write-back settles the summary within a bound.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from typing import Any

import pytest
from strands import Agent
from strands.hooks import HookRegistry
from strands.hooks.events import AfterInvocationEvent
from strands.models import Model

from kaboo_workflows._context import HistoryExchange, set_history_exchange
from kaboo_workflows.hooks import HistoryHook, HistoryPolicy
from kaboo_workflows.hooks import history_hook as history_hook_module
from kaboo_workflows.hooks._transcript import mask_transcript, to_remember_blocks
from kaboo_workflows.testing import ScriptedModel
from tests.fakes import BoomModel, FakeModel

SUMMARY_BRIEF = "Summary of your earlier work in this conversation"
REMEMBER = "## To remember\n- warehouse id wh-7\n- revenue is stored in cents"
SUMMARY = "Queries q-1, q-2 and q-3 found $42M of revenue; returns are still open."


def _call(n: int, report: str) -> list[Any]:
    rows = json.dumps({"queryExecutionId": f"q-{n}", "padding": "x" * 2000})
    use = {"toolUseId": f"c{n}", "name": "athena___run_query", "input": {"n": n}}
    result = {"toolUseId": f"c{n}", "status": "success", "content": [{"text": rows}]}
    return [
        {"role": "user", "content": [{"text": f"brief {n}"}]},
        {"role": "assistant", "content": [{"toolUse": use}]},
        {"role": "user", "content": [{"toolResult": result}]},
        {"role": "assistant", "content": [{"text": report}]},
    ]


def _masked(messages: list[Any], keep_recent: int = 1) -> list[Any]:
    return mask_transcript(
        messages, min_chars=1500, kept=set(), tools=set(), keep_recent=keep_recent
    )


def _four_calls() -> list[Any]:
    return [
        *_call(1, f"Report 1.\n\n{REMEMBER}\n\n## Next steps\n- check returns"),
        *_call(2, "Report 2."),
        *_call(3, "Report 3."),
        *_call(4, "Report 4."),
    ]


@pytest.fixture(autouse=True)
def _isolate_exchange() -> Iterator[None]:
    set_history_exchange(None)
    yield
    set_history_exchange(None)


class GatedModel(ScriptedModel):
    """A summarizer that answers only once its gate opens."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.gate = asyncio.Event()

    async def stream(self, *args: Any, **kwargs: Any):
        await self.gate.wait()
        async for event in super().stream(*args, **kwargs):
            yield event


async def _hand_back(
    messages: list[Any], summarizer: Model, *, to: int = 200, keep_recent: int = 1
) -> tuple[HistoryExchange, HookRegistry, Agent]:
    """Run the after-invocation capture with a policy that always compacts, down to ``to`` tokens.

    A full call is about 600 estimated tokens, a masked one about 110.
    """
    exchange = HistoryExchange()
    set_history_exchange(exchange)
    policy = HistoryPolicy(
        compact_at_tokens=1,
        compact_to_tokens=to,
        keep_recent_turns=keep_recent,
        summarizer=summarizer,
    )
    registry = HookRegistry()
    registry.add_hook(HistoryHook("k", enabled=True, policy=policy))
    agent = Agent(model=FakeModel(), callback_handler=None)
    agent.messages = messages
    await registry.invoke_callbacks_async(AfterInvocationEvent(agent=agent))
    return exchange, registry, agent


async def _capture(
    messages: list[Any], summarizer: Model, *, to: int = 200, keep_recent: int = 1
) -> list[Any]:
    """Capture ``messages``, settle the summary, and return the memory written back."""
    exchange, _, _ = await _hand_back(messages, summarizer, to=to, keep_recent=keep_recent)
    await exchange.settle(5)
    return exchange.written_back()["k"]


async def test_the_oldest_calls_fold_into_a_leading_summary_pair_and_the_newest_stay() -> None:
    memory = await _capture(_four_calls(), ScriptedModel(final_text=SUMMARY))

    assert memory[0] == {"role": "user", "content": [{"text": SUMMARY_BRIEF}]}
    assert memory[1] == {"role": "assistant", "content": [{"text": SUMMARY}, {"text": REMEMBER}]}
    assert memory[2:] == _call(4, "Report 4.")


async def test_the_summarizers_tokens_count_in_the_runs_usage() -> None:
    exchange, _, _ = await _hand_back(_four_calls(), ScriptedModel(final_text=SUMMARY))
    await exchange.settle(5)

    assert len(exchange.usage) == 1
    assert exchange.usage[0].total_tokens > 0


async def test_the_newest_calls_that_fit_compact_to_are_kept() -> None:
    summarizer = ScriptedModel(final_text=SUMMARY)

    # Room for the newest call whole and one masked call before it, not two.
    memory = await _capture(_four_calls(), summarizer, to=760)

    prompt = summarizer.calls[-1][0]["content"][0]["text"]
    assert "queryExecutionId=q-2" in prompt and "queryExecutionId=q-3" not in prompt
    assert memory[2:] == [*_masked(_call(3, "Report 3."), keep_recent=0), *_call(4, "Report 4.")]


async def test_a_summary_never_drops_below_keep_recent_turns() -> None:
    summarizer = ScriptedModel(final_text=SUMMARY)

    # compact_to fits no call at all, yet the newest three stay whole.
    memory = await _capture(_four_calls(), summarizer, to=10, keep_recent=3)

    prompt = summarizer.calls[-1][0]["content"][0]["text"]
    assert "queryExecutionId=q-1" in prompt and "queryExecutionId=q-2" not in prompt
    assert memory[2:] == [*_call(2, "Report 2."), *_call(3, "Report 3."), *_call(4, "Report 4.")]


async def test_the_summarizer_is_sent_the_ids_and_told_to_keep_them() -> None:
    summarizer = ScriptedModel(final_text=SUMMARY)

    await _capture(_four_calls(), summarizer)

    prompt = summarizer.calls[-1][0]["content"][0]["text"]
    for n in (1, 2, 3):
        assert f"queryExecutionId=q-{n}" in prompt
        assert f"Report {n}." in prompt
    assert "queryExecutionId=q-4" not in prompt
    instructions = summarizer.system_prompts[-1]
    for kept in ("ID", "decision", "exact figure", "open issue"):
        assert kept in instructions


async def test_a_to_remember_block_survives_a_second_summary_verbatim() -> None:
    first = await _capture(_four_calls(), ScriptedModel(final_text=SUMMARY))

    second = await _capture(
        [*first, *_call(5, "Report 5."), *_call(6, "Report 6.")],
        ScriptedModel(final_text="Everything up to q-5."),
    )

    assert second[0] == {"role": "user", "content": [{"text": SUMMARY_BRIEF}]}
    assert second[1]["content"] == [{"text": "Everything up to q-5."}, {"text": REMEMBER}]


async def test_a_failed_summary_writes_back_the_masked_memory() -> None:
    memory = await _capture(_four_calls(), BoomModel())

    assert memory == _masked(_four_calls())


async def test_a_masked_memory_within_compact_to_is_not_summarised() -> None:
    summarizer = ScriptedModel(final_text=SUMMARY)

    memory = await _capture(_four_calls(), summarizer, to=100_000)

    assert summarizer.calls == []
    assert memory == _masked(_four_calls())


async def test_the_agent_hands_back_before_the_summary_is_written() -> None:
    summarizer = GatedModel(final_text=SUMMARY)

    exchange, _, _ = await _hand_back(_four_calls(), summarizer)

    assert exchange.written_back()["k"] == _masked(_four_calls())
    summarizer.gate.set()
    assert await exchange.settle(5) is True
    assert exchange.written_back()["k"][1]["content"][0] == {"text": SUMMARY}


async def test_a_summary_still_running_when_the_wait_ends_keeps_the_masked_memory() -> None:
    summarizer = GatedModel(final_text=SUMMARY)
    exchange, _, _ = await _hand_back(_four_calls(), summarizer)
    task = exchange.summaries["k"]

    assert await exchange.settle(0.01) is False

    assert exchange.written_back()["k"] == _masked(_four_calls())
    await asyncio.sleep(0)
    assert task.cancelled()
    assert exchange.summaries == {}


async def test_a_newer_capture_cancels_the_summary_of_the_older_one() -> None:
    summarizer = GatedModel(final_text=SUMMARY)
    exchange, registry, agent = await _hand_back(_four_calls(), summarizer)
    older = exchange.summaries["k"]

    agent.messages = [*_four_calls(), *_call(5, "Report 5.")]
    await registry.invoke_callbacks_async(AfterInvocationEvent(agent=agent))
    await asyncio.sleep(0)

    assert older.cancelled()
    summarizer.gate.set()
    await exchange.settle(5)
    assert exchange.written_back()["k"][-1] == _masked(_call(5, "Report 5."))[-1]


async def test_a_summarizer_slower_than_its_timeout_keeps_the_masked_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(history_hook_module, "SUMMARY_TIMEOUT_SECONDS", 0.01)

    memory = await _capture(_four_calls(), GatedModel(final_text=SUMMARY))

    assert memory == _masked(_four_calls())


@pytest.mark.parametrize(
    ("report", "blocks"),
    [
        pytest.param(
            "Done.\n\n## To remember\n- a\n- b\n\n## Next steps\n- c",
            ["## To remember\n- a\n- b"],
            id="heading-to-next-heading",
        ),
        pytest.param(
            "## To remember\n### Ids\n- wh-7\n## Other\n- x",
            ["## To remember\n### Ids\n- wh-7"],
            id="keeps-its-subheadings",
        ),
        pytest.param(
            "Done.\nTo remember: invoice inv-9 is disputed.\nIt was raised in May.\n# Appendix",
            ["To remember: invoice inv-9 is disputed.\nIt was raised in May."],
            id="plain-line-to-next-heading",
        ),
        pytest.param("**To remember**\n- keep me", ["**To remember**\n- keep me"], id="bold-line"),
        pytest.param("Nothing worth noting to remember.", [], id="mid-line-is-not-a-block"),
    ],
)
def test_to_remember_blocks_are_found_verbatim(report: str, blocks: list[str]) -> None:
    assert to_remember_blocks(report) == blocks
