"""Schema validation contracts — good config validates, bad config raises typed errors.

Asserts on the error *type* (and the offending identifier), never on message prose.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kaboo_workflows.config.loaders import load_config
from kaboo_workflows.config.schema import AppConfig, MCPClientDef, OrchestrationDef
from kaboo_workflows.exceptions import SchemaValidationError
from tests.factories import agent_def, app_config

# ── AppConfig cross-field validators ───────────────────────────────────────


def test_valid_minimal_config_validates():
    config = app_config()
    assert config.entry == "a"


def test_entry_referencing_unknown_node_raises():
    with pytest.raises(ValidationError, match="ghost"):
        AppConfig(agents={"a": agent_def()}, entry="ghost")


def test_name_collision_across_agents_and_orchestrations_raises():
    from tests.factories import delegate_orchestration

    with pytest.raises(ValidationError, match="dupe"):
        AppConfig(
            agents={"dupe": agent_def(), "helper": agent_def()},
            orchestrations={"dupe": delegate_orchestration("helper", {"helper": "d"})},
            entry="dupe",
        )


# ── MCPClientDef connection-mode validator ─────────────────────────────────


def test_mcp_client_requires_exactly_one_connection_mode_none_set():
    with pytest.raises(ValidationError):
        MCPClientDef()


def test_mcp_client_rejects_multiple_connection_modes():
    with pytest.raises(ValidationError):
        MCPClientDef(server="s", url="http://x")


def test_mcp_client_accepts_single_connection_mode():
    assert MCPClientDef(server="s").server == "s"


# ── Orchestration discriminated union ──────────────────────────────────────


@pytest.mark.parametrize(
    ("mode", "extra"),
    [
        ("delegate", {"entry_name": "a", "connections": [{"agent": "b", "description": "d"}]}),
        ("swarm", {"entry_name": "a", "agents": ["a", "b"]}),
        ("graph", {"entry_name": "a", "edges": [{"from": "a", "to": "b"}]}),
    ],
)
def test_orchestration_union_dispatches_on_mode(mode, extra):
    from pydantic import TypeAdapter

    orch = TypeAdapter(OrchestrationDef).validate_python({"mode": mode, **extra})
    assert orch.mode == mode


def test_orchestration_unknown_mode_raises():
    from pydantic import TypeAdapter

    with pytest.raises(ValidationError):
        TypeAdapter(OrchestrationDef).validate_python({"mode": "quantum", "entry_name": "a"})


def test_graph_edge_accepts_from_to_aliases():
    from kaboo_workflows.config.schema import GraphEdgeDef

    edge = GraphEdgeDef(**{"from": "a", "to": "b"})
    assert (edge.from_agent, edge.to_agent) == ("a", "b")


# ── MemoryDef: shares of the model's context window ────────────────────────


def test_memory_defaults():
    from kaboo_workflows.config.schema import MemoryDef

    memory = MemoryDef()

    assert memory.model_dump() == {
        "enabled": True,
        "group": None,
        "compact_at": 0.7,
        "compact_to": 0.5,
        "keep_recent_turns": 8,
        "in_turn_clear_at": 0.85,
        "summarize_model": None,
        "keep_tools": [],
        "min_chars": 1500,
    }


@pytest.mark.parametrize(
    ("memory", "field"),
    [
        pytest.param({"compact_at": 0}, "compact_at", id="compact_at-zero"),
        pytest.param({"compact_at": 1.2}, "compact_at", id="compact_at-over-one"),
        pytest.param({"compact_to": 0}, "compact_to", id="compact_to-zero"),
        pytest.param({"compact_to": 0.7}, "compact_to", id="compact_to-equal"),
        pytest.param({"compact_at": 0.4, "compact_to": 0.5}, "compact_to", id="compact_to-above"),
        pytest.param({"in_turn_clear_at": 0}, "in_turn_clear_at", id="in_turn-zero"),
        pytest.param({"in_turn_clear_at": 1.01}, "in_turn_clear_at", id="in_turn-over-one"),
        pytest.param({"keep_recent_turns": 0}, "keep_recent_turns", id="keep_recent-zero"),
        pytest.param({"min_chars": -1}, "min_chars", id="min_chars-negative"),
        pytest.param({"keep": "masked"}, "keep", id="unknown-field"),
    ],
)
def test_memory_rejects_out_of_range_shares(memory, field):
    from kaboo_workflows.config.schema import MemoryDef

    with pytest.raises(ValidationError, match=field):
        MemoryDef(**memory)


def test_memory_accepts_whole_window_shares():
    from kaboo_workflows.config.schema import MemoryDef

    memory = MemoryDef(compact_at=1, compact_to=0.9, in_turn_clear_at=1, keep_recent_turns=1)

    assert (memory.compact_at, memory.in_turn_clear_at) == (1, 1)


@pytest.mark.parametrize(
    ("value", "enabled"), [(True, True), (False, False)], ids=["true", "false"]
)
def test_memory_shorthand(value, enabled):
    memory = agent_def(memory=value).memory

    assert memory is not None and not isinstance(memory, bool)
    assert memory.enabled is enabled


def test_context_window_must_be_positive():
    from kaboo_workflows.config.schema import ModelDef

    with pytest.raises(ValidationError, match="context_window"):
        ModelDef(provider="bedrock", model_id="m", context_window=0)


# ── history: and context: removed, and a config still setting them fails ───


@pytest.mark.parametrize(
    ("body", "where", "says"),
    [
        ("agents: {a: {}}\nentry: a\nhistory: true", "", "history: was replaced in 0.39"),
        (
            "agents:\n  a:\n    history: {keep: masked}\nentry: a",
            "agents -> a",
            "history: was replaced in 0.39",
        ),
        (
            "agents:\n  a:\n    context: {clear_tool_results: {trigger: 5000}}\nentry: a",
            "agents -> a",
            "context: was removed in 0.39",
        ),
    ],
    ids=["global-history", "agent-history", "agent-context"],
)
def test_old_memory_keys_fail_naming_the_replacement(body, where, says):
    with pytest.raises(SchemaValidationError) as exc:
        load_config(body)
    message = str(exc.value)
    assert f"'{where}'" in message
    assert says in message
    assert "memory" in message
    assert "docs/upgrading.md#039" in message


# ── ModelDef: a bedrock model's client_config ──────────────────────────────


def test_bedrock_client_config_accepts_timeouts_and_retries():
    from kaboo_workflows.config.schema import ModelDef

    model = ModelDef(
        provider="bedrock",
        model_id="m",
        params={
            "client_config": {
                "read_timeout": 300,
                "connect_timeout": 5,
                "retries": {"max_attempts": 4, "mode": "adaptive"},
            }
        },
    )

    assert model.params["client_config"]["retries"] == {"max_attempts": 4, "mode": "adaptive"}


@pytest.mark.parametrize(
    "client_config",
    [
        {"max_pool_connections": 10},
        {"retries": {"total_max_attempts": 3}},
        {"retries": {"mode": "eventually"}},
        {"read_timeout": 0},
    ],
)
def test_bedrock_client_config_rejects_unknown_keys_and_bad_values(client_config):
    from kaboo_workflows.config.schema import ModelDef

    with pytest.raises(ValidationError, match="client_config"):
        ModelDef(provider="bedrock", model_id="m", params={"client_config": client_config})


def test_bad_bedrock_client_config_in_yaml_is_a_schema_validation_error():
    from tests.factories import yaml_config

    yaml_text = yaml_config(
        """
        models:
          fast:
            provider: bedrock
            model_id: m
            params:
              client_config: {read_timeot: 30}
        agents:
          a: {model: fast}
        entry: a
        """
    )
    with pytest.raises(SchemaValidationError, match="read_timeot"):
        load_config(yaml_text)


# ── load_config surfaces schema failures as the typed subclass ─────────────


def test_load_config_wraps_schema_failure_as_schema_validation_error():
    # 'agents' must be a mapping; a list is a schema violation.
    with pytest.raises(SchemaValidationError):
        load_config("agents: [not, a, mapping]\nentry: a")


# ── session_manager: removed, and a config still setting it fails ──────────

_SESSION_MANAGER = "session_manager: {provider: file}"


@pytest.mark.parametrize(
    ("body", "where"),
    [
        (f"agents: {{a: {{}}}}\nentry: a\n{_SESSION_MANAGER}", ""),
        (f"agents:\n  a:\n    {_SESSION_MANAGER}\nentry: a", "agents -> a"),
        (
            "agents: {a: {}, b: {}}\n"
            "orchestrations:\n"
            "  o:\n"
            "    mode: delegate\n"
            "    entry_name: a\n"
            "    connections: [{agent: b, description: d}]\n"
            f"    {_SESSION_MANAGER}\n"
            "entry: o",
            "orchestrations -> o -> delegate",
        ),
        (
            "agents: {a: {}, b: {}}\n"
            "orchestrations:\n"
            "  o:\n"
            "    mode: swarm\n"
            "    entry_name: a\n"
            "    agents: [a, b]\n"
            f"    {_SESSION_MANAGER}\n"
            "entry: o",
            "orchestrations -> o -> swarm",
        ),
        (
            "agents: {a: {}, b: {}}\n"
            "orchestrations:\n"
            "  o:\n"
            "    mode: graph\n"
            "    entry_name: a\n"
            "    edges: [{from: a, to: b}]\n"
            f"    {_SESSION_MANAGER}\n"
            "entry: o",
            "orchestrations -> o -> graph",
        ),
    ],
    ids=["global", "agent", "delegate", "swarm", "graph"],
)
def test_session_manager_at_any_level_fails_naming_the_replacement(body, where):
    with pytest.raises(SchemaValidationError) as exc:
        load_config(body)
    message = str(exc.value)
    assert f"'{where}'" in message
    assert "session_manager was removed in 0.39" in message
    assert "kaboo-runtime" in message
    assert "docs/upgrading.md#039" in message


def test_session_manager_set_to_null_fails_too():
    with pytest.raises(ValidationError, match="session_manager was removed"):
        agent_def(session_manager=None)
