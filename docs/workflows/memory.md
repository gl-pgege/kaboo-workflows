# Memory

Every agent remembers across the turns of a conversation. The host that serves
the workflow, [kaboo-runtime](https://github.com/gl-pgege/kaboo-runtime), keeps
each agent's memory and hands it to every run; the run sends each change back as
it happens ([Chapter 7](../configuration/Chapter_07.md)). `memory:` on an agent
decides how that memory is kept, and every limit in it is a share of the
agent's model's context window.

```
assistant_team (delegate):
  coordinator ─▶ memo (memory: compacted past 70% of a 128k window)
```

## Give the model its context window

```yaml
models:
  sonnet:
    provider: bedrock
    model_id: us.anthropic.claude-sonnet-4-5-20250929-v1:0
    context_window: 200000      # the model's input window, in tokens
```

`context_window` is what the limits are measured against. **A model without
one keeps its agents' memory in full and never clears anything**: no compaction
between runs and no clearing within a run. Nothing else changes, so a workflow
without windows behaves as if `memory:` had no limits.

## Config

```yaml
agents:
  memo:
    model: sonnet
    memory:                     # or memory: true | false
      enabled: true
      group: null
      compact_at: 0.7
      compact_to: 0.5
      keep_recent_turns: 8
      in_turn_clear_at: 0.85
      summarize_model: null
      keep_tools: []
      min_chars: 1500
```

Every field is optional; the block above is the defaults. An agent with no
`memory:` gets them too, and remembers unless the root `memory:` is `false`.

| Field | Default | Effect |
|-------|---------|--------|
| `enabled` | `true` | Whether the agent remembers at all. `false` starts it fresh every turn. `memory: false` is short for `{enabled: false}`, `memory: true` for the defaults. |
| `group` | the agent's path | A shared bucket: agents naming the same group read and write one memory. |
| `compact_at` | `0.7` | Between runs, once the memory passes this share of the window, it is compacted. |
| `compact_to` | `0.5` | With a `summarize_model`, a compacted memory still over this share has its oldest turns summarised until it fits. |
| `keep_recent_turns` | `8` | The newest turns, never masked or summarised. At least 1. |
| `in_turn_clear_at` | `0.85` | Within a run, once what the model is sent passes this share, old tool results are cleared from the copy sent ([Chapter 8](../configuration/Chapter_08.md#clearing-old-tool-results)). |
| `summarize_model` | none | A model under `models:` that writes the summary. Without one, compaction only masks. |
| `keep_tools` | `[]` | Tools whose results are never cleared or masked. A delegate's report never is either. |
| `min_chars` | `1500` | Results shorter than this many characters are never cleared or masked. |

`0 < compact_to < compact_at <= 1` and `0 < in_turn_clear_at <= 1`, and
`summarize_model` must name a model under `models:`; all are checked when the
config loads. The root key `memory: true | false` (default `true`) decides
whether agents without their own `memory:` remember. The entry agent always
does.

Tokens are estimated at four characters each, system prompt plus messages. An
image or document counts as 1,600 tokens whatever its size, and the
`structuredContent` strands keeps beside an MCP tool's result is not counted,
since no model is sent it. A turn is one call of the agent: everything from the
message that asked it to its final reply.

## Compaction between runs

A remembering agent replays everything it ever did on every later turn,
including tool results its reports have long since summarised. When a run
finishes and the agent's memory is over `compact_at` of the window, the memory
the host keeps is replaced by a compacted copy in two steps.

**1. Masking.** Every finished turn except the newest `keep_recent_turns` keeps
its brief, its text, its tool calls and its final report; it loses its
reasoning and the `structuredContent` copy of an MCP tool's result, and each
tool result becomes

```text
Result cleared (warehouse___run_query, queryExecutionId=8f3c): call it again to see it.
```

naming the tool and up to ten ids found in the result, so the agent can fetch
again what it needs. A result survives when it is shorter than `min_chars`,
when its tool is in `keep_tools`, or when it is a delegate's report.

**2. Summary.** With a `summarize_model`, a masked memory still over
`compact_to` has its oldest turns condensed into one leading pair: a user
message, `Summary of your earlier work in this conversation`, and the summary.
The newest turns that fit `compact_to` stay as they were, never fewer than
`keep_recent_turns`. The summariser is told to keep IDs, decisions, exact
figures and open issues.

Anything a report marks to keep goes in verbatim. A block of the final report
that opens with a `To remember` heading or line runs to the next heading of the
same level (a plain line runs to the next heading of any level) and is copied
into the summary as written, through every later summary too:

```markdown
## Findings
Revenue for 2024 was $42.1M.

## To remember
- Revenue is stored in cents in `sales.amount`.
- Query `8f3c` is the one the finance team signed off.
```

- **Under `compact_at`, nothing changes.** The memory stays exactly as the
  agent left it, so a short conversation is never masked.
- **Only the kept copy is compacted.** Within the run the agent keeps its whole
  transcript, so a second call in the same run still sees everything.
- **A paused run is never compacted.** A run waiting on an approval or a
  question resumes from exactly what it had, and a turn with an unanswered tool
  call is always kept whole.
- **The summary never holds the run up for long.** It is written while the run
  goes on: the agent returns to its caller at once, with the masked memory in
  place, and the run waits for the summary only as it finishes, for up to 20
  seconds, after which it keeps the masked memory. A summary written from an
  older copy, because the agent was called again in the same run, is cancelled.
  If summarising fails, or the summariser takes longer than 60 seconds, the
  masked memory is kept and a warning is logged.

## Clearing within a run

An agent working through many tool calls resends every earlier result on every
model call. Once the input passes `in_turn_clear_at` of the window, tool results
older than the last three model turns are replaced by the same placeholder,
three turns at a time so a cached prompt prefix keeps applying. `min_chars` and
`keep_tools` spare results here too. Only the copy sent to the model changes:
the agent's messages and the memory the host keeps hold every result. See
[Chapter 8](../configuration/Chapter_08.md#clearing-old-tool-results).

## A worked example

```yaml
models:
  sonnet:
    provider: bedrock
    model_id: us.anthropic.claude-sonnet-4-5-20250929-v1:0
    context_window: 200000
  haiku:
    provider: bedrock
    model_id: us.anthropic.claude-haiku-4-5-20251001-v1:0

agents:
  coordinator:
    model: sonnet
    system_prompt: Delegate every data question to sql_analyst.
  sql_analyst:
    model: sonnet
    mcp: [warehouse]
    memory:
      group: sql
      compact_at: 0.4
      compact_to: 0.2
      keep_recent_turns: 4
      summarize_model: haiku
      keep_tools: [warehouse___get_schema]
    system_prompt: |
      Answer with SQL. End each report with a "To remember" list of the ids and
      conventions a later question will need.

orchestrations:
  team:
    mode: delegate
    entry_name: coordinator
    connections:
      - { agent: sql_analyst, description: "Answers questions with SQL" }

entry: team
```

With a 200,000-token window, `sql_analyst`:

- within a run, clears old query results from what its model is sent once the
  input passes 170,000 tokens (the default `in_turn_clear_at: 0.85`), never the
  schema;
- after a run, leaves its memory alone while it is under 80,000 tokens
  (`compact_at: 0.4`);
- past that, masks every turn but the newest four, and if the masked memory is
  still over 40,000 tokens (`compact_to: 0.2`), has `haiku` summarise the
  oldest turns, carrying every `To remember` list into the summary word for word.

`coordinator`, with no `memory:`, remembers with the defaults: compaction past
140,000 tokens, masking only, since it names no `summarize_model`.

Full runnable project: [`examples/19_multiturn_history`](https://github.com/gl-pgege/kaboo-workflows/tree/main/examples/19_multiturn_history).

## A delegate orchestration remembers as its entry agent

A delegate orchestration runs a fork of its `entry_name` agent under the
orchestration's own name. That fork reads and writes the memory its entry
agent's `memory:` names, with the same limits, so `analyze_sql` below shares
`sql_analyst`'s `sql` group, exactly as `sql_analyst` would if it were connected
directly:

```yaml
agents:
  sql_analyst:
    memory: {group: sql}

orchestrations:
  analyze_sql:
    mode: delegate
    entry_name: sql_analyst
    connections:
      - { agent: query_runner, description: "Runs a SQL query" }
  team:
    mode: delegate
    entry_name: coordinator
    connections:
      - { agent: analyze_sql, description: "Answers questions with SQL" }
```

A fork whose entry agent has memory off gets nothing.

## Loaded memory is cached on Bedrock

When a remembering agent on a Bedrock model is seeded with memory, the copy its
model is sent ends the last loaded message with a `cachePoint`, so every later
model turn of the call reads the memory from Bedrock's prompt cache. If turning
foreign calls into notes leaves the cache point opening a message, it moves to
the end of the message before, since Bedrock rejects a cache point with nothing
before it. A model with its own `cache_config` is left alone, since strands then
places its cache points itself. Cache points are never kept in memory.

`cache_config` caches the whole conversation instead: strands puts the cache
point at the end of the latest user message on every request, so each turn of
a tool loop reads everything before it from the cache. Set it as a mapping on a
Bedrock model; `system_prompt_ttl` and `tools_ttl` add the system prompt and the
tool list, for three cache points of the four Bedrock allows:

```yaml
models:
  sonnet:
    provider: bedrock
    model_id: us.anthropic.claude-sonnet-4-5-20250929-v1:0
    params:
      cache_config: {strategy: auto, system_prompt_ttl: true, tools_ttl: true}
```

The keys are those of strands' `CacheConfig` (`strategy`, `ttl`,
`system_prompt_ttl`, `tools_ttl`, `cache_key`); any other key fails when the
config loads. strands deprecates the older `cache_prompt` and `cache_tools`
params in their favor.

The run's usage on `RUN_FINISHED` counts cache reads (`cachedInputTokens`) and
writes (`cacheWriteInputTokens`) apart from `inputTokens`, per model. Bedrock
counts the three separately, so `inputTokens` alone is only the uncached part,
and the share of the prompt read from the cache is
`cachedInputTokens / (inputTokens + cachedInputTokens + cacheWriteInputTokens)`.

## What the model is sent is not what is stored

A memory can hold calls to tools the agent about to run does not have — a
shared group's other agents, or an earlier version of the workflow. The model is
sent those as short notes, and old tool results past `in_turn_clear_at` cleared;
see [Chapter 8](../configuration/Chapter_08.md#what-the-model-is-sent). Both
change only what the model is sent. The chat the client stores and the memory
the host keeps hold the original calls.

## How memory reaches the agent

This is the contract between a served workflow and its host. [kaboo-runtime](https://github.com/gl-pgege/kaboo-runtime)
0.13 implements it; another host must implement all of it.

**In:** every run carries every agent's memory in the hidden state key
`kaboo_memory`, a list with one entry per agent (its memory key):

```json
{
  "agentKey": "assistant",
  "version": 14,
  "messages": [{"role": "user", "content": [{"text": "set New York's tax rate to 8.25%"}]}],
  "interruptState": null,
  "agentState": null,
  "consumedMessageIds": ["m-41", "a-41"]
}
```

`messages` are strands messages in JSON form (bytes base64-encoded as strands
encodes them); `interruptState` is what the agent waits on (strands'
`_InterruptState`), `agentState` its `agent.state`. `consumedMessageIds` are the
client message ids the agent has accounted for: taken in, or produced. The
run never reads history from the client's `messages`: it builds the entry agent
fresh from its memory and takes in only the messages whose ids no memory holds
(the person's message, a background result, answers to its questions). The host
sends only those. `kaboo_memory` never goes past the adapter, so it isn't echoed
in a state snapshot.

**Out:** every change is sent as it happens, as a `CUSTOM` event named
`kaboo.memory` with `{changes: [...]}`, in order, after `RUN_STARTED` and
before the run's end:

- `{"kind": "append", "agentKey", "messages", "consumedMessageIds"?, "interruptState"?, "agentState"?}`
  adds messages to the end;
- `{"kind": "replace", "agentKey", "memory": {"messages", "consumedMessageIds", "interruptState", "agentState"}}`
  replaces the whole memory (compaction, or a memory changed in the middle).

A key absent from a change leaves that field as it was. The host applies the
changes in order, each from the version the previous one left, and must end the
run rather than overwrite a memory another run moved on. It never shows or logs
them.

**Also out:** `kaboo.skipped {interruptIds}` when a new message skipped what the
agent waited on (the host records those approvals as skipped), and the
approvals waiting and where delegates paused under `kaboo_sessions` in the run's
closing `STATE_DELTA`.

**Stop:** a request to the same endpoint, for the same thread, with
`forwardedProps.kabooCancel: true` asks the running agent to stop: strands
closes the calls it hasn't run, the run ends as usual and its last memory
changes go out. It answers `{"cancelled": true|false}` at once. On AgentCore,
send it on the run's own session id, so it reaches the process running the
run; AgentCore never tells an agent its caller left.

## Run

```bash
uv run kaboo-serve examples/19_multiturn_history/config.yaml
```

## Proven by

- `tests/e2e/test_cross_cutting.py::test_subagent_history_round_trips_and_accumulates`
  (turn 2 is seeded from turn 1 and grows).
- `tests/e2e/test_cross_cutting.py::test_every_agent_remembers_by_default` and
  `::test_memory_false_sub_agents_do_not_persist` (the default, and `memory: false`).
- `tests/e2e/test_cross_cutting.py::test_a_forked_delegate_entry_remembers_through_its_entry_agents_group`
  (a fork remembers through its entry agent's group).
- `tests/e2e/test_cross_cutting.py::test_a_compacted_sub_agent_keeps_a_paused_run_whole_and_masks_all_but_its_newest_call`
  and `tests/runtime/test_masked_history.py` (masking past `compact_at`, keeping the newest turns).
- `tests/e2e/test_cross_cutting.py::test_a_memory_past_compact_at_is_written_back_with_its_oldest_calls_summarised`
  and `tests/runtime/test_memory_summary.py` (the summary down to `compact_to`, ids and `To remember` blocks).
- `tests/resolve/test_history.py` (limits from the window, and no window means nothing compacted or cleared).
- `tests/e2e/test_model_input.py` and `tests/runtime/test_memory_cache_point.py`
  (notes, the cache point, and what the client keeps).
