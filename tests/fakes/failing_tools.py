"""Tools that fail the ways a sub-agent's tools do, for tool result status e2e tests.

``query_warehouse`` answers with a strands error result. ``create_panel`` answers
as a service behind the MCP gateway does when it rejects a call: an ordinary
reply with ``ok: false``, the ``error`` and the ``fix``.
"""

import json
from typing import Any

from strands import tool


@tool
def query_warehouse(sql: str) -> dict[str, Any]:
    """Run a SQL query against the warehouse."""
    return {"status": "error", "content": [{"text": "The warehouse is offline."}]}


@tool
def create_panel(kind: str) -> str:
    """Create a dashboard panel."""
    return json.dumps(
        {
            "ok": False,
            "error": f"Unknown panel type: {kind}",
            "fix": "Use one of: bar, line, table",
        }
    )
