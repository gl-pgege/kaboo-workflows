"""Record the run's executing agent and where its delegates paused.

What each agent waits on (its interrupt state) and its messages are its memory, which the host owns and
the run seeds every agent from (see :class:`~kaboo_workflows._context.HistoryExchange`). Two things stay
in the state channel's ``kaboo_sessions``:

- ``approvals``: the approvals the run waits on, which the host matches the person's decisions against.
  They are read from the executing agent's interrupts, so this hook records that agent on the request's
  :class:`~kaboo_workflows._context.SessionExchange`.
- ``paused.delegates``: which delegate each paused call left waiting, by the id of the call that
  delegated to it, so a later run can resume the right one.

That is only sound because the AG-UI client is a server. Behind kaboo-runtime the state channel is
server-to-server, so its content is as trustworthy as the host's own database. A host exposing this
endpoint straight to a browser must disable the hook, because a client that can edit gate state can
approve its own interrupts.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

from strands.hooks import HookProvider, HookRegistry
from strands.hooks.events import BeforeInvocationEvent

from .._context import get_session_exchange

if sys.version_info >= (3, 12):
    from typing import override
else:
    from typing_extensions import override

logger = logging.getLogger(__name__)


def record_running_agent(agent: Any) -> None:
    """Record *agent* as the run's executing agent, whose approvals the run publishes."""
    exchange = get_session_exchange()
    if exchange is None:
        return
    exchange.agent = agent
    exchange.publishes_approvals = True


class SessionStateHook(HookProvider):
    """Records the executing agent on the request's :class:`~kaboo_workflows._context.SessionExchange`."""

    @override
    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeInvocationEvent, self._on_before_invocation)

    def _on_before_invocation(self, event: BeforeInvocationEvent) -> None:
        record_running_agent(event.agent)


def session_state_snapshot() -> dict[str, Any] | None:
    """The outgoing ``kaboo_sessions.paused``: where this run left delegates waiting.

    ``None`` when there is nothing to say; an empty mapping when the client's copy named delegates that
    no longer wait, so it is cleared rather than replayed.
    """
    exchange = get_session_exchange()
    if exchange is None:
        return None
    if exchange.delegates:
        return {"delegates": exchange.delegates}
    return {} if exchange.inbound.get("delegates") else None
