"""Approvals in a row, served with per-run sessions.

A run that resumes one approval and then stops on the next must offer only the
new one: the client answers every interrupt a run ends with, and answering one
the agent already resumed is refused ("Resume references an interrupt that is
not open"), which ends the person's turn with an error.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

from kaboo_workflows.testing import Pipeline

CONFIGS = Path(__file__).parent / "configs"
KEY = "workflow_config"

TWO_GATES = textwrap.dedent("""
    agents:
      assistant:
        stream: {title: "Assistant"}
        tools: ["tests.fakes.gated_tools:submit_report"]
        interrupt: {tools: [submit_report]}
        model:
          provider: kaboo_workflows.testing:ScriptedModel
          model_id: scripted
          params:
            script:
              - {tool: submit_report, input: {title: "first"}}
              - {tool: submit_report, input: {title: "second"}}
            final_text: "Both reports are in."

    entry: assistant
""")


def _interrupt_ids(result) -> list[str]:
    outcome = result.run_outcome()
    if getattr(outcome, "type", None) != "interrupt":
        return []
    items = getattr(outcome, "interrupts", []) or []
    return [item_id for item in items if (item_id := getattr(item, "id", None))]


async def test_a_resumed_run_offers_only_the_approval_it_stopped_on_next() -> None:
    pipe = Pipeline(str(CONFIGS / "plain.yaml"), session_config_key=KEY)
    props = {KEY: TWO_GATES}

    r1 = await pipe.turn("file both reports", thread_id="seq", run_id="r1", forwarded_props=props)
    first = _interrupt_ids(r1)
    assert len(first) == 1

    r2 = await pipe.turn(
        thread_id="seq",
        run_id="r2",
        state=r1.state(),
        messages=r1.messages(),
        forwarded_props=props,
        resume=[{"interruptId": first[0], "status": "resolved", "payload": {"status": "approved"}}],
    )
    assert not r2.errored(), r2
    second = _interrupt_ids(r2)
    assert len(second) == 1, (
        f"the resumed run should stop on the second approval only, got {second}"
    )
    assert second[0] != first[0], "the answered approval is offered again"

    r3 = await pipe.turn(
        thread_id="seq",
        run_id="r3",
        state=r2.state(),
        messages=r2.messages(),
        forwarded_props=props,
        resume=[
            {"interruptId": second[0], "status": "resolved", "payload": {"status": "approved"}}
        ],
    )
    assert not r3.errored()
    assert r3.finished()
    assert "Both reports are in." in r3.text()


DELEGATE_TWO_GATES = textwrap.dedent("""
    x-model: &m kaboo_workflows.testing:ScriptedModel

    agents:
      coordinator:
        stream: {title: "Coordinating"}
        model:
          provider: *m
          model_id: scripted
          params:
            script:
              - {tool: pricer, input: "raise both prices"}
            final_text: "Coordinator wrapped up."
      pricer:
        stream: {title: "Pricing"}
        tools: ["tests.fakes.enforcing_tools:set_price"]
        interrupt:
          tool_approvals: true
        model:
          provider: *m
          model_id: scripted
          params:
            script:
              - {tool: set_price, input: {store: "summit", sku: "A1", price: 10}}
              - {tool: set_price, input: {store: "summit", sku: "A2", price: 12}}
            final_text: "Pricer finished."

    orchestrations:
      team:
        mode: delegate
        entry_name: coordinator
        connections:
          - {agent: pricer, description: "Changes prices"}

    entry: team
