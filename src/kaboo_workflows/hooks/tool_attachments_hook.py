"""Media a tool returns as data, unpacked into blocks the model can see.

A tool behind an MCP gateway can only answer in text: the gateway reduces every
HTTP response to JSON or text, and binary responses do not pass at all. A tool
that wants the model to *see* an image returns it inside its JSON as::

    {"attachments": [{"name": "Rows 1-7", "mime_type": "image/jpeg", "data": "<base64>"}]}

:class:`ToolAttachmentsHook` replaces each attachment in that field with its
name, so the JSON stays the result's only text block, and appends each supported
attachment as a media block of the same tool result. The bytes never reach the
model as text, every reader of the stream gets the whole JSON, and strands
carries media in a tool result to every provider (the OpenAI formatter moves it
into a following user message itself).
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import sys
from typing import TYPE_CHECKING, Any, cast

from strands.hooks import HookProvider, HookRegistry
from strands.hooks.events import AfterToolCallEvent

from ..tools.references import media_block

if TYPE_CHECKING:
    from strands.types.tools import ToolResult

if sys.version_info >= (3, 12):
    from typing import override
else:
    from typing_extensions import override

logger = logging.getLogger(__name__)

ATTACHMENTS_FIELD = "attachments"
_MAX_ATTACHMENTS = 8
_MAX_ATTACHMENT_BYTES = 3_750_000


def _attachment(item: Any) -> tuple[str, dict[str, Any] | None]:
    """The name to list for one attachment, and its media block if it can be shown."""
    if isinstance(item, str):
        return item, None
    if not isinstance(item, dict) or not isinstance(item.get("data"), str):
        return "an attachment with no data (not shown)", None
    name = str(item.get("name") or "attachment")
    try:
        raw = base64.b64decode(item["data"], validate=True)
    except (binascii.Error, ValueError):
        return f"{name} (not shown: its data is not valid base64)", None
    if len(raw) > _MAX_ATTACHMENT_BYTES:
        return f"{name} (not shown: over {_MAX_ATTACHMENT_BYTES:,} bytes)", None
    block = media_block(item.get("mime_type"), name, raw)
    if block is None:
        return f"{name} (not shown: not a supported image type)", None
    return name, block


def _body(block: dict[str, Any]) -> Any:
    if "json" in block:
        return block["json"]
    if isinstance(block.get("text"), str):
        try:
            return json.loads(block["text"])
        except ValueError:
            return None
    return None


def unpack_attachments(content: list[Any]) -> list[dict[str, Any]] | None:
    """Return ``content`` with every ``attachments`` field unpacked, or ``None`` if there was none.

    Looks in ``text`` blocks whose text is a JSON object and in ``json`` blocks.
    Each attachment becomes its name inside the JSON, and at most
    ``_MAX_ATTACHMENTS`` become media blocks after every other block. A field
    that already holds only names is left as it is, so running this twice is
    harmless, and the blocks given are never changed.
    """
    unpacked: list[dict[str, Any]] = []
    media: list[dict[str, Any]] = []
    found = False
    for block in content:
        body = _body(block)
        items = body.get(ATTACHMENTS_FIELD) if isinstance(body, dict) else None
        if not isinstance(items, list) or not any(
            isinstance(item, dict) and "data" in item for item in items
        ):
            unpacked.append(block)
            continue
        found = True
        names = []
        for index, item in enumerate(items):
            name, shown = (
                _attachment(item)
                if index < _MAX_ATTACHMENTS
                else (f"an image past the first {_MAX_ATTACHMENTS} (not shown)", None)
            )
            names.append(name)
            if shown is not None:
                media.append(shown)
        described = {**body, ATTACHMENTS_FIELD: names}
        unpacked.append(
            {"json": described}
            if "json" in block
            else {"text": json.dumps(described, ensure_ascii=False)}
        )
    return [*unpacked, *media] if found else None


class ToolAttachmentsHook(HookProvider):
    """Unpack ``attachments`` in a tool result into media blocks of that result.

    Registered on every agent the config builds; a result without the field is
    left untouched. An MCP result's ``structuredContent`` copy becomes the same
    described JSON, so the base64 is not kept beside the media.
    """

    @override
    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        """Register the after-tool-call callback."""
        registry.add_callback(AfterToolCallEvent, self._unpack)

    def _unpack(self, event: AfterToolCallEvent) -> None:
        result = event.result
        content = result.get("content") if isinstance(result, dict) else None
        if not isinstance(content, list):
            return
        unpacked = unpack_attachments(content)
        if unpacked is None:
            return
        replaced: dict[str, Any] = {**result, "content": unpacked}
        structured = replaced.get("structuredContent")
        if isinstance(structured, dict) and ATTACHMENTS_FIELD in structured:
            described = next(
                (
                    body
                    for body in map(_body, unpacked)
                    if isinstance(body, dict) and ATTACHMENTS_FIELD in body
                ),
                None,
            )
            replaced["structuredContent"] = (
                described
                if described is not None
                else {k: v for k, v in structured.items() if k != ATTACHMENTS_FIELD}
            )
        event.result = cast("ToolResult", replaced)
        logger.debug(
            "tool=<%s> | unpacked %d media block(s) from a tool result",
            event.tool_use.get("name"),
            sum(1 for b in unpacked if "image" in b or "document" in b or "video" in b),
        )
