"""Pure transforms over strands conversation messages.

Every function takes a list of strands ``Message`` dicts and returns a list,
never mutating its input. That is what lets a hook reshape the copy of a
conversation a model is sent, or the copy written back to the client, while the
conversation the agent keeps — and the chat the client renders — stay as they
were.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection
from typing import Any

MCP_TOOL_SEPARATOR = "___"
DEFAULT_MIN_CHARS = 1500
SUMMARY_BRIEF = "Summary of your earlier work in this conversation"
SEEDED_MESSAGES = "kaboo_seeded_messages"
INHERITED_MESSAGES = "kaboo_inherited_messages"

_DELEGATE_INPUT_CHARS = 2000
_MCP_INPUT_CHARS = 500
_RESULT_EXCERPT_CHARS = 500
_CLEARED_PREFIX = "Result cleared ("
_CLEARED_SUFFIX = "): call it again to see it."
_ID_SUFFIXES = ("id", "Id", "ID")
_MAX_IDS = 10
_MEDIA_BLOCKS = ("image", "document", "video")
_MEDIA_TOKENS = 1600
_REMEMBER = re.compile(
    r"^[ \t]*(?:(#{1,6})[ \t]+)?(?:\*\*|__)?to remember\b", re.IGNORECASE | re.MULTILINE
)
_HEADING = re.compile(r"^[ \t]*(#{1,6})[ \t]+\S", re.MULTILINE)


def is_mcp_tool(name: str) -> bool:
    """Whether ``name`` is an MCP tool (``<target>___<tool>``) rather than a delegate."""
    return MCP_TOOL_SEPARATOR in name


def estimate_tokens(messages: list[dict[str, Any]], system_prompt: Any = None) -> int:
    """Estimate the tokens of ``messages`` and ``system_prompt`` at four characters each.

    A tool result's ``structuredContent`` is not counted: strands keeps it beside
    the ``content`` of an MCP tool's result, and no model is sent it. An image,
    document or video counts as 1,600 tokens, about what a model charges for a
    screenshot, rather than as the characters of its bytes.
    """
    sent, media = _without_media(_as_sent(messages))
    text = json.dumps(sent, ensure_ascii=False, default=str)
    if system_prompt:
        text += (
            system_prompt
            if isinstance(system_prompt, str)
            else json.dumps(system_prompt, ensure_ascii=False, default=str)
        )
    return len(text) // 4 + media * _MEDIA_TOKENS


def _without_media(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """``messages`` without their media blocks, tool results' included, and how many."""
    count = 0

    def kept(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        nonlocal count
        out: list[dict[str, Any]] = []
        for block in blocks:
            if any(kind in block for kind in _MEDIA_BLOCKS):
                count += 1
                continue
            result = block.get("toolResult")
            if result and result.get("content"):
                inner = kept(result["content"])
                if len(inner) != len(result["content"]):
                    block = {**block, "toolResult": {**result, "content": inner}}
            out.append(block)
        return out

    stripped = [{**m, "content": kept(m["content"])} if m.get("content") else m for m in messages]
    return stripped, count


def _as_sent(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {**m, "content": [_without_structured(b) for b in m["content"]]}
        if any(_has_structured(b) for b in m.get("content") or [])
        else m
        for m in messages
    ]


def _has_structured(block: dict[str, Any]) -> bool:
    return "structuredContent" in (block.get("toolResult") or {})


def _without_structured(block: dict[str, Any]) -> dict[str, Any]:
    """``block`` without its tool result's ``structuredContent``."""
    if not _has_structured(block):
        return block
    result = {k: v for k, v in block["toolResult"].items() if k != "structuredContent"}
    return {**block, "toolResult": result}


def result_text(result: dict[str, Any]) -> str:
    """Render a ``toolResult``'s content as text, ``json`` blocks as JSON."""
    parts: list[str] = []
    for block in result.get("content") or []:
        if "text" in block:
            parts.append(str(block["text"]))
        elif "json" in block:
            parts.append(json.dumps(block["json"], ensure_ascii=False, default=str))
        else:
            parts.append(f"[{next(iter(block), 'content')}]")
    return "\n".join(parts)


def foreign_calls_to_notes(
    messages: list[dict[str, Any]],
    tools: Collection[str],
    *,
    inherited: int | None = None,
) -> list[dict[str, Any]]:
    """Replace calls to tools outside ``tools`` with text notes.

    Only calls the agent inherited are rewritten: those in the first
    ``inherited`` messages (every message when it is ``None``), and never one
    answered in the last message. A call the agent made itself keeps its result,
    so a mistyped tool name reaches the model as the error it is, and the
    conversation still ends with the user turn the model answers.

    Each such ``toolUse`` becomes a text block in its assistant message —
    ``Earlier step (<name>, a tool you don't have): asked <input>; returned
    <result>`` — and its ``toolResult`` is dropped. A delegate (a name without
    ``___``) keeps up to 2,000 characters of input and its whole result; an MCP
    tool keeps 500 characters of input and a 500-character excerpt of its
    result. Notes go before the message's remaining ``toolUse`` blocks, a user
    message left empty is dropped, and the assistant messages it separated are
    joined, so the result still alternates and pairs every call with its result.

    Args:
        messages: The conversation, oldest first.
        tools: Names of the tools the agent about to run has.
        inherited: How many leading messages the agent did not write in this
            invocation.

    Returns:
        The rewritten conversation, or ``messages`` itself when no call is foreign.
    """
    scope = messages if inherited is None else messages[:inherited]
    answering = {
        block["toolResult"].get("toolUseId")
        for block in (messages[-1].get("content") or [] if messages else [])
        if "toolResult" in block
    }
    foreign: dict[str, dict[str, Any]] = {}
    for message in scope:
        if message.get("role") != "assistant":
            continue
        for block in message.get("content") or []:
            use = block.get("toolUse")
            if (
                use is not None
                and use.get("name") not in tools
                and use.get("toolUseId") not in answering
            ):
                foreign[use.get("toolUseId")] = use
    if not foreign:
        return messages

    results: dict[str, dict[str, Any]] = {}
    for message in messages:
        for block in message.get("content") or []:
            result = block.get("toolResult")
            if result is not None and result.get("toolUseId") in foreign:
                results[result["toolUseId"]] = result

    rewritten: list[dict[str, Any]] = []
    for message in messages:
        content = message.get("content") or []
        if message.get("role") == "assistant" and any(_calls(block, foreign) for block in content):
            leading = [
                {"text": _note(block["toolUse"], results.get(block["toolUse"].get("toolUseId")))}
                if _calls(block, foreign)
                else block
                for block in content
                if "toolUse" not in block or _calls(block, foreign)
            ]
            own_calls = [b for b in content if "toolUse" in b and not _calls(b, foreign)]
            rewritten.append({**message, "content": [*leading, *own_calls]})
        elif any(_answers(block, foreign) for block in content):
            rewritten.append(
                {**message, "content": [b for b in content if not _answers(b, foreign)]}
            )
        else:
            rewritten.append(message)
    return join_turns(rewritten)


def _calls(block: dict[str, Any], uses: dict[str, Any]) -> bool:
    return "toolUse" in block and block["toolUse"].get("toolUseId") in uses


def _answers(block: dict[str, Any], uses: dict[str, Any]) -> bool:
    return "toolResult" in block and block["toolResult"].get("toolUseId") in uses


def _note(use: dict[str, Any], result: dict[str, Any] | None) -> str:
    name = str(use.get("name") or "tool")
    mcp = is_mcp_tool(name)
    asked = _cut(
        json.dumps(use.get("input", {}), ensure_ascii=False, default=str),
        _MCP_INPUT_CHARS if mcp else _DELEGATE_INPUT_CHARS,
    )
    if result is None:
        returned = "no result"
    else:
        returned = result_text(result)
        if mcp and len(returned) > _RESULT_EXCERPT_CHARS:
            returned = f"{returned[:_RESULT_EXCERPT_CHARS]}… [{len(returned):,} characters in full]"
    return f"Earlier step ({name}, a tool you don't have): asked {asked}; returned {returned}"


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit]}…"


