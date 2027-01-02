"""The entry agent's memory: seeding it for a run, taking the run's new input in, and reporting changes.

The host (kaboo-runtime) owns every agent's memory and hands it to the run in ``state.kaboo_memory``; the
run sends each change back as a ``kaboo.memory`` event (see :class:`~kaboo_workflows._context.HistoryExchange`).
The entry agent never rebuilds its history from the client's transcript, which carries only what the chat
shows: it is built fresh every run from its memory, and only the input no agent has accounted for
(the person's message, background results, answers to its questions) is taken in.

A new message while an approval or question is still open skips it here, on the server: each open call
is closed with a result saying so (answers the person already gave are kept), the agent's interrupt state
is cleared, and the run goes on with the message, as one model turn.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from collections.abc import Callable
from typing import Any

from ag_ui.core import CustomEvent, RunAgentInput, TextInputContent, ToolCallResultEvent
from ag_ui.core import EventType as AGUIEventType
from strands.interrupt import _InterruptState

from .._context import HistoryExchange
from ..hooks.history_hook import interrupt_state_of
from . import _strands_bridge as bridge

logger = logging.getLogger(__name__)

MEMORY_EVENT = "kaboo.memory"
"""The ``CUSTOM`` event carrying memory changes to the host: ``{changes}``."""

SKIPPED_EVENT = "kaboo.skipped"
"""The ``CUSTOM`` event naming the interrupts a new message skipped: ``{interruptIds}``, so the host can
record the approvals as declined."""

MEMORY_STATE_KEY = "kaboo_memory"
"""The state key the host hands the run every agent's memory in."""

SKIPPED_RESULT = "Skipped: the person sent a new message instead of answering."

_REQUIRED_INTERRUPT_KEYS = ("interrupts", "context", "activated")


class NothingToResume(LookupError):
    """A run resumes interrupts the entry agent's memory doesn't hold."""


CANCEL_PROP = "kabooCancel"
"""The ``forwardedProps`` key of a request that asks the thread's running run to stop."""

_running: dict[str, Any] = {}
"""Each thread's entry agent while a run drives it in this process, for a cancel request to reach."""


def running_entry(thread_id: str, agent: Any | None) -> None:
    """Record (or, with ``None``, forget) the agent a run of the thread drives."""
    if agent is None:
        _running.pop(thread_id, None)
    else:
        _running[thread_id] = agent


def cancel_run(thread_id: str) -> bool:
    """Ask the thread's running agent to stop cleanly: strands closes the calls it hasn't run and ends the run.

    The run then ends as usual, so its last memory changes reach the host. Returns whether a run was
    running here. A host (AgentCore) may never tell the agent its caller left, so this is how a stop
    reaches it: a request on the run's own session.
    """
    agent = _running.get(thread_id)
    if agent is None:
        return False
    agent.cancel()
    logger.info("thread=<%s> | cancel requested; the run ends after its current step", thread_id)
    return True


def take_memory(input_data: RunAgentInput) -> tuple[HistoryExchange, RunAgentInput]:
    """The exchange for the memory a run was handed, and the input without it.

    The memory never goes past the adapter: ag-ui-strands echoes the state a run starts with in a
    ``STATE_SNAPSHOT``, which a host would store (a copy of every agent's memory in every run's log)
    and read back stale.
    """
    state = input_data.state if isinstance(input_data.state, dict) else {}
    exchange = HistoryExchange.from_memory(state.get(MEMORY_STATE_KEY))
    rest = {key: value for key, value in state.items() if key != MEMORY_STATE_KEY}
    return exchange, input_data.model_copy(update={"state": rest})


def memory_emitter(merged: asyncio.Queue[Any]) -> Callable[[Any], None]:
    """Put events on the run's stream, in the order they happen, from the event loop or a worker thread.

    Agent hooks run on the event loop, so each memory change lands on the stream before anything the run
    emits after it (the run's end included).
    """
    loop = asyncio.get_running_loop()

    def deliver(event: Any) -> None:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            merged.put_nowait(event)
        else:
            loop.call_soon_threadsafe(merged.put_nowait, event)

    return deliver


