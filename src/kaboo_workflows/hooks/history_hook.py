"""Per-agent conversation memory hook.

Seeds and captures an agent's ``messages`` around each invocation from the
request's :class:`~kaboo_workflows._context.HistoryExchange`, the memory the host
(kaboo-runtime) handed the run, rather than from a process-wide singleton. This
makes every agent uniformly:

- stateless on the server (nothing retained between requests),
- configurable (``memory: true|false`` per agent, ``group`` for sharing),
- leak-free (a shared sub-agent singleton is reset from the run's memory at the
  start of every invocation, so it can never carry another turn's or another
  conversation's messages).

Memory is compacted between runs by the agent's :class:`HistoryPolicy`, whose
limits come from ``memory:`` as shares of the model's context window. Once the
memory passes ``compact_at_tokens``, the copy it is replaced with when the run
finishes masks every finished call but the newest ``keep_recent_turns``, while
the run itself keeps the whole transcript. With a ``summarizer``, a masked copy
still over ``compact_to_tokens`` has its oldest calls summarised. The summary is
written while the run goes on: the agent returns to its caller at once, and the
run's write-back waits for the summary only for a bounded time
(:meth:`~kaboo_workflows._context.HistoryExchange.settle`), keeping the masked
copy if it is late or fails.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import sys
from dataclasses import dataclass
from typing import Any, cast

from ag_ui.core import TokenUsage
from strands import Agent
from strands.hooks import HookProvider, HookRegistry
from strands.hooks.events import AfterInvocationEvent, BeforeInvocationEvent, MessageAddedEvent
from strands.models import Model
from strands.types.content import Messages

if sys.version_info >= (3, 12):
    from typing import override
else:
    from typing_extensions import override

from .._context import get_history_exchange, get_run_id, get_thread_id
from ..tools.wrappers import delegate_tool_names
from ._transcript import (
    DEFAULT_MIN_CHARS,
    SEEDED_MESSAGES,
    estimate_tokens,
    mask_transcript,
    remembered_blocks,
    render_calls,
    split_for_summary,
    strip_cache_points,
    summary_pair,
)

logger = logging.getLogger(__name__)

SUMMARY_TIMEOUT_SECONDS = 60.0
"""How long the summarizer may take before the masked memory is kept instead."""

_SUMMARY_INSTRUCTIONS = (
    "You condense an agent's earlier work in a conversation into a summary the agent "
    "reads in place of that work on later turns. Keep every ID, name, decision, exact "
    "figure and open issue, writing IDs and figures exactly as they appear. Leave out "
    "greetings, repetition and reasoning that led nowhere. Reply with the summary alone."
)


def _record_usage(model: Model, result: Any) -> None:
    """Count the summarizer's tokens in the run's usage (the run's ``RUN_FINISHED.usage``)."""
    exchange = get_history_exchange()
    usage = getattr(getattr(result, "metrics", None), "accumulated_usage", None)
    if exchange is None or not isinstance(usage, dict):
        return
    config = model.get_config() if hasattr(model, "get_config") else {}
    model_id = config.get("model_id") if isinstance(config, dict) else None
    exchange.usage.append(
        TokenUsage(
            model=str(model_id) if model_id else None,
            input_tokens=usage.get("inputTokens") or 0,
            output_tokens=usage.get("outputTokens") or 0,
            total_tokens=usage.get("totalTokens") or 0,
            cached_input_tokens=usage.get("cacheReadInputTokens") or None,
            cache_write_input_tokens=usage.get("cacheWriteInputTokens") or None,
        )
    )


def interrupt_state_of(agent: Any) -> dict[str, Any] | None:
    """What the agent waits on (its pending interrupts), or ``None`` when nothing does."""
    state = getattr(agent, "_interrupt_state", None)
    if state is None or not (
        getattr(state, "activated", False) or getattr(state, "interrupts", None)
    ):
        return None
    try:
        return cast("dict[str, Any]", state.to_dict())
    except Exception:
        logger.exception("could not capture the agent's interrupt state")
        return None


def agent_state_of(agent: Any) -> dict[str, Any] | None:
    """The agent's own per-conversation bookkeeping (``agent.state``), or ``None`` when empty."""
    state = getattr(agent, "state", None)
    getter = getattr(state, "get", None)
    if getter is None:
        return None
    try:
        values = getter()
    except Exception:
        logger.exception("could not capture the agent's state")
        return None
    return dict(values) if values else None


@dataclass(frozen=True)
class HistoryPolicy:
    """How a :class:`HistoryHook` compacts an agent's memory between runs.

    Built from the agent's ``memory:`` and its model's context window; the
    default, for a model without one, keeps memory in full.

    Attributes:
        compact_at_tokens: Estimated tokens the memory may reach before it is
            compacted. ``None`` never compacts.
        compact_to_tokens: Estimated tokens a masked memory is summarised down
            to, with a ``summarizer``.
        keep_recent_turns: The newest calls, never masked or summarised.
        min_chars: Tool results shorter than this survive masking.
        keep_tools: Tools whose results survive masking. A delegate's always do.
        summarizer: The model that writes the summary. ``None`` only masks.
    """

    compact_at_tokens: int | None = None
    compact_to_tokens: int | None = None
    keep_recent_turns: int = 8
    min_chars: int = DEFAULT_MIN_CHARS
    keep_tools: frozenset[str] = frozenset()
    summarizer: Model | None = None


class HistoryHook(HookProvider):
    """Seeds an agent's memory from, and captures it back into, the request's
    :class:`~kaboo_workflows._context.HistoryExchange`.

    One instance is attached per agent, carrying that agent's memory ``key``
    (its shared bucket or stable dot-path) and whether memory is ``enabled``
    for it.
    """

    def __init__(self, key: str, *, enabled: bool, policy: HistoryPolicy | None = None) -> None:
        """Initialize the HistoryHook.

        Args:
            key: Memory bucket key for this agent. Agents that share a
                ``memory.group`` share a key (and therefore a memory).
            enabled: Whether this agent remembers across turns of the same
                conversation. When ``False`` the agent is reset to an empty
                transcript before every invocation and never persists.
            policy: How the memory is compacted between runs. Defaults to
                keeping it in full.
        """
        self._key = key
        self._enabled = enabled
        self._policy = policy or HistoryPolicy()

    @override
    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        """Register seed (before) and capture (after) invocation callbacks.

        The capture is asynchronous only for a policy that summarises, since
        only then does it call a model.
        """
        registry.add_callback(BeforeInvocationEvent, self._on_before)
        registry.add_callback(MessageAddedEvent, self._on_message)
        if self._policy.compact_at_tokens is not None and self._policy.summarizer is not None:
            registry.add_callback(AfterInvocationEvent, self._on_after_summarizing)
        else:
            registry.add_callback(AfterInvocationEvent, self._on_after)

    def _on_before(self, event: BeforeInvocationEvent) -> None:
        """Seed ``agent.messages`` for this invocation.

        With memory enabled, seed from the latest bucket state:
        ``outbound[key]`` (this run's captured transcript) if present, else
        ``inbound[key]`` (the memory the run was handed). This single rule
        covers a fresh run (seed from memory, discarding stale singleton
        content), a re-invoked agent (seed from its own captured output), and a
        grouped sibling (seed from the group's latest output). With memory
        disabled, reset to an empty transcript so the agent runs fresh. How
        many messages were seeded is left in the
        invocation state, where :class:`~kaboo_workflows.hooks.ContextHook`
        reads it to mark the end of the loaded memory as cacheable.

        ``BeforeInvocationEvent`` re-fires on every resume iteration, so if the
        agent is mid-interrupt we must not touch ``messages`` — seeding or
        wiping it would discard the in-flight tool state the resume depends on.
        """
        istate = getattr(event.agent, "_interrupt_state", None)
        if istate is not None and getattr(istate, "activated", False):
            logger.debug(
                "key=<%s>, thread=<%s>, run=<%s> | active interrupt; leaving messages intact",
                self._key,
                get_thread_id(),
                get_run_id(),
            )
            return

        exchange = get_history_exchange()
        if exchange is None:
            logger.debug(
                "key=<%s>, thread=<%s>, run=<%s> | no history exchange; hook is a no-op",
                self._key,
                get_thread_id(),
                get_run_id(),
            )
            return

        if not self._enabled:
            event.agent.messages = []
            logger.debug(
                "key=<%s>, thread=<%s>, run=<%s> | history disabled; reset to empty",
                self._key,
                get_thread_id(),
                get_run_id(),
            )
            return

        source = "outbound"
        seed = exchange.outbound.get(self._key)
        if seed is None:
            source = "inbound"
            seed = exchange.inbound.get(self._key)
        event.agent.messages = (
            cast("Messages", copy.deepcopy(strip_cache_points(seed))) if seed else []
        )
        if event.agent.messages:
            event.invocation_state[SEEDED_MESSAGES] = len(event.agent.messages)
        logger.debug(
            "key=<%s>, thread=<%s>, run=<%s>, source=<%s>, seeded_messages=<%d> | seeded history",
            self._key,
            get_thread_id(),
            get_run_id(),
            source if seed else "empty",
            len(event.agent.messages),
        )

    def _on_message(self, event: MessageAddedEvent) -> None:
        """Send the runtime each message as the agent adds it, so nothing before a stop or crash is lost."""
        if not self._enabled:
            return
        exchange = get_history_exchange()
        if exchange is None:
            return
        messages = strip_cache_points(cast("list[dict[str, Any]]", list(event.agent.messages)))
        exchange.outbound[self._key] = messages
        exchange.sync(self._key, messages)

    def _on_after(self, event: AfterInvocationEvent) -> None:
        """Capture ``agent.messages`` back into the outbound buffer and the runtime's memory.

        Also sends what the agent waits on (its interrupt state) and its own bookkeeping
        (``agent.state``), so the next run, in any process, starts exactly where this one left off.
        Once the memory passes the policy's ``compact_at_tokens``, records the masked copy it is
        replaced with when the run finishes; under it, the memory stays as it is. Cache points never
        persist. No-op when memory is disabled.
        """
        if not self._enabled:
            return
        exchange = get_history_exchange()
        if exchange is None:
            return
        captured: list[Any] = list(event.agent.messages)
        exchange.outbound[self._key] = strip_cache_points(captured)
        exchange.sync(
            self._key,
            exchange.outbound[self._key],
            interrupt_state=interrupt_state_of(event.agent),
            agent_state=agent_state_of(event.agent),
        )
        compact_at = self._policy.compact_at_tokens
        compacting = (
            compact_at is not None and estimate_tokens(exchange.outbound[self._key]) > compact_at
        )
        if compacting:
            exchange.persisted[self._key] = self._mask(exchange.outbound[self._key], event.agent)
        else:
            exchange.persisted.pop(self._key, None)
        logger.debug(
            "key=<%s>, thread=<%s>, run=<%s>, captured_messages=<%d>, compacting=<%s> | captured memory",
            self._key,
            get_thread_id(),
            get_run_id(),
            len(exchange.outbound[self._key]),
            compacting,
        )

    async def _on_after_summarizing(self, event: AfterInvocationEvent) -> None:
        """Capture, then start summarising a masked copy still over ``compact_to_tokens`` without waiting.

        Async only so it runs on the event loop the summary task is created on.
        """
        self._on_after(event)
        exchange = get_history_exchange()
        if not self._enabled or exchange is None or self._key not in exchange.persisted:
            return
        memory = exchange.persisted[self._key]
        if self._over_budget(memory):
            exchange.summarize_later(self._key, asyncio.create_task(self._summarize(memory)))

    def _over_budget(self, memory: list[Any]) -> bool:
        budget = self._policy.compact_to_tokens
        return (
            budget is not None
            and self._policy.summarizer is not None
            and estimate_tokens(memory) > budget
        )

    async def _summarize(self, memory: list[Any]) -> list[Any]:
        """Fold the oldest calls of ``memory`` into one summary pair, if it is over ``compact_to_tokens``.

        The newest calls that fit ``compact_to_tokens`` are kept, never fewer
        than ``keep_recent_turns``. Any failure, or a summarizer slower than
        :data:`SUMMARY_TIMEOUT_SECONDS`, keeps ``memory`` as it is.
        """
        budget = self._policy.compact_to_tokens
        summarizer = self._policy.summarizer
        if budget is None or summarizer is None or not self._over_budget(memory):
            return memory
        older, newer = split_for_summary(
            memory, budget, keep_at_least=self._policy.keep_recent_turns
        )
        if not older:
            return memory
        try:
            result = await asyncio.wait_for(
                Agent(
                    model=summarizer,
                    name="history_summarizer",
                    system_prompt=_SUMMARY_INSTRUCTIONS,
                    callback_handler=None,
                ).invoke_async(f"The earlier work to summarise:\n\n{render_calls(older)}"),
                timeout=SUMMARY_TIMEOUT_SECONDS,
            )
            summary = str(result).strip()
            _record_usage(summarizer, result)
        except Exception:
            logger.warning(
                "key=<%s>, thread=<%s>, run=<%s> | summarising earlier calls failed; "
                "writing back the masked memory",
                self._key,
                get_thread_id(),
                get_run_id(),
                exc_info=True,
            )
            return memory
        if not summary:
            logger.warning(
                "key=<%s>, thread=<%s>, run=<%s> | summary came back empty; "
                "writing back the masked memory",
                self._key,
                get_thread_id(),
                get_run_id(),
            )
            return memory
        logger.info(
            "key=<%s>, summarised_calls=<%d>, kept_calls=<%d> | summarised a masked memory",
            self._key,
            len(older),
            len(newer),
        )
        return [
            *summary_pair(summary, remembered_blocks(older)),
            *(message for call in newer for message in call),
        ]

    def _mask(self, messages: list[Any], agent: Any) -> list[Any]:
        registry = agent.tool_registry
        return mask_transcript(
            messages,
            min_chars=self._policy.min_chars,
            kept=self._policy.keep_tools | delegate_tool_names(agent),
            tools={*registry.registry, *registry.dynamic_tools},
            keep_recent=self._policy.keep_recent_turns,
        )
