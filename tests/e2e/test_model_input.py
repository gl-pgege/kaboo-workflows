"""What a model is sent, against what the client keeps.

kaboo rewrites the copy of the conversation each model call is sent and never
the conversation itself. These drive the production adapter path and check both
sides: the scripted model's input, and the ``MESSAGES_SNAPSHOT`` and
``kaboo_sessions`` a host would persist and replay.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ag_ui.core import AssistantMessage, FunctionCall, ToolCall, UserMessage

from kaboo_workflows.testing import Pipeline, ScriptedModel
from tests.fakes import LocalBedrockModel

CONFIGS = Path(__file__).parent / "configs"


def _blocks(messages: list[dict[str, Any]], kind: str) -> list[Any]:
    return [b[kind] for m in messages for b in m["content"] if kind in b]


def _call(call_id: str, name: str, arguments: dict[str, Any]) -> ToolCall:
    return ToolCall(id=call_id, function=FunctionCall(name=name, arguments=json.dumps(arguments)))


def _turns(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The conversation alone, without the bookkeeping keys strands adds to messages."""
    return [{"role": m["role"], "content": m["content"]} for m in messages]


def _memory_state(key: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    """The state a host hands a run: one agent's memory."""
    return {
        "kaboo_memory": [
            {
                "agentKey": key,
                "version": 1,
                "messages": messages,
                "interruptState": None,
                "agentState": None,
                "consumedMessageIds": [],
            }
        ]
    }


def _memory_of(result: Any, key: str) -> list[dict[str, Any]]:
    return next(memory["messages"] for memory in result.memory if memory["agentKey"] == key)


def _use(call_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": [{"toolUse": {"toolUseId": call_id, "name": name, "input": arguments}}],
    }


def _result(call_id: str, text: str) -> dict[str, Any]:
    return {
        "role": "user",
        "content": [
            {"toolResult": {"toolUseId": call_id, "status": "success", "content": [{"text": text}]}}
        ],
    }


async def test_a_foreign_call_in_memory_reaches_the_entry_model_as_a_note_and_memory_keeps_it():
    pipe = Pipeline(str(CONFIGS / "foreign_calls.yaml"))
    chat = pipe.infra.models["chat"]
    assert isinstance(chat, ScriptedModel)
    memory = [
        {"role": "user", "content": [{"text": "how much revenue?"}]},
        _use("tc-sql", "analyze_sql", {"input": "2024"}),
        _result("tc-sql", "Revenue in 2024 was $42M."),
        _use("tc-report", "submit_report", {"title": "Q4"}),
        _result("tc-report", "report 'Q4' submitted"),
        {"role": "assistant", "content": [{"text": "Revenue was $42M and the report is filed."}]},
    ]

    r = await pipe.turn(
        "and in 2023?", thread_id="f1", run_id="r1", state=_memory_state("coordinator", memory)
    )

    assert not r.errored()
    sent = chat.calls[0]
    assert [u["toolUseId"] for u in _blocks(sent, "toolUse")] == ["tc-report"]
    assert [res["toolUseId"] for res in _blocks(sent, "toolResult")] == ["tc-report"]
    assert any(
        text.startswith("Earlier step (analyze_sql, a tool you don't have)")
        for text in _blocks(sent, "text")
    )
    # Only the model's copy changes: memory keeps both calls as they were.
    assert _turns(_memory_of(r, "coordinator")[: len(memory)]) == memory


async def test_a_foreign_call_in_loaded_memory_reaches_the_model_as_a_note_and_is_kept():
    pipe = Pipeline(str(CONFIGS / "foreign_calls.yaml"))
    keeper = pipe.infra.models["keeper"]
    assert isinstance(keeper, ScriptedModel)
    memory = [
        {"role": "user", "content": [{"text": "what was 2024 revenue?"}]},
        {
            "role": "assistant",
            "content": [
                {
                    "toolUse": {
                        "toolUseId": "m1",
                        "name": "athena___run_query",
                        "input": {"sql": "select sum(revenue) from sales"},
                    }
                }
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "toolResult": {
                        "toolUseId": "m1",
                        "status": "success",
                        "content": [{"text": '{"total": 42000000}'}],
                    }
                }
            ],
        },
        {"role": "assistant", "content": [{"text": "2024 revenue was $42M."}]},
    ]

    r = await pipe.turn(
        "and in 2023?",
        thread_id="f2",
        run_id="r1",
        state=_memory_state("finance", memory),
    )

    assert not r.errored()
    sent = keeper.calls[-1]
    assert _blocks(sent, "toolUse") == []
    assert _blocks(sent, "toolResult") == []
    assert sent[1]["content"][0]["text"].startswith(
        "Earlier step (athena___run_query, a tool you don't have)"
    )
    assert _turns(_memory_of(r, "finance")[: len(memory)]) == memory


async def test_the_entry_agents_window_holds_from_the_first_model_call_of_a_run():
    pipe = Pipeline(
        """
models:
  chat:
    provider: kaboo_workflows.testing:ScriptedModel
    model_id: scripted
    params: {final_text: "ok"}
agents:
  assistant:
    model: chat
    conversation_manager:
      type: strands.agent:SlidingWindowConversationManager
      params: {window_size: 4}
entry: assistant
"""
    )
    chat = pipe.infra.models["chat"]
    assert isinstance(chat, ScriptedModel)
    transcript: list[Any] = []
    for n in range(5):
        transcript += [
            UserMessage(id=f"u{n}", content=f"question {n}"),
            AssistantMessage(id=f"a{n}", content=f"answer {n}"),
        ]
    transcript.append(UserMessage(id="u5", content="question 5"))

    r = await pipe.turn(thread_id="w1", run_id="r1", messages=transcript)

    assert not r.errored()
    sent = chat.calls[0]
    assert len(sent) <= 4
    assert sent[-1]["content"][-1]["text"] == "question 5"


async def test_a_bedrock_sub_agent_caches_its_loaded_memory_without_writing_the_point_back():
    pipe = Pipeline(str(CONFIGS / "memory_cache_point.yaml"))
    claude = pipe.infra.models["claude"]
    assert isinstance(claude, LocalBedrockModel)
    memory = [
        {"role": "user", "content": [{"text": "what was 2024 revenue?"}]},
        {"role": "assistant", "content": [{"text": "It was $42M."}]},
    ]

    r = await pipe.turn(
        "and 2022?",
        thread_id="c1",
        run_id="r1",
        state=_memory_state("finance", memory),
    )

    assert not r.errored()
    assert claude.calls[-1][1]["content"] == [
        {"text": "It was $42M."},
        {"cachePoint": {"type": "default"}},
    ]
    written_back = _memory_of(r, "finance")
    assert not [b for m in written_back for b in m["content"] if "cachePoint" in b]
