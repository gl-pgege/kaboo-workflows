"""A tool whose result carries a picture, as a screenshot tool's does."""

from __future__ import annotations

from typing import Any

from strands import tool

# The first bytes of a JPEG: not valid UTF-8, as real picture bytes aren't.
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


@tool(context=False)
def screenshot(page: str) -> dict[str, Any]:
    """Take a screenshot of a page."""
    return {
        "status": "success",
        "content": [
            {"text": f"Screenshot of {page}"},
            {"image": {"format": "jpeg", "source": {"bytes": JPEG}}},
        ],
    }
