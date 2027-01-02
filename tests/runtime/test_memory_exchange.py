"""The memory exchange: every agent's memory in from the host, every change back out as it happens."""

from __future__ import annotations

from typing import Any

from ag_ui.core import RunAgentInput

from kaboo_workflows._context import HistoryExchange, json_form
from kaboo_workflows.adapters._memory import (
    MEMORY_EVENT,
    MEMORY_STATE_KEY,
    SKIPPED_RESULT,
    _skip_other_agents,
    close_open_calls,
    take_memory,
)


def _user(text: str) -> dict[str, Any]:
    return {"role": "user", "content": [{"text": text}]}


def _reply(text: str) -> dict[str, Any]:
    return {"role": "assistant", "content": [{"text": text}]}


def _memory(
    key: str, messages: list[Any], consumed: list[str] | None = None, **extra: Any
) -> dict[str, Any]:
    return {
        "agentKey": key,
        "version": 3,
        "messages": messages,
        "interruptState": None,
        "agentState": None,
        "consumedMessageIds": consumed or [],
        **extra,
    }


def _collect(exchange: HistoryExchange) -> list[Any]:
    sent: list[Any] = []
    exchange.deliver = sent.append
    exchange.open()
    return sent


def _changes(sent: list[Any]) -> list[dict[str, Any]]:
    return [
        change
        for event in sent
        if getattr(event, "name", None) == MEMORY_EVENT
        for change in event.value["changes"]
    ]


def test_the_exchange_holds_each_agents_memory_and_every_id_accounted_for():
    exchange = HistoryExchange.from_memory(
        [
            _memory("assistant", [_user("hi")], ["u1", "a1"]),
            _memory("assistant.researcher", [_user("brief")], ["x"]),
        ]
    )
    assert exchange.inbound["assistant"] == [_user("hi")]
    assert exchange.consumed == {"u1", "a1", "x"}
    assert exchange.consumed_by["assistant"] == {"u1", "a1"}


def test_messages_that_only_grew_are_sent_as_an_append_with_what_was_taken_in():
    exchange = HistoryExchange.from_memory([_memory("assistant", [_user("hi")], ["u1"])])
    sent = _collect(exchange)

    exchange.sync("assistant", [_user("hi"), _user("and now?"), _reply("Here.")], consumed=["u2"])

    assert _changes(sent) == [
        {
            "kind": "append",
            "agentKey": "assistant",
            "messages": [_user("and now?"), _reply("Here.")],
            "consumedMessageIds": ["u2"],
        }
    ]
    # Nothing new: nothing sent.
    exchange.sync("assistant", [_user("hi"), _user("and now?"), _reply("Here.")])
    assert len(_changes(sent)) == 1


def test_messages_that_changed_are_sent_as_a_replace_carrying_the_agents_own_ids():
    exchange = HistoryExchange.from_memory(
        [
            _memory("assistant", [_user("hi"), _reply("long answer")], ["u1"]),
            _memory("other", [], ["o1"]),
        ]
    )
    sent = _collect(exchange)

    exchange.sync("assistant", [_user("Earlier: summary")])

    (change,) = _changes(sent)
    assert change["kind"] == "replace"
    assert change["memory"]["messages"] == [_user("Earlier: summary")]
    assert change["memory"]["consumedMessageIds"] == ["u1"]


def test_interrupt_and_agent_state_go_with_the_change():
    exchange = HistoryExchange.from_memory([_memory("assistant", [])])
    sent = _collect(exchange)
    waiting = {"interrupts": {"i1": {}}, "context": {}, "activated": True}

    exchange.sync("assistant", [], interrupt_state=waiting, agent_state={"k": 1})

    (change,) = _changes(sent)
    assert change["interruptState"] == waiting and change["agentState"] == {"k": 1}


def test_changes_made_before_the_run_starts_wait_for_it():
    exchange = HistoryExchange.from_memory([])
    sent: list[Any] = []
    exchange.deliver = sent.append

    exchange.sync("assistant", [_user("hi")], consumed=["u1"])
    assert sent == []

    early = exchange.open()
    assert [change["messages"] for event in early for change in event.value["changes"]] == [
        [_user("hi")]
    ]
    exchange.sync("assistant", [_user("hi"), _reply("hello")])
    assert len(sent) == 1


def test_bytes_go_on_the_wire_encoded_and_come_back_the_same():
    picture = {
        "role": "user",
        "content": [{"image": {"format": "png", "source": {"bytes": b"\x89PNG\x00"}}}],
    }
    exchange = HistoryExchange.from_memory([])
    sent = _collect(exchange)

    exchange.sync("assistant", [picture])

    (change,) = _changes(sent)
    encoded = change["messages"][0]["content"][0]["image"]["source"]["bytes"]
    assert not isinstance(encoded, bytes)
    assert json_form([picture]) == [picture]


def _call(*ids: str) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": [{"toolUse": {"toolUseId": i, "name": "t", "input": {}}} for i in ids],
    }


def _results(*ids: str) -> dict[str, Any]:
    return {
        "role": "user",
        "content": [
            {"toolResult": {"toolUseId": i, "status": "success", "content": [{"text": "ok"}]}}
            for i in ids
        ],
    }


def test_open_calls_are_closed_in_the_results_message_after_them():
    closed = close_open_calls([_user("go"), _call("a", "b"), _results("a")], "Skipped")
    assert closed is not None
    assert [block["toolResult"]["toolUseId"] for block in closed[-1]["content"]] == ["a", "b"]
    assert closed[-1]["content"][1]["toolResult"]["status"] == "error"
    assert (
        close_open_calls([_user("go"), _call("a"), _results("a"), _reply("done")], "Skipped")
        is None
    )


def test_a_skip_closes_what_every_other_agent_was_waiting_on():
    exchange = HistoryExchange.from_memory(
        [
            _memory("assistant", [_user("hi")]),
            _memory(
                "assistant.researcher",
                [_user("brief"), _call("x")],
                interruptState={"interrupts": {"i": {}}, "context": {}, "activated": True},
            ),
            _memory("assistant.writer", [_user("brief"), _reply("done")]),
        ]
    )
    sent = _collect(exchange)

    _skip_other_agents(exchange, "assistant")

    (change,) = _changes(sent)
    assert change["agentKey"] == "assistant.researcher"
    assert (
        change["messages"][-1]["content"][0]["toolResult"]["content"][0]["text"] == SKIPPED_RESULT
    )
    assert change["interruptState"] is None


def test_the_memory_never_goes_past_the_adapter():
    # ag-ui-strands echoes the state a run starts with, which a host would store.
    input_data = RunAgentInput(
        thread_id="t",
        run_id="r",
        state={
            MEMORY_STATE_KEY: [_memory("assistant", [_user("hi")])],
            "kaboo_workspace": {"a": 1},
        },
        messages=[],
        tools=[],
        context=[],
        forwarded_props={},
    )

    exchange, rest = take_memory(input_data)

    assert exchange.inbound["assistant"] == [_user("hi")]
    assert rest.state == {"kaboo_workspace": {"a": 1}}