def _text_of(message: Any) -> str:
    content = getattr(message, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part.text for part in content if isinstance(part, TextInputContent) and part.text
        )
    return ""


def as_model_message(message: Any) -> dict[str, Any]:
    """A user or event message from the client as the model's message (file parts are notes by now)."""
    return {"role": "user", "content": [{"text": _text_of(message) or " "}]}


def _closing_results(state: _InterruptState, answers: dict[str, str]) -> dict[str, Any] | None:
    """The message that closes a paused batch: results it finished, the person's answers, and a skip for the rest."""
    pending = state.pending_tool_execution
    if pending is None:
        return None
    done = {result.get("toolUseId"): result for result in pending.completed_tool_results}
    blocks: list[dict[str, Any]] = []
    for block in pending.assistant_message.get("content", []):
        use = block.get("toolUse") if isinstance(block, dict) else None
        if not use:
            continue
        use_id = use.get("toolUseId")
        if use_id in done:
            blocks.append({"toolResult": done[use_id]})
        elif use_id in answers:
            blocks.append(
                {
                    "toolResult": {
                        "toolUseId": use_id,
                        "status": "success",
                        "content": [{"text": answers[use_id]}],
                    }
                }
            )
        else:
            blocks.append(
                {
                    "toolResult": {
                        "toolUseId": use_id,
                        "status": "error",
                        "content": [{"text": SKIPPED_RESULT}],
                    }
                }
            )
    return {"role": "user", "content": blocks} if blocks else None


def _open_calls(messages: list[Any]) -> list[str]:
    """The ids of the last assistant message's tool calls that have no result after it."""
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        answered = {
            block["toolResult"].get("toolUseId")
            for later in messages[index + 1 :]
            for block in (later.get("content") or [] if isinstance(later, dict) else [])
            if isinstance(block, dict) and isinstance(block.get("toolResult"), dict)
        }
        return [
            block["toolUse"]["toolUseId"]
            for block in message.get("content") or []
            if isinstance(block, dict)
            and isinstance(block.get("toolUse"), dict)
            and block["toolUse"].get("toolUseId") not in answered
        ]
    return []


def close_open_calls(messages: list[Any], text: str) -> list[Any] | None:
    """The messages with every open call closed by ``text`` (an error result), or ``None`` when none is open.

    Results join the user message right after the calls when it already holds some (a model needs every
    result of a batch in that one message), and make a new one otherwise.
    """
    open_ids = _open_calls(messages)
    if not open_ids:
        return None
    closing = [
        {"toolResult": {"toolUseId": use_id, "status": "error", "content": [{"text": text}]}}
        for use_id in open_ids
    ]
    copied = copy.deepcopy(messages)
    at = max(
        i for i, m in enumerate(copied) if isinstance(m, dict) and m.get("role") == "assistant"
    )
    following = copied[at + 1] if at + 1 < len(copied) else None
    if (
        isinstance(following, dict)
        and following.get("role") == "user"
        and any(
            isinstance(block, dict) and "toolResult" in block
            for block in following.get("content") or []
        )
    ):
        following["content"] = [*following["content"], *closing]
    else:
        copied.insert(at + 1, {"role": "user", "content": closing})
    return copied


def _skip_other_agents(exchange: HistoryExchange, entry_key: str) -> None:
    """Close what every other agent was waiting on when a new message skips the entry's wait.

    A delegate paused on an approval holds an unanswered call in its own memory; left open, its next
    model call would be refused. Its interrupt state goes with it (the host no longer resumes it).
    """
    for key, messages in exchange.inbound.items():
        if key == entry_key:
            continue
        closed = close_open_calls(list(messages), SKIPPED_RESULT)
        if closed is None and not exchange.interrupt_states.get(key):
            continue
        exchange.outbound[key] = closed if closed is not None else list(messages)
        exchange.sync(key, exchange.outbound[key], interrupt_state=None)


