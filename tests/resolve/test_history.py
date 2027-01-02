"""Memory config resolution and wiring — keys, enablement, limits and chat-owner skip.

Covers the path from YAML-shaped ``AppConfig`` to the per-agent
``(key, enabled)`` map, the compaction limits computed from each model's
context window, and the chat-owner that must never receive a ``HistoryHook``,
then proves the wiring skip behaviourally on real agents.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from strands import Agent
from strands.hooks.events import BeforeInvocationEvent
from strands.types.content import Message

from kaboo_workflows._context import HistoryExchange, set_history_exchange
from kaboo_workflows.config.resolvers.agents import build_agent_from_def, get_agent_hook_providers
from kaboo_workflows.config.resolvers.config import (
    _resolve_chat_owner,
    _resolve_history,
    _resolve_history_policies,
)
from kaboo_workflows.config.resolvers.models import resolve_model
from kaboo_workflows.config.schema import ModelDef
from kaboo_workflows.exceptions import ConfigurationError
from kaboo_workflows.hooks import ContextHook, HistoryPolicy
from kaboo_workflows.wire import make_event_queue
from tests.factories import agent_def, app_config, delegate_orchestration
from tests.fakes import FakeModel


def _msg(text: str) -> Message:
    return {"role": "user", "content": [{"text": text}]}


def _windowed(window: int | None = 200_000) -> dict[str, Any]:
    """An inline model with a context window (or none)."""
    return {"provider": "bedrock", "model_id": "m", "context_window": window}


# ── _resolve_history ─────────────────────────────────────────────────────────


def test_memory_defaults_to_enabled() -> None:
    cfg = app_config(agents={"a": agent_def(), "b": agent_def()}, entry="a")

    resolved = _resolve_history(cfg)

    assert resolved["a"] == ("a", True)
    assert resolved["b"] == ("b", True)


def test_global_memory_false_disables_all() -> None:
    cfg = app_config(agents={"a": agent_def(), "b": agent_def()}, entry="a", memory=False)

    resolved = _resolve_history(cfg)

    assert resolved["a"][1] is False
    assert resolved["b"][1] is False


def test_per_agent_override_beats_global_default() -> None:
    cfg = app_config(
        agents={"a": agent_def(), "b": agent_def(memory=True), "c": agent_def(memory=False)},
        entry="a",
        memory=False,
    )

    resolved = _resolve_history(cfg)

    assert resolved["a"][1] is False
    assert resolved["b"][1] is True
    assert resolved["c"][1] is False


def test_memory_group_shares_one_key() -> None:
    cfg = app_config(
        agents={
            "researcher": agent_def(memory={"enabled": True, "group": "team"}),
            "fact_checker": agent_def(memory={"enabled": True, "group": "team"}),
        },
        entry="researcher",
    )

    resolved = _resolve_history(cfg)

    assert resolved["researcher"][0] == "team"
    assert resolved["fact_checker"][0] == "team"


def test_delegate_orchestration_remembers_as_its_entry_agent() -> None:
    cfg = app_config(
        agents={
            "coordinator": agent_def(),
            "sql_analyst": agent_def(memory={"group": "sql"}),
            "runner": agent_def(),
        },
        orchestrations={
            "analyze_sql": delegate_orchestration("sql_analyst", {"runner": "runs SQL"}),
            "team": delegate_orchestration("coordinator", {"analyze_sql": "answers with SQL"}),
        },
        entry="team",
    )

    resolved = _resolve_history(cfg)

    assert resolved["analyze_sql"] == resolved["sql_analyst"] == ("sql", True)


# ── _resolve_history_policies: limits from the context window ────────────────


def test_memory_limits_are_shares_of_the_models_context_window() -> None:
    tuned = {
        "compact_at": 0.6,
        "compact_to": 0.4,
        "keep_recent_turns": 3,
        "min_chars": 400,
        "keep_tools": ["github___search"],
    }
    cfg = app_config(
        agents={
            "plain": agent_def(model=_windowed()),
            "tuned": agent_def(model=_windowed(100_000), memory=tuned),
        },
        orchestrations={"team": delegate_orchestration("tuned", {"plain": "helps"})},
        entry="plain",
    )

    policies = _resolve_history_policies(cfg, {})

    assert policies["plain"] == HistoryPolicy(
        compact_at_tokens=140_000, compact_to_tokens=100_000, keep_recent_turns=8
    )
    assert policies["tuned"] == HistoryPolicy(
        compact_at_tokens=60_000,
        compact_to_tokens=40_000,
        keep_recent_turns=3,
        min_chars=400,
        keep_tools=frozenset({"github___search"}),
    )
    assert policies["team"] == policies["tuned"]


def test_a_named_models_window_is_read_from_its_definition() -> None:
    deep = resolve_model(ModelDef(provider="bedrock", model_id="m", context_window=10_000))
    cfg = app_config(
        agents={"a": agent_def(model="deep")},
        models={"deep": ModelDef(provider="bedrock", model_id="m", context_window=10_000)},
        entry="a",
    )

    policies = _resolve_history_policies(cfg, {"deep": deep})

    assert (policies["a"].compact_at_tokens, policies["a"].compact_to_tokens) == (7_000, 5_000)


def test_without_a_context_window_memory_is_never_compacted() -> None:
    cfg = app_config(
        agents={"bare": agent_def(), "inline": agent_def(model=_windowed(None))}, entry="bare"
    )

    assert _resolve_history_policies(cfg, {}) == {}


def test_a_summarizing_memory_is_given_its_model() -> None:
    summarizer = FakeModel()
    cfg = app_config(
        agents={"a": agent_def(model=_windowed(), memory={"summarize_model": "cheap"})},
        entry="a",
    )

    policies = _resolve_history_policies(cfg, {"cheap": summarizer})

    assert policies["a"].compact_to_tokens == 100_000
    assert policies["a"].summarizer is summarizer


def test_a_summarize_model_the_session_lacks_raises() -> None:
    cfg = app_config(
        agents={"a": agent_def(model=_windowed(), memory={"summarize_model": "cheap"})},
        entry="a",
    )

    with pytest.raises(ConfigurationError, match="cheap"):
        _resolve_history_policies(cfg, {})


# ── in-turn clearing: ContextHook's trigger from the window ──────────────────


def _context_hook(agent: Agent) -> ContextHook:
    return next(h for h in get_agent_hook_providers(agent) if isinstance(h, ContextHook))


def test_in_turn_clearing_is_a_share_of_the_window() -> None:
    memory = {"in_turn_clear_at": 0.5, "min_chars": 300, "keep_tools": ["notes"]}
    agent = build_agent_from_def(
        name="a",
        agent_def=agent_def(model=_windowed(100_000), memory=memory),
        models={},
        mcp_clients={},
    )

    hook = _context_hook(agent)
    assert (hook._clear_trigger, hook._keep_last, hook._min_chars) == (50_000, 3, 300)
    assert hook._keep_tools == frozenset({"notes"})


def test_in_turn_clearing_uses_the_default_share_without_a_memory_block() -> None:
    agent = build_agent_from_def(
        name="a", agent_def=agent_def(model=_windowed(100_000)), models={}, mcp_clients={}
    )

    assert _context_hook(agent)._clear_trigger == 85_000


def test_without_a_context_window_nothing_is_cleared_in_turn() -> None:
    agent = build_agent_from_def(
        name="a", agent_def=agent_def(model=_windowed(None)), models={}, mcp_clients={}
    )

    assert _context_hook(agent)._clear_trigger is None


# ── _resolve_chat_owner ──────────────────────────────────────────────────────


def test_chat_owner_is_delegate_entry_blueprint() -> None:
    cfg = app_config(
        agents={"coordinator": agent_def(), "worker": agent_def()},
        orchestrations={"pipeline": delegate_orchestration("coordinator", {"worker": "do work"})},
        entry="pipeline",
    )

    assert _resolve_chat_owner(cfg) == "coordinator"


def test_chat_owner_is_none_for_plain_agent_entry() -> None:
    cfg = app_config(agents={"a": agent_def()}, entry="a")

    assert _resolve_chat_owner(cfg) is None


# ── wiring: chat owner is skipped, others get a HistoryHook ───────────────────


@pytest.fixture(autouse=True)
def _isolate_exchange() -> Iterator[None]:
    set_history_exchange(None)
    yield
    set_history_exchange(None)


def test_chat_owner_gets_no_history_hook_but_others_do() -> None:
    coordinator = Agent(model=FakeModel(), name="coordinator")
    worker = Agent(model=FakeModel(), name="worker")
    agents = {"coordinator": coordinator, "worker": worker}

    make_event_queue(
        agents,
        history={"coordinator": ("coordinator", True), "worker": ("worker", True)},
        entry_name="pipeline",
        chat_owner="coordinator",
    )

    set_history_exchange(
        HistoryExchange(inbound={"coordinator": [_msg("c")], "worker": [_msg("w")]})
    )
    for ag in agents.values():
        ag.messages = [_msg("stale")]
        ag.hooks.invoke_callbacks(BeforeInvocationEvent(agent=ag))

    # Chat owner: no HistoryHook, so its transcript (the chat) is left untouched.
    assert coordinator.messages == [_msg("stale")]
    # Sub-agent: HistoryHook seeded it from the client-supplied bucket.
    assert worker.messages == [_msg("w")]
