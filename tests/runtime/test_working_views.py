"""Working views reach the model as a base that stays put and a tail of changes.

The base is rendered once per invocation and opens the human message the
invocation started from, so a prompt cache over the conversation keeps applying
across the invocation's model calls, a hook's resume included. What changed since the base ends the latest message at every call.
Only the copy sent to the model changes; the agent keeps its own messages.
"""

from __future__ import annotations

from typing import Any

from strands import Agent, tool
from strands.hooks import HookProvider, HookRegistry
from strands.hooks.events import AfterInvocationEvent
from strands.models.bedrock import BedrockModel, CacheConfig

from kaboo_workflows._context import StateChannel, set_activity_context, set_state_channel
from kaboo_workflows.config.resolvers.agents import build_agent_from_def
from kaboo_workflows.hooks import ContextHook, View, ViewRequest
from kaboo_workflows.testing import ScriptedModel
from tests.factories import agent_def


@tool
def lookup(n: int) -> str:
    """Look something up."""
    return f"result {n}"


def _recording_view(seen: list[ViewRequest]):
    def view(request: ViewRequest) -> View:
        seen.append(request)
        if request.first_call:
            return View(base="dashboards: d1 v1")
        return View(changes=f"since v1: call {len(seen)}")

    return view


async def test_the_base_stays_on_the_human_message_and_changes_end_the_latest_one() -> None:
    seen: list[ViewRequest] = []
    model = ScriptedModel(
        script=[{"tool": "lookup", "input": {"n": 1}}, {"tool": "lookup", "input": {"n": 2}}],
        final_text="done",
    )
    agent = Agent(
        model=model,
        tools=[lookup],
        hooks=[ContextHook(views=[_recording_view(seen)])],
        callback_handler=None,
    )
    set_activity_context("thread-1", "run-1")
    try:
        await agent.invoke_async("build it")
    finally:
        set_activity_context(None)

    first, second, third = model.calls
    assert first[0]["content"][0] == {"text": "dashboards: d1 v1"}
    assert second[0]["content"][0] == {"text": "dashboards: d1 v1"}
    assert third[0]["content"][0] == {"text": "dashboards: d1 v1"}
    assert second[-1]["content"][-1] == {"text": "since v1: call 2"}
    assert "toolResult" in second[-1]["content"][0]
    assert third[-1]["content"][-1] == {"text": "since v1: call 3"}
    assert not any(
        block == {"text": "since v1: call 2"} for message in third for block in message["content"]
    )
    assert [request.first_call for request in seen] == [True, False, False]
    assert (seen[0].thread_id, seen[0].run_id) == ("thread-1", "run-1")
    assert agent.messages[0]["content"] == [{"text": "build it"}]


class _AskAgainOnce(HookProvider):
    def __init__(self) -> None:
        self.asked = False

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(AfterInvocationEvent, self._ask)

    def _ask(self, event: AfterInvocationEvent) -> None:
        if not self.asked:
            self.asked = True
            event.resume = "Shorten the answer."


async def test_a_resume_leaves_the_base_on_the_question_so_the_cache_still_reads_it() -> None:
    seen: list[ViewRequest] = []
    model = ScriptedModel(script=[{"tool": "lookup", "input": {"n": 1}}], final_text="done")
    agent = Agent(
        model=model,
        tools=[lookup],
        hooks=[ContextHook(views=[_recording_view(seen)]), _AskAgainOnce()],
        callback_handler=None,
    )
    set_activity_context("thread-1", "run-1")
    try:
        await agent.invoke_async("build it")
    finally:
        set_activity_context(None)

    answered = model.calls[1]
    resumed = next(
        call
        for call in model.calls
        if any(block.get("text") == "Shorten the answer." for block in call[-1]["content"])
    )
    assert resumed[0] == answered[0]
    assert resumed[0]["content"][:2] == [{"text": "dashboards: d1 v1"}, {"text": "build it"}]
    assert resumed[-1]["content"][0] == {"text": "Shorten the answer."}
    assert not any(block == {"text": "dashboards: d1 v1"} for block in resumed[-1]["content"])


class _TrailingModel(ScriptedModel):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.trailing: list[int] = []

    async def stream(
        self, messages: Any, tool_specs: Any = None, system_prompt: Any = None, **kwargs: Any
    ):
        self.trailing.append(kwargs.get("dynamic_trailing_blocks", 0))
        async for event in super().stream(messages, tool_specs, system_prompt, **kwargs):
            yield event


async def test_changes_sit_after_the_cache_point_so_the_conversation_before_them_is_read_back() -> (
    None
):
    seen: list[ViewRequest] = []
    model = _TrailingModel(script=[{"tool": "lookup", "input": {"n": 1}}], final_text="done")
    agent = Agent(
        model=model,
        tools=[lookup],
        hooks=[ContextHook(views=[_recording_view(seen)])],
        callback_handler=None,
    )
    await agent.invoke_async("build it")

    assert model.trailing == [0, 1]
    bedrock = BedrockModel(
        model_id="us.anthropic.claude-sonnet-4-6",
        region_name="us-east-1",
        cache_config=CacheConfig(strategy="auto"),
    )
    calls: list[Any] = model.calls
    last = bedrock.format_request(calls[1], dynamic_trailing_blocks=1)["messages"][-1]["content"]
    assert last[-1] == {"text": "since v1: call 2"}
    assert "cachePoint" in last[-2]
    assert "toolResult" in last[0]


async def test_a_failing_view_is_left_out() -> None:
    def broken(_request: ViewRequest) -> View:
        raise RuntimeError("service down")

    model = ScriptedModel(final_text="done")
    agent = Agent(model=model, hooks=[ContextHook(views=[broken])], callback_handler=None)
    await agent.invoke_async("hello")
    assert model.calls[0][0]["content"] == [{"text": "hello"}]


def sample_view(request: ViewRequest) -> View | None:
    """Import-spec target for the config test."""
    return View(base=f"view for {request.agent}") if request.first_call else None


async def test_agents_take_views_from_config() -> None:
    model = ScriptedModel(final_text="done")
    agent = build_agent_from_def(
        "analyst",
        agent_def(model="m", views=["tests.runtime.test_working_views:sample_view"]),
        models={"m": model},
        mcp_clients={},
    )
    await agent.invoke_async("hello")
    sent: list[Any] = model.calls[0]
    assert {"text": "view for analyst"} in sent[0]["content"]


async def test_a_view_reads_the_shared_state_as_of_each_call() -> None:
    seen: list[list[str]] = []

    def workspace(request: ViewRequest) -> View:
        seen.append(sorted(request.state.get("dashboards", {})))
        return View(changes=f"dashboards: {sorted(request.state.get('dashboards', {}))}")

    channel = StateChannel(state={"dashboards": {"d-1": {"title": "Sales"}}})

    @tool
    def add_dashboard() -> str:
        """Add a dashboard."""
        channel.state["dashboards"]["d-2"] = {"title": "Churn"}
        return "added"

    model = ScriptedModel(script=[{"tool": "add_dashboard", "input": {}}], final_text="done")
    agent = Agent(
        model=model,
        tools=[add_dashboard],
        hooks=[ContextHook(views=[workspace])],
        callback_handler=None,
    )
    set_state_channel(channel)
    try:
        await agent.invoke_async("extend it")
    finally:
        set_state_channel(None)

    assert seen == [["d-1"], ["d-1", "d-2"]]
    assert model.calls[1][-1]["content"][-1] == {"text": "dashboards: ['d-1', 'd-2']"}