""")


async def test_a_delegates_approvals_in_a_row_are_each_offered_once() -> None:
    from tests.fakes.enforcing_tools import SERVICE

    SERVICE.reset()
    pipe = Pipeline(str(CONFIGS / "plain.yaml"), session_config_key=KEY)
    props = {KEY: DELEGATE_TWO_GATES}

    r1 = await pipe.turn("raise both prices", thread_id="dseq", run_id="r1", forwarded_props=props)
    outcome = r1.run_outcome()
    first = list(getattr(outcome, "interrupts", []) or [])
    assert len(first) == 1
    SERVICE.decide(first[0].metadata["request"])

    r2 = await pipe.turn(
        thread_id="dseq",
        run_id="r2",
        state=r1.state(),
        messages=r1.messages(),
        forwarded_props=props,
        resume=[
            {"interruptId": first[0].id, "status": "resolved", "payload": {"status": "approved"}}
        ],
    )
    assert not r2.errored(), [
        getattr(e, "message", None) for e in r2.events if getattr(e, "type", None) == "RUN_ERROR"
    ]
    second = list(getattr(r2.run_outcome(), "interrupts", []) or [])
    assert [i.id for i in second] != [first[0].id]
    assert len(second) == 1, f"offered: {[i.id for i in second]}"
    SERVICE.decide(second[0].metadata["request"])

    r3 = await pipe.turn(
        thread_id="dseq",
        run_id="r3",
        state=r2.state(),
        messages=r2.messages(),
        forwarded_props=props,
        resume=[
            {"interruptId": second[0].id, "status": "resolved", "payload": {"status": "approved"}}
        ],
    )
    assert not r3.errored(), [
        getattr(e, "message", None) for e in r3.events if getattr(e, "type", None) == "RUN_ERROR"
    ]
    assert getattr(r3.run_outcome(), "type", None) != "interrupt", [
        i.id for i in (getattr(r3.run_outcome(), "interrupts", []) or [])
    ]
    assert len(SERVICE.calls) == 2


DELEGATE_THEN_ENTRY = textwrap.dedent("""
    x-model: &m kaboo_workflows.testing:ScriptedModel

    agents:
      coordinator:
        stream: {title: "Coordinating"}
        tools: ["tests.fakes.enforcing_tools:set_price"]
        interrupt:
          tool_approvals: true
        model:
          provider: *m
          model_id: scripted
          params:
            script:
              - {tool: pricer, input: "raise A1"}
              - {tool: set_price, input: {store: "north", sku: "B1", price: 20}}
            final_text: "Coordinator wrapped up."
      pricer:
        stream: {title: "Pricing"}
        tools: ["tests.fakes.enforcing_tools:set_price"]
        interrupt:
          tool_approvals: true
        model:
          provider: *m
          model_id: scripted
          params:
            script:
              - {tool: set_price, input: {store: "summit", sku: "A1", price: 10}}
            final_text: "Pricer finished."

    orchestrations:
      team:
        mode: delegate
        entry_name: coordinator
        connections:
          - {agent: pricer, description: "Changes prices"}

    entry: team
""")


def _errors(result) -> list:
    return [
        getattr(e, "message", None)
        for e in result.events
        if getattr(e, "type", None) == "RUN_ERROR"
    ]


async def test_the_entrys_own_approval_after_a_delegates_resumes() -> None:
    """A run resumes a delegate's approval, the delegate finishes, and the entry then
    pauses on its own approval in that same run; the next run resumes that one."""
    from tests.fakes.enforcing_tools import SERVICE

    SERVICE.reset()
    pipe = Pipeline(str(CONFIGS / "plain.yaml"), session_config_key=KEY)
    props = {KEY: DELEGATE_THEN_ENTRY}

    r1 = await pipe.turn("raise both", thread_id="d-e", run_id="r1", forwarded_props=props)
    (delegate_gate,) = list(getattr(r1.run_outcome(), "interrupts", []) or [])
    SERVICE.decide(delegate_gate.metadata["request"])

    r2 = await pipe.turn(
        thread_id="d-e",
        run_id="r2",
        state=r1.state(),
        messages=r1.messages(),
        forwarded_props=props,
        resume=[
            {
                "interruptId": delegate_gate.id,
                "status": "resolved",
                "payload": {"status": "approved"},
            }
        ],
    )
    assert not r2.errored(), _errors(r2)
    (entry_gate,) = list(getattr(r2.run_outcome(), "interrupts", []) or [])
    assert entry_gate.id != delegate_gate.id
    SERVICE.decide(entry_gate.metadata["request"])

    r3 = await pipe.turn(
        thread_id="d-e",
        run_id="r3",
        state=r2.state(),
        messages=r2.messages(),
        forwarded_props=props,
        resume=[
            {"interruptId": entry_gate.id, "status": "resolved", "payload": {"status": "approved"}}
        ],
    )
    assert not r3.errored(), _errors(r3)
    assert getattr(r3.run_outcome(), "type", None) != "interrupt"
    assert len(SERVICE.calls) == 2


DELEGATE_TWICE_THEN_ENTRY = DELEGATE_THEN_ENTRY.replace('raise A1"}', 'raise A1 and A2"}').replace(
    '- {tool: set_price, input: {store: "summit", sku: "A1", price: 10}}',
    '- {tool: set_price, input: {store: "summit", sku: "A1", price: 10}}\n'
    '          - {tool: set_price, input: {store: "summit", sku: "A2", price: 12}}',
)


async def test_the_entrys_approval_after_two_of_a_delegates() -> None:
    """The variation-builder shape: one delegate call pauses twice, then the entry pauses."""
    from tests.fakes.enforcing_tools import SERVICE

    assert DELEGATE_TWICE_THEN_ENTRY != DELEGATE_THEN_ENTRY
    SERVICE.reset()
    pipe = Pipeline(str(CONFIGS / "plain.yaml"), session_config_key=KEY)
    props = {KEY: DELEGATE_TWICE_THEN_ENTRY}

    result = await pipe.turn("raise all", thread_id="d2e", run_id="r1", forwarded_props=props)
    answered: list[str] = []
    for n in range(2, 6):
        gates = list(getattr(result.run_outcome(), "interrupts", []) or [])
        if not gates:
            break
        assert len(gates) == 1, [g.id for g in gates]
        assert gates[0].id not in answered, f"run {n - 1} offers an approval it already resumed"
        answered.append(gates[0].id)
        SERVICE.decide(gates[0].metadata["request"])
        result = await pipe.turn(
            thread_id="d2e",
            run_id=f"r{n}",
            state=result.state(),
            messages=result.messages(),
            forwarded_props=props,
            resume=[
                {
                    "interruptId": gates[0].id,
                    "status": "resolved",
                    "payload": {"status": "approved"},
                }
            ],
        )
        assert not result.errored(), (f"run r{n}", _errors(result))
    assert len(answered) == 3, answered
    assert len(SERVICE.calls) == 3


DELEGATE_SEES_A_PICTURE = textwrap.dedent("""
    x-model: &m kaboo_workflows.testing:ScriptedModel

    agents:
      coordinator:
        stream: {title: "Coordinating"}
        model:
          provider: *m
          model_id: scripted
          params:
            script:
              - {tool: builder, input: "look, then change the price"}
            final_text: "Coordinator wrapped up."
      builder:
        stream: {title: "Building"}
        tools: ["tests.fakes.picture_tools:screenshot", "tests.fakes.enforcing_tools:set_price"]
        interrupt:
          tool_approvals: true
        model:
          provider: *m
          model_id: scripted
          params:
            script:
              - {tool: screenshot, input: {page: "/"}}
              - {tool: set_price, input: {store: "summit", sku: "A1", price: 10}}
              - {tool: set_price, input: {store: "summit", sku: "A2", price: 12}}
            final_text: "Builder finished."

    orchestrations:
      team:
        mode: delegate
        entry_name: coordinator
        connections:
          - {agent: builder, description: "Builds"}

    entry: team
