"""A conversation's sessions in the state channel: ``kaboo_sessions``.

What each agent remembers is its memory, which the host owns (``kaboo_memory``, see
:class:`~kaboo_workflows._context.HistoryExchange`). The sessions keep what the host
itself needs between runs, under one server-owned key the host keeps from the
browser, written back by each run as one ``STATE_DELTA``:

- ``paused.delegates``: which delegate each paused call left waiting, by call id.
- ``approvals``: the approvals the run waits on, which a host matches the
  person's decisions against.
"""

from __future__ import annotations

from typing import Any

from ag_ui.core import EventType, StateDeltaEvent
from strands.types.session import decode_bytes_values, encode_bytes_values

from .._context import get_session_exchange, get_state_channel
from ..hooks import session_state_snapshot
from . import _strands_bridge as bridge
from ._interrupts import approval_descriptors

SESSIONS_KEY = "kaboo_sessions"


def inbound_paused(state: Any) -> dict[str, Any]:
    """Where the last run left delegates waiting (``kaboo_sessions.paused``), or empty."""
    sessions = state.get(SESSIONS_KEY) if isinstance(state, dict) else None
    if not isinstance(sessions, dict):
        return {}
    paused = decode_bytes_values(sessions).get("paused")
    return paused if isinstance(paused, dict) else {}


def sessions_delta() -> StateDeltaEvent | None:
    """The run's sessions, as the ``STATE_DELTA`` that writes them back.

    ``None`` when the run neither holds nor carried anything to keep.
    """
    session = get_session_exchange()
    paused = session_state_snapshot()
    agent = session.agent if session is not None else None
    approvals = (
        approval_descriptors(bridge.pending_interrupts(agent).values()) if agent is not None else []
    )
    # A run that came in with sessions writes them back even when empty, so answered approvals are cleared
    # rather than replayed (ag-ui-strands echoes the state a run started with).
    channel = get_state_channel()
    carried = channel is not None and SESSIONS_KEY in channel.state
    if paused is None and not approvals and not carried:
        return None
    value: dict[str, Any] = {}
    if paused is not None:
        value["paused"] = paused
    if approvals:
        value["approvals"] = approvals
    return StateDeltaEvent(
        type=EventType.STATE_DELTA,
        # Bytes can't go on the wire: an event that fails to encode is dropped, and
        # the host would keep the previous run's sessions without a word.
        delta=[{"op": "add", "path": f"/{SESSIONS_KEY}", "value": encode_bytes_values(value)}],
    )
