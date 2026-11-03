"""A tool call the adapter closes itself never answered, so it is a failure."""

from __future__ import annotations

from kaboo_workflows.adapters.agui import _ERROR_RESULT, _terminal_result_event


def test_a_call_closed_by_the_adapter_is_marked_failed_with_why() -> None:
    event = _terminal_result_event("t-1", _ERROR_RESULT)

    assert event.tool_call_id == "t-1"
    assert event.content == _ERROR_RESULT
    assert event.metadata == {"status": "error", "error": _ERROR_RESULT}