def clear_tool_results(
    messages: list[dict[str, Any]],
    *,
    keep_last: int,
    min_chars: int,
    kept: Collection[str],
    tools: Collection[str],
    step: int = 1,
) -> list[dict[str, Any]]:
    """Replace every ``toolResult`` outside the last ``keep_last`` turns with a placeholder.

    A turn is one message of results: everything one model response called, so
    a batch of parallel calls is kept or cleared together, and with ``keep_last``
    at one or more the newest batch, which the model has not read yet, arrives
    whole. The placeholder reads ``Result cleared (<tool>[, <key>=<value>…]):
    call it again to see it.``, carrying up to ten pairs from the result's JSON
    whose key ends in ``id``/``Id``/``ID``. A cleared result also loses the
    ``structuredContent`` copy strands keeps of an MCP result. A result is left
    alone when it is shorter than ``min_chars`` characters, already a
    placeholder, or never cleared — its tool is in ``kept``, or is a delegate
    missing from ``tools``. The ``toolUse`` blocks are kept, so the model can
    make the call again. The output depends on nothing but the input, and
    clearing it again changes nothing, so a result reads the same on every later
    call once it has been cleared.

    Args:
        messages: The conversation, oldest first.
        keep_last: How many of the most recent turns of results are always kept.
        min_chars: Results shorter than this are always kept.
        kept: Tools whose results are never cleared (``keep_tools`` plus the
            agent's delegates).
        tools: Names of the tools the agent has.
        step: Turns clear this many at a time: the cleared count is rounded
            down to a multiple of ``step``, so the cleared turns change once
            every ``step`` new turns.

    Returns:
        The conversation with the older results cleared.
    """
    names = _tool_names(messages)
    places = [
        (i, j)
        for i, message in enumerate(messages)
        for j, block in enumerate(message.get("content") or [])
        if "toolResult" in block
    ]
    turns = sorted({i for i, _ in places})
    clearable = max(len(turns) - keep_last, 0)
    recent = set(turns[clearable - clearable % max(step, 1) :])
    cleared = list(messages)
    for i, j in places:
        if i in recent:
            continue
        block = cleared[i]["content"][j]
        result = block["toolResult"]
        name = names.get(result.get("toolUseId"), "")
        if _is_cleared(result):
            if not _has_structured(block):
                continue
            replacement = _without_structured(block)
        elif _never_cleared(name, kept, tools) or _result_chars(result) < min_chars:
            continue
        else:
            placeholder = {
                "toolResult": {**result, "content": [{"text": cleared_text(name, result)}]}
            }
            replacement = _without_structured(placeholder)
        content = list(cleared[i]["content"])
        content[j] = replacement
        cleared[i] = {**cleared[i], "content": content}
    return cleared