""")


def _wire_state(result) -> dict:
    """The state a host holds after the run: what the SSE stream actually carried.

    Every event is encoded as it would be on the wire; an event that cannot be
    encoded never reaches the host, so its state change is lost.
    """
    import json

    from ag_ui.encoder import EventEncoder

    encoder = EventEncoder()
    state: dict = {}
    for event in result.events:
        etype = str(getattr(event, "type", ""))
        if "STATE_" not in etype:
            continue
        frame = encoder.encode(event)  # raises when the event can't go on the wire
        payload = json.loads(frame.split("data: ", 1)[1])
        if "STATE_SNAPSHOT" in etype:
            state = payload["snapshot"]
        else:
            for op in payload["delta"]:
                assert op["op"] == "add" and op["path"].count("/") == 1, op
                state[op["path"][1:]] = op["value"]
    return state


async def test_a_delegate_that_saw_a_picture_keeps_its_place_across_runs() -> None:
    """A paused delegate's conversation holds picture bytes; the write-back must
    still go on the wire, and the next run must resume from it."""
    from tests.fakes.enforcing_tools import SERVICE

    SERVICE.reset()
    pipe = Pipeline(str(CONFIGS / "plain.yaml"), session_config_key=KEY)
    props = {KEY: DELEGATE_SEES_A_PICTURE}

    r1 = await pipe.turn("look and price", thread_id="pic", run_id="r1", forwarded_props=props)
    (first,) = list(getattr(r1.run_outcome(), "interrupts", []) or [])
    SERVICE.decide(first.metadata["request"])

    r2 = await pipe.turn(
        thread_id="pic",
        run_id="r2",
        state=_wire_state(r1),
        messages=r1.messages(),
        forwarded_props=props,
        resume=[{"interruptId": first.id, "status": "resolved", "payload": {"status": "approved"}}],
    )
    assert not r2.errored(), _errors(r2)
    (second,) = list(getattr(r2.run_outcome(), "interrupts", []) or [])
    SERVICE.decide(second.metadata["request"])

    r3 = await pipe.turn(
        thread_id="pic",
        run_id="r3",
        state=_wire_state(r2),
        messages=r2.messages(),
        forwarded_props=props,
        resume=[
            {"interruptId": second.id, "status": "resolved", "payload": {"status": "approved"}}
        ],
    )
    assert not r3.errored(), _errors(r3)
    assert getattr(r3.run_outcome(), "type", None) != "interrupt"
    assert len(SERVICE.calls) == 2
