"""Parsing client references from a RunAgentInput.

Attachment references come from the latest user message's multimodal parts
(id/kind/name read from part ``metadata``, with a deterministic fallback);
object references come from ``state.kaboo_references``.
"""

from __future__ import annotations

from typing import cast

from ag_ui.core import (
    ImageInputContent,
    InputContentDataSource,
    InputContentUrlSource,
    RunAgentInput,
    TextInputContent,
    UserMessage,
)

from kaboo_workflows.adapters.agui import _parse_references, _without_file_parts


def _run_input(messages, state=None) -> RunAgentInput:
    return RunAgentInput(
        thread_id="t",
        run_id="r",
        state=state if state is not None else {},
        messages=messages,
        tools=[],
        context=[],
        forwarded_props={},
    )


def test_parses_attachment_part_metadata():
    msg = UserMessage(
        id="m1",
        content=[
            TextInputContent(text="look at this"),
            ImageInputContent(
                source=InputContentUrlSource(value="https://x/y.png", mime_type="image/png"),
                metadata={"kaboo_id": "img_1", "kaboo_kind": "file", "kaboo_name": "y.png"},
            ),
        ],
    )
    refs = _parse_references(_run_input([msg]))
    assert len(refs) == 1
    ref = refs[0]
    assert ref.id == "img_1"
    assert ref.kind == "file"
    assert ref.name == "y.png"
    assert ref.transport == "attachment"
    assert ref.source == "url"
    assert ref.value == "https://x/y.png"
    assert ref.mime_type == "image/png"


def test_deterministic_fallback_id_when_metadata_absent():
    msg = UserMessage(
        id="m2",
        content=[
            ImageInputContent(
                source=InputContentDataSource(value="AAAA", mime_type="image/png"),
            ),
        ],
    )
    refs = _parse_references(_run_input([msg]))
    assert refs[0].id == "m2:0"
    assert refs[0].kind == "image"


def test_parses_object_references_from_state():
    msg = UserMessage(id="m3", content="hi")
    state = {
        "kaboo_references": [
            {"kind": "table", "id": "t1", "name": "orders", "meta": {"schema": "public"}}
        ]
    }
    refs = _parse_references(_run_input([msg], state))
    assert len(refs) == 1
    assert refs[0].transport == "object"
    assert refs[0].id == "t1"
    assert refs[0].meta == {"schema": "public"}


def test_combines_attachments_and_objects():
    msg = UserMessage(
        id="m4",
        content=[
            ImageInputContent(
                source=InputContentDataSource(value="AAAA", mime_type="image/png"),
                metadata={"kaboo_id": "img_1", "kaboo_name": "y.png"},
            ),
        ],
    )
    state = {"kaboo_references": [{"kind": "table", "id": "t1", "name": "orders"}]}
    refs = _parse_references(_run_input([msg], state))
    assert {r.id for r in refs} == {"img_1", "t1"}


def test_plain_text_message_yields_no_attachment_refs():
    msg = UserMessage(id="m5", content="just text")
    assert _parse_references(_run_input([msg])) == []


def _picture(part_id: str, name: str) -> ImageInputContent:
    return ImageInputContent(
        source=InputContentUrlSource(value=f"https://x/{part_id}", mime_type="image/png"),
        metadata={"kaboo_id": part_id, "kaboo_name": name},
    )


def _texts(message) -> list[str]:
    assert isinstance(message.content, list)
    assert all(isinstance(part, TextInputContent) for part in message.content)
    return [cast(TextInputContent, part).text for part in message.content]


def test_the_run_works_on_a_copy_whose_file_parts_are_notes():
    # ag-ui-strands would fetch and hand the model any file part it can resolve;
    # the references (parsed from the original) are the only way files reach it.
    earlier = UserMessage(
        id="m6", content=[TextInputContent(text="the tote"), _picture("f1", "tote.png")]
    )
    newest = UserMessage(id="m7", content=[_picture("f2", "product-catalog.xlsx")])
    original = _run_input([earlier, newest])
    refs = _parse_references(original)
    run = _without_file_parts(original)

    assert [(r.id, r.name) for r in refs] == [("f2", "product-catalog.xlsx")]
    earlier_copy, newest_copy = run.messages
    assert _texts(earlier_copy) == ["the tote", "[Attached file: tote.png]"]
    # A message that was only a file still has content for the model.
    assert _texts(newest_copy) == ["[Attached file: product-catalog.xlsx]"]
    # The request itself is left as it came.
    assert [part.type for part in cast(list, newest.content)] == ["image"]


def test_messages_without_file_parts_pass_through_unchanged():
    plain = UserMessage(id="m8", content="just text")
    parts = UserMessage(id="m9", content=[TextInputContent(text="hello")])
    run = _without_file_parts(_run_input([plain, parts]))
    assert run.messages[0].content == "just text"
    assert _texts(run.messages[1]) == ["hello"]