def cleared_text(name: str, result: dict[str, Any]) -> str:
    """The placeholder that replaces a cleared result of tool ``name``."""
    label = ", ".join([name or "tool", *_result_ids(result)])
    return f"{_CLEARED_PREFIX}{label}{_CLEARED_SUFFIX}"


def _is_cleared(result: dict[str, Any]) -> bool:
    content = result.get("content") or []
    text = content[0].get("text") if len(content) == 1 else None
    return (
        isinstance(text, str)
        and text.startswith(_CLEARED_PREFIX)
        and text.endswith(_CLEARED_SUFFIX)
    )


def _never_cleared(name: str, kept: Collection[str], tools: Collection[str]) -> bool:
    return name in kept or (name not in tools and not is_mcp_tool(name))


def _tool_names(messages: list[dict[str, Any]]) -> dict[str, str]:
    names: dict[str, str] = {}
    for message in messages:
        if message.get("role") != "assistant":
            continue
        for block in message.get("content") or []:
            use = block.get("toolUse")
            if use is not None:
                names[use.get("toolUseId")] = str(use.get("name") or "")
    return names


def _result_chars(result: dict[str, Any]) -> int:
    total = 0
    for block in result.get("content") or []:
        if "text" in block:
            total += len(str(block["text"]))
        elif "json" in block:
            total += len(json.dumps(block["json"], ensure_ascii=False, default=str))
        else:
            total += len(str(block))
    return total


def _result_ids(result: dict[str, Any]) -> list[str]:
    pairs: list[str] = []
    for block in result.get("content") or []:
        if "json" in block:
            _collect_ids(block["json"], pairs)
        elif isinstance(block.get("text"), str):
            try:
                _collect_ids(json.loads(block["text"]), pairs)
            except ValueError:
                continue
    return pairs[:_MAX_IDS]


def _collect_ids(value: Any, pairs: list[str]) -> None:
    if isinstance(value, list):
        for item in value:
            _collect_ids(item, pairs)
        return
    if not isinstance(value, dict):
        return
    for key, item in value.items():
        if len(pairs) >= _MAX_IDS:
            return
        if _is_id(key, item):
            pair = f"{key}={item}"
            if pair not in pairs:
                pairs.append(pair)
        else:
            _collect_ids(item, pairs)


def _is_id(key: Any, value: Any) -> bool:
    return (
        isinstance(key, str)
        and key.endswith(_ID_SUFFIXES)
        and isinstance(value, str | int | float)
        and not isinstance(value, bool)
    )


