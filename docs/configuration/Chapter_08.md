# Chapter 8: Conversation Managers — Controlling Context Windows

[← Back to Table of Contents](README.md) | [← Previous: Memory](Chapter_07.md)

---

Conversation managers control how the conversation history is managed — truncation, summarization, or no management at all. This is different from memory (the history the host keeps, [Chapter 7](Chapter_07.md)) — conversation managers decide **what's in the context window** when the LLM is called.

```yaml
agents:
  assistant:
    model: default
    conversation_manager:
      type: strands.agent:SlidingWindowConversationManager
      params:
        window_size: 40
        should_truncate_results: false
    system_prompt: "You are a helpful assistant."
```

## Built-in Conversation Managers

These come from strands-agents directly:

| Class | What It Does |
|-------|-------------|
| `strands.agent:SlidingWindowConversationManager` | Keeps the last N messages in context |
| `strands.agent:SummarizingConversationManager` | Summarizes older messages to save context |
| `strands.agent:NullConversationManager` | No management — keeps entire history |

## Using Them

```yaml
# Fixed-window approach
conversation_manager:
  type: strands.agent:SlidingWindowConversationManager
  params:
    window_size: 20

# Summarization approach
conversation_manager:
  type: strands.agent:SummarizingConversationManager
  params:
    summary_ratio: 0.3
    preserve_recent_messages: 10

# No management (pass everything)
conversation_manager:
  type: strands.agent:NullConversationManager
```

## Custom Conversation Managers

Write your own by subclassing `strands.agent.conversation_manager.ConversationManager`:

```yaml
conversation_manager:
  type: ./managers.py:MySmartManager
  params:
    strategy: semantic_relevance
```

## What the Model Is Sent

A conversation manager decides what an agent keeps. kaboo also reshapes the copy
of that conversation each model call is sent: the agent's own messages, the chat
a client stores and the memory the host keeps stay exactly as they were.

### Clearing old tool results

An agent working through many tool calls resends every earlier result on every
model turn. Once what its model is sent passes `memory.in_turn_clear_at` of the
model's `context_window` (85% by default), the older results are replaced:

```yaml
models:
  sonnet:
    provider: bedrock
    model_id: us.anthropic.claude-sonnet-4-5-20250929-v1:0
    context_window: 200000

agents:
  analyst:
    model: sonnet
    mcp: [warehouse]
    memory:
      in_turn_clear_at: 0.3       # clear once the input passes 60,000 tokens
      min_chars: 1500             # shorter results always stay
      keep_tools: [warehouse___get_schema]
```

- The input is estimated at four characters a token, system prompt plus
  messages. The `structuredContent` strands keeps beside an MCP tool's result
  isn't counted, since no model is sent it, and an image or document counts as
  1,600 tokens whatever its size.
- The results of the three most recent turns always stay. A turn is every result
  of one model response, so a batch of parallel calls stays or goes together, and
  the newest batch, which the model has not read yet, is always sent whole.
- Turns are cleared three at a time, so between two clearings the copy sent to
  the model changes only at its end and a cached prompt prefix keeps applying.
- Results shorter than `min_chars` characters and the results of `keep_tools`
  always stay. The same two settings spare results when memory is compacted
  between runs ([Memory](../workflows/memory.md)).
- A model without `context_window` never clears anything.

A cleared result keeps its call and reads:

```text
Result cleared (warehouse___run_query, queryExecutionId=8f3c, tableId=sales): call it again to see it.
```

It names the tool and up to ten `key=value` pairs found in the result's JSON for
keys ending in `id`, `Id` or `ID`, so the model can call again for the data it
needs. A cleared result also loses its `structuredContent`. A delegate's
result, another agent's report, is never cleared: it cannot be fetched again
without rerunning that agent. The rewrite depends on nothing but
the messages and leaves a cleared result as it is, so the result reads the same
on every later call and a cached prompt prefix survives.

### Thinking that ends a reply

Every agent also drops, from the copy its model is sent, thinking that ends an
assistant message, and any message that leaves empty. A reply can stop for a
tool call yet hold only thinking; strands then runs no tool, adds an empty
result and calls the model again, and Bedrock refuses a conversation in which an
assistant message ends with thinking. Without this, that one reply ended the
turn and, kept in the chat, refused every later one. Thinking before a call or a
text stays, as Bedrock requires.

### Calls to tools an agent does not have

Every agent turns a `toolUse` for a tool it does not
have into a text note on the copy its model is sent:

```text
Earlier step (analyze_sql, a tool you don't have): asked {"input": "revenue in 2024"}; returned Revenue in 2024 was $42M.
```

Such calls reach an agent through a transcript it did not write: the chat, when
the workflow changed between turns, or a `memory.group` shared with an agent
whose tools differ. A model shown a call it cannot make tends to make it anyway.
A delegate (a name without `___`) keeps up to 2,000 characters of input and its
whole result; an MCP tool (`<target>___<tool>`) keeps 500 characters of input
and a 500-character excerpt of its result, with its full length noted. Calls to
tools the agent has are left alone, and so is every call the agent makes itself
during the invocation: only the messages it held at its first model call are
rewritten. A tool name it gets wrong therefore reaches its model as the call
and its error, which is what lets it correct the name.

> **Tips & Tricks**
>
> - Conversation managers are per-agent. Different agents in the same config can use different strategies.
> - For orchestration coordinators that do a lot of delegating, `SlidingWindowConversationManager` with a generous `window_size` prevents context overflow from long delegate tool results.
> - Behind the AG-UI adapter, the entry agent's messages are rebuilt from the chat on every run, so its conversation manager is also applied as each run starts, not only after it: a window holds from the run's first model call.
> - There's no "global" conversation manager — set it on each agent that needs one.

---

[Next: Chapter 9 — MCP →](Chapter_09.md)
