"""SessionStateHook and ``kaboo_sessions``: the approvals waiting and where delegates paused.

What each agent waits on and its messages are its memory (see ``test_memory_exchange``); the sessions
keep only what the host needs between runs.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast

import pytest
from strands.interrupt import Interrupt, _InterruptState

from kaboo_workflows._context import (
    SessionExchange,
    StateChannel,
    set_session_exchange,
    set_state_channel,
)
from kaboo_workflows.adapters._sessions import SESSIONS_KEY, inbound_paused, sessions_delta
from kaboo_workflows.hooks import SessionStateHook, record_running_agent, session_state_snapshot


@pytest.fixture(autouse=True)
def _isolate() -> Iterator[None]:
    set_session_exchange(None)
    set_state_channel(None)
    yield
    set_session_exchange(None)
    set_state_channel(None)


def _agent() -> SimpleNamespace:
    return SimpleNamespace(_interrupt_state=_InterruptState())


def _written_back() -> dict[str, Any] | None:
    delta = sessions_delta()
    if delta is None:
        return None
    [operation] = delta.model_dump(by_alias=True)["delta"]
    assert (operation["op"], operation["path"]) == ("add", f"/{SESSIONS_KEY}")
    return operation["value"]


def test_records_the_running_agent_and_publishes_its_approvals():
    exchange = SessionExchange()
    set_session_exchange(exchange)
    agent = _agent()

    SessionStateHook()._on_before_invocation(cast("Any", SimpleNamespace(agent=agent)))

    assert exchange.agent is agent
    assert exchange.publishes_approvals is True


def test_recording_without_an_exchange_is_a_no_op():
    record_running_agent(_agent())


def test_the_run_writes_back_the_approvals_it_waits_on():
    set_session_exchange(SessionExchange())
    agent = _agent()
    record_running_agent(agent)
    agent._interrupt_state.interrupts["int-3"] = Interrupt(
        id="int-3", name="approval", reason={"type": "approval", "tool_name": "submit_report"}
    )
    agent._interrupt_state.activate()

    sessions = _written_back()

    assert sessions is not None
    assert [a["interruptId"] for a in sessions["approvals"]] == ["int-3"]
    # What the agent waits on is its memory, not the sessions.
    assert "interrupt_state" not in sessions.get("paused", {})


def test_the_run_writes_back_where_delegates_paused():
    exchange = SessionExchange()
    exchange.delegates["call-9"] = {"messages": [], "interrupt_state": {"activated": True}}
    set_session_exchange(exchange)

    assert session_state_snapshot() == {
        "delegates": {"call-9": {"messages": [], "interrupt_state": {"activated": True}}}
    }
    assert _written_back() == {"paused": {"delegates": exchange.delegates}}


def test_delegates_that_no_longer_wait_are_cleared_rather_than_replayed():
    set_session_exchange(SessionExchange(inbound={"delegates": {"call-9": {}}}))
    assert session_state_snapshot() == {}


def test_a_run_that_came_in_with_sessions_writes_them_back_even_when_empty():
    # ag-ui-strands echoes the state a run started with; answered approvals must be cleared, not replayed.
    set_session_exchange(SessionExchange())
    set_state_channel(
        StateChannel(
            state={SESSIONS_KEY: {"approvals": [{"interruptId": "old"}]}},
            effects=[],
            emit=lambda _delta: None,
        )
    )
    record_running_agent(_agent())

    assert _written_back() == {}


def test_nothing_is_written_when_the_run_holds_and_carried_nothing():
    set_session_exchange(SessionExchange())
    record_running_agent(_agent())
    assert _written_back() is None


@pytest.mark.parametrize(
    "state",
    [
        None,
        {},
        {SESSIONS_KEY: "junk"},
        {SESSIONS_KEY: {"paused": "junk"}},
        {SESSIONS_KEY: {"paused": {"delegates": {}}}},
    ],
)
def test_reads_where_delegates_paused_defensively(state: Any):
    paused = inbound_paused(state)
    assert isinstance(paused, dict)