def mask_transcript(
    messages: list[dict[str, Any]],
    *,
    min_chars: int,
    kept: Collection[str],
    tools: Collection[str],
    keep_recent: int = 0,
) -> list[dict[str, Any]]:
    """Mask every finished call of an agent's transcript but the newest ``keep_recent``.

    A finished call keeps its brief, its text and ``toolUse`` blocks — its final
    report among them — and loses its ``reasoningContent`` and every result's
    ``structuredContent``; each of its tool results is cleared as
    :func:`clear_tool_results` would with ``keep_last=0``.
    A call with an unanswered ``toolUse``, such as one paused on an interrupt,
    and the newest ``keep_recent`` calls are kept whole. Masking a masked
    transcript changes nothing.

    Args:
        messages: The transcript, oldest first.
        min_chars: Results shorter than this are kept.
        kept: Tools whose results are never cleared.
        tools: Names of the tools the agent has.
        keep_recent: How many of the newest calls stay whole.

    Returns:
        The masked transcript.
    """
    masked: list[dict[str, Any]] = []
    calls = split_calls(messages)
    recent = len(calls) - keep_recent
    for index, call in enumerate(calls):
        if index >= recent or _is_open(call):
            masked.extend(call)
            continue
        cleared = clear_tool_results(call, keep_last=0, min_chars=min_chars, kept=kept, tools=tools)
        masked.extend(
            {
                **m,
                "content": [
                    _without_structured(b)
                    for b in m.get("content") or []
                    if "reasoningContent" not in b
                ],
            }
            for m in cleared
        )
    return join_turns(masked)


