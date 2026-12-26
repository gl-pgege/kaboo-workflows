"""Parallel calls whose service enforces approvals (``interrupt.tool_approvals``)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from kaboo_workflows.testing import Pipeline
from tests.fakes.enforcing_tools import SERVICE

CONFIG = str(Path(__file__).parent / "configs" / "tool_approval_parallel.yaml")


@pytest.fixture(autouse=True)
def _fresh_service() -> Iterator[None]:
    SERVICE.reset()
    yield
    SERVICE.reset()


async def test_two_enforced_calls_in_one_step_wait_together_and_resume() -> None:
    pipe = Pipeline(CONFIG)
    r1 = await pipe.turn("raise both prices", thread_id="tp1", run_id="r1")
    outcome = r1.run_outcome()
    assert getattr(outcome, "type", None) == "interrupt", "the run did not pause"
    waiting = list(outcome.interrupts)
    assert len(waiting) == 2, f"expected both requests, got {len(waiting)}"
    assert len({interrupt.id for interrupt in waiting}) == 2
    published = r1.state()["kaboo_sessions"]["approvals"]
    assert sorted(a["interruptId"] for a in published) == sorted(i.id for i in waiting)

    for interrupt in waiting:
        SERVICE.decide(interrupt.metadata["request"])  # the host forwards each decision
    resume = [
        {
            "interruptId": i.id,
            "status": "resolved",
            "payload": {"status": "approved", "scope": "once"},
        }
        for i in waiting
    ]
    r2 = await pipe.turn("(resume)", thread_id="tp1", run_id="r2", resume=resume)
    assert not r2.errored() and r2.finished()
    assert sorted(call["sku"] for call in SERVICE.calls) == ["A1", "B2"]