async def prepare_entry(
    agui_agent: Any,
    input_data: RunAgentInput,
    exchange: HistoryExchange,
    key: str,
) -> RunAgentInput:
    """Build the thread's entry agent fresh from its memory and take the run's new input in.

    Returns the input ag-ui-strands runs: with its transcript replay off, it turns the last message
    into the model's prompt (or resumes the interrupts ``resume`` answers), so only that is left in it.
    Earlier new messages join the agent's messages directly, and everything taken in is recorded.
    """
    thread_id = input_data.thread_id or bridge.DEFAULT_THREAD
    bridge.forget_thread_agent(agui_agent, thread_id)
    agent = await bridge.ensure_thread_agent(agui_agent, input_data)
    running_entry(thread_id, agent)
    agent.messages = copy.deepcopy(exchange.inbound.get(key, []))
    saved_state = exchange.interrupt_states.get(key)
    if isinstance(saved_state, dict) and all(
        name in saved_state for name in _REQUIRED_INTERRUPT_KEYS
    ):
        agent._interrupt_state = _InterruptState.from_dict(saved_state)
    for name, value in (exchange.agent_states.get(key) or {}).items():
        agent.state.set(name, value)

    fresh = [
        message
        for message in input_data.messages or []
        if getattr(message, "id", None) not in exchange.consumed
    ]
    people = [message for message in fresh if getattr(message, "role", None) == "user"]
    answers = [message for message in fresh if getattr(message, "role", None) == "tool"]
    consumed = [message.id for message in [*people, *answers]]
    state = agent._interrupt_state
    interrupted = bool(getattr(state, "activated", False))
    if input_data.resume and not interrupted:
        # Answers to interrupts the agent's memory doesn't hold (the host lost it, or they were answered):
        # refuse loudly rather than run as if nothing was asked.
        raise NothingToResume(f"nothing waits to be answered in thread {thread_id}")

    if interrupted and people and not input_data.resume:
        # A new message instead of an answer: close what was waiting, keeping answers already given.
        given = {
            getattr(m, "tool_call_id", ""): _text_of(m) or str(getattr(m, "content", ""))
            for m in answers
        }
        closing = _closing_results(state, given)
        if closing is not None:
            agent.messages.append(closing)
            # The chat's cards close from the same results (the client already shows the answers it sent).
            for block in closing["content"]:
                result = block["toolResult"]
                if result["toolUseId"] in given:
                    continue
                text = " ".join(
                    item.get("text", "")
                    for item in result.get("content", [])
                    if isinstance(item, dict)
                )
                exchange.put_event(
                    ToolCallResultEvent(
                        type=AGUIEventType.TOOL_CALL_RESULT,
                        tool_call_id=result["toolUseId"],
                        message_id=f"{result['toolUseId']}-result",
                        content=text,
                        role="tool",
                    )
                )
                consumed.append(f"{result['toolUseId']}-result")
        skipped = list(state.interrupts)
        state.deactivate()
        _skip_other_agents(exchange, key)
        if skipped:
            exchange.put_event(
                CustomEvent(
                    type=AGUIEventType.CUSTOM, name=SKIPPED_EVENT, value={"interruptIds": skipped}
                )
            )
        logger.info(
            "thread=<%s>, skipped=<%d> | a new message skipped what was waiting",
            thread_id,
            len(skipped),
        )
        answers = []
        interrupted = False

    prompt: list[Any] = []
    if people:
        *earlier, last = people
        agent.messages.extend(as_model_message(message) for message in earlier)
        prompt = [last]
    elif answers and interrupted:
        # Answers to the agent's questions: ag-ui-strands resumes the waits they answer.
        prompt = answers

    exchange.outbound[key] = list(agent.messages)
    exchange.sync(key, agent.messages, consumed=consumed, interrupt_state=interrupt_state_of(agent))
    return input_data.model_copy(update={"messages": prompt})