def split_calls(messages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Split a transcript into calls, each opened by a user message with text and no result."""
    calls: list[list[dict[str, Any]]] = []
    for message in messages:
        if not calls or _opens_call(message):
            calls.append([message])
        else:
            calls[-1].append(message)
    return calls


def _opens_call(message: dict[str, Any]) -> bool:
    content = message.get("content") or []
    return (
        message.get("role") == "user"
        and any("text" in block for block in content)
        and not any("toolResult" in block for block in content)
    )


def _is_open(call: list[dict[str, Any]]) -> bool:
    blocks = [block for message in call for block in message.get("content") or []]
    asked = {b["toolUse"].get("toolUseId") for b in blocks if "toolUse" in b}
    answered = {b["toolResult"].get("toolUseId") for b in blocks if "toolResult" in b}
    return not asked <= answered


def split_for_summary(
    messages: list[dict[str, Any]], budget: int, *, keep_at_least: int = 1
) -> tuple[list[list[dict[str, Any]]], list[list[dict[str, Any]]]]:
    """Split a transcript's calls into the oldest, to summarise, and the newest, to keep.

    The kept calls are the newest whose estimated tokens fit ``budget``, and
    always include the newest ``keep_at_least`` calls (at least one).
    """
    calls = split_calls(messages)
    floor = max(keep_at_least, 1)
    kept = calls[-floor:]
    size = sum(estimate_tokens(call) for call in kept)
    for call in reversed(calls[: len(calls) - len(kept)]):
        size += estimate_tokens(call)
        if size > budget:
            break
        kept.insert(0, call)
    return calls[: len(calls) - len(kept)], kept


def remembered_blocks(calls: list[list[dict[str, Any]]]) -> list[str]:
    """Collect the ``To remember`` blocks of the reports in ``calls``, once each, in order.

    A summary pair contributes the blocks it already carries.
    """
    blocks: list[str] = []
    for call in calls:
        if _is_summary(call):
            carried = call[1].get("content", [])[1:] if len(call) > 1 else []
            blocks.extend(str(block["text"]) for block in carried if "text" in block)
        else:
            blocks.extend(to_remember_blocks(_report(call)))
    return list(dict.fromkeys(blocks))


def to_remember_blocks(text: str) -> list[str]:
    """Return the blocks of ``text`` that open with a ``To remember`` heading or line.

    A block opened by a heading runs to the next heading of the same or a higher
    level; one opened by a plain line runs to the next heading of any level;
    either may run to the end of the text. Blocks are returned verbatim.
    """
    blocks: list[str] = []
    end = 0
    for match in _REMEMBER.finditer(text):
        if match.start() < end:
            continue
        level = len(match.group(1)) if match.group(1) else 7
        end = len(text)
        line_end = text.find("\n", match.end())
        if line_end != -1:
            for heading in _HEADING.finditer(text, line_end + 1):
                if len(heading.group(1)) <= level:
                    end = heading.start()
                    break
        blocks.append(text[match.start() : end].rstrip())
    return blocks


def render_calls(calls: list[list[dict[str, Any]]]) -> str:
    """Render calls as plain text for a model to summarise."""
    sections: list[str] = []
    for call in calls:
        lines: list[str] = []
        for message in call:
            speaker = "Brief" if message.get("role") == "user" else "Agent"
            for block in message.get("content") or []:
                if "text" in block:
                    lines.append(f"{speaker}: {block['text']}")
                elif "toolUse" in block:
                    use = block["toolUse"]
                    tool_input = json.dumps(use.get("input", {}), ensure_ascii=False, default=str)
                    lines.append(f"Called {use.get('name')} with {tool_input}")
                elif "toolResult" in block:
                    lines.append(f"Result: {result_text(block['toolResult'])}")
        sections.append("\n".join(lines))
    return "\n\n---\n\n".join(sections)


def summary_pair(summary: str, remembered: list[str]) -> list[dict[str, Any]]:
    """The leading user/assistant pair that stands in for summarised calls."""
    return [
        {"role": "user", "content": [{"text": SUMMARY_BRIEF}]},
        {
            "role": "assistant",
            "content": [{"text": summary}, *({"text": block} for block in remembered)],
        },
    ]


def _is_summary(call: list[dict[str, Any]]) -> bool:
    if not call:
        return False
    content = call[0].get("content") or []
    return len(content) == 1 and content[0].get("text") == SUMMARY_BRIEF


def _report(call: list[dict[str, Any]]) -> str:
    for message in reversed(call):
        if message.get("role") != "assistant":
            continue
        texts = [str(b["text"]) for b in message.get("content") or [] if "text" in b]
        if texts:
            return "\n".join(texts)
    return ""


def settle_cache_points(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Move a ``cachePoint`` that opens a message to the end of the message before it.

    Rewriting a conversation can strip the content a cache point followed, and
    Bedrock rejects a cache point with nothing before it. One that opens the
    first message has nowhere to go and is dropped.
    """
    if not any("cachePoint" in b for m in messages for b in m.get("content") or []):
        return messages
    settled: list[dict[str, Any]] = []
    for message in messages:
        content = message.get("content") or []
        lead = next((i for i, b in enumerate(content) if "cachePoint" not in b), len(content))
        if lead and settled and "cachePoint" not in settled[-1]["content"][-1]:
            settled[-1] = {**settled[-1], "content": [*settled[-1]["content"], content[0]]}
        if lead < len(content):
            settled.append({**message, "content": content[lead:]} if lead else message)
    return join_turns(settled)


def strip_cache_points(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop every ``cachePoint`` block, and any message that leaves empty."""
    if not any("cachePoint" in b for m in messages for b in m.get("content") or []):
        return messages
    stripped = [
        {**m, "content": [b for b in m.get("content") or [] if "cachePoint" not in b]}
        for m in messages
    ]
    return [m for m in stripped if m["content"]]


def drop_trailing_thinking(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop the thinking that ends an assistant message, which Bedrock rejects.

    A reply can stop with ``tool_use`` yet hold only thinking: the model wrote no
    call. strands then finds no tool to run, adds an empty result message and
    calls the model again, and the conversation it sends ends an assistant
    message with ``reasoningContent``, which Bedrock refuses ("The final block in
    an assistant message cannot be `thinking`"). Kept in the agent's messages and
    the chat, that message refused every later turn too. Thinking before a call
    or a text stays, as Bedrock requires; only thinking with nothing after it
    goes, and a message left empty is dropped by :func:`join_turns`.

    Returns:
        A copy with that thinking removed, or ``messages`` itself when none ends a message.
    """

    def thinking(block: dict[str, Any]) -> bool:
        return "reasoningContent" in block

    def ends_in_thinking(message: dict[str, Any]) -> bool:
        content = message.get("content") or []
        return message.get("role") == "assistant" and bool(content) and thinking(content[-1])

    if not any(ends_in_thinking(m) for m in messages):
        return messages
    trimmed: list[dict[str, Any]] = []
    for message in messages:
        if not ends_in_thinking(message):
            trimmed.append(message)
            continue
        content = list(message.get("content") or [])
        while content and thinking(content[-1]):
            content.pop()
        trimmed.append({**message, "content": content})
    return trimmed


def join_turns(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop empty messages and join neighbours that share a role."""
    joined: list[dict[str, Any]] = []
    for message in messages:
        if not message.get("content"):
            continue
        if joined and joined[-1].get("role") == message.get("role"):
            joined[-1] = {**joined[-1], "content": [*joined[-1]["content"], *message["content"]]}
        else:
            joined.append(message)
    return joined
