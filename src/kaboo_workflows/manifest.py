"""Build session manifests from resolved runtime objects.

A :class:`~kaboo_workflows.types.SessionManifest` describes the wired session
topology and model/provider info.  It is constructed from runtime
``strands.Agent``, ``Swarm`` and ``Graph`` instances at invocation time and
serialised into the SESSION_START event payload.

Both public functions in this module are pure: no I/O, no network calls, no
mutation of inputs.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING

from strands import Agent
from strands.multiagent import Swarm
from strands.multiagent.graph import Graph

from .types import (
    AgentDescriptor,
    EdgeRef,
    EntryDescriptor,
    ModelDescriptor,
    NodeRef,
    OrchestrationDescriptor,
    SessionManifest,
)

if TYPE_CHECKING:
    from .types import Node


logger = logging.getLogger(__name__)


# ── Agent descriptor ─────────────────────────────────────────────────────────


def _model_descriptor(agent: Agent) -> ModelDescriptor:
    """Extract a :class:`ModelDescriptor` from an agent's model."""
    config = agent.model.get_config()
    if isinstance(config, dict):
        model_id = config.get("model_id")
    else:
        model_id = getattr(config, "model_id", None)
    return ModelDescriptor(
        model_id=model_id,
        provider=f"{type(agent.model).__module__}.{type(agent.model).__qualname__}",
    )


def _agent_descriptor(name: str, agent: Agent) -> AgentDescriptor:
    """Build an :class:`AgentDescriptor` for a single resolved agent."""
    return AgentDescriptor(
        name=name,
        description=agent.description,
        model=_model_descriptor(agent),
    )


# ── Orchestration descriptor ─────────────────────────────────────────────────


def _swarm_topology(swarm: Swarm) -> tuple[list[NodeRef], None, str | None]:
    """Extract (nodes, edges, entry_node_id) from a Swarm.

    Swarm handoffs are dynamic, so ``edges`` is always ``None``.
    """
    nodes = [NodeRef(id=node.node_id, kind="agent") for node in swarm.nodes.values()]

    entry_id: str | None = None
    if swarm.entry_point is not None:
        for node in swarm.nodes.values():
            if node.executor is swarm.entry_point:
                entry_id = node.node_id
                break
    elif swarm.nodes:
        entry_id = next(iter(swarm.nodes.values())).node_id

    return nodes, None, entry_id


def _graph_topology(graph: Graph) -> tuple[list[NodeRef], list[EdgeRef], str | None]:
    """Extract (nodes, edges, entry_node_id) from a Graph."""
    nodes = [
        NodeRef(
            id=node.node_id,
            kind="agent" if isinstance(node.executor, Agent) else "orchestration",
        )
        for node in graph.nodes.values()
    ]
    edges = [
        EdgeRef(from_id=edge.from_node.node_id, to_id=edge.to_node.node_id) for edge in graph.edges
    ]

    entry_points = list(graph.entry_points)
    if len(entry_points) == 1:
        entry_id: str | None = entry_points[0].node_id
    elif len(entry_points) > 1:
        entry_id = ",".join(node.node_id for node in entry_points)
    else:
        entry_id = None

    return nodes, edges, entry_id


def _orchestration_descriptor(name: str, orch: Node) -> OrchestrationDescriptor:
    """Build an :class:`OrchestrationDescriptor` for a single orchestration.

    Dispatches by runtime type:

    * :class:`strands.Agent` (delegate) → ``kind="delegate"``, empty topology
    * :class:`strands.multiagent.Swarm` → ``kind="swarm"``, swarm topology
    * :class:`strands.multiagent.graph.Graph` → ``kind="graph"``, graph topology
    * any other type → ``kind="unknown"``, empty topology
    """
    if isinstance(orch, Agent):
        return OrchestrationDescriptor(name=name, kind="delegate")

    if isinstance(orch, Swarm):
        nodes, edges, entry_id = _swarm_topology(orch)
        return OrchestrationDescriptor(
            name=name,
            kind="swarm",
            nodes=nodes,
            edges=edges,
            entry_node_id=entry_id,
        )

    if isinstance(orch, Graph):
        nodes, edges, entry_id = _graph_topology(orch)
        return OrchestrationDescriptor(
            name=name,
            kind="graph",
            nodes=nodes,
            edges=edges,
            entry_node_id=entry_id,
        )

    return OrchestrationDescriptor(name=name, kind="unknown")


# ── Entry resolution ─────────────────────────────────────────────────────────


def _resolve_entry(
    entry: Node,
    agents: Mapping[str, Agent],
    orchestrators: Mapping[str, Node],
) -> EntryDescriptor:
    """Reverse-lookup *entry* in *agents* then *orchestrators* by object identity.

    Raises:
        ValueError: If *entry* is not found in either dict.
    """
    for name, agent in agents.items():
        if agent is entry:
            return EntryDescriptor(name=name, kind="agent")
    for name, orch in orchestrators.items():
        if orch is entry:
            return EntryDescriptor(name=name, kind="orchestration")
    raise ValueError(
        f"entry_type=<{type(entry).__name__}> | entry node not found in agents or orchestrators"
    )


# ── Public API ───────────────────────────────────────────────────────────────


def build_manifest(
    agents: Mapping[str, Agent],
    orchestrators: Mapping[str, Node],
    entry: Node,
) -> SessionManifest:
    """Build a :class:`SessionManifest` from resolved runtime objects.

    Pure function: no I/O, no network calls, no mutation of inputs.

    Delegate orchestrations are built as a new :class:`strands.Agent` forked
    from an entry agent's blueprint.  Because the delegate agent reports token
    usage under the orchestration name, it is included in ``manifest.agents``
    (in addition to the orchestration entry) so consumers can trace any token
    event back to a model descriptor.  Swarm and Graph orchestrations do not
    report token usage directly and are therefore not duplicated.

    Args:
        agents: Resolved agents keyed by name.
        orchestrators: Resolved orchestrations keyed by name.
        entry: The entry point node (must be one of the values in *agents* or
            *orchestrators* by object identity).

    Returns:
        A complete :class:`SessionManifest` with all fields populated.

    Raises:
        ValueError: If *entry* cannot be resolved by object identity.
    """
    agent_descriptors = [_agent_descriptor(name, agent) for name, agent in agents.items()]

    # Delegate orchestrations are Agents themselves — they report token usage
    # under the orchestration name, so include them in agents so consumers can
    # look up the model for any incoming token event by name.
    for name, orch in orchestrators.items():
        if isinstance(orch, Agent):
            agent_descriptors.append(_agent_descriptor(name, orch))

    return SessionManifest(
        agents=agent_descriptors,
        orchestrations=[
            _orchestration_descriptor(name, orch) for name, orch in orchestrators.items()
        ],
        entry=_resolve_entry(entry, agents, orchestrators),
    )
