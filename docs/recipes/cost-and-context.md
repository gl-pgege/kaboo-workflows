# Cost and context control

A data-analysis run can make dozens of model calls, each resending a long
system prompt, a tool list and every earlier tool result. Most of the cost —
and most context-window trouble — comes from that resending. Each setting
below is documented in its chapter; this recipe is the combination Kaboo runs,
in order of payoff.

## 1. Cache what every call repeats

```yaml
models:
  default:
    provider: bedrock
    model_id: us.anthropic.claude-sonnet-5
    params:
      cache_config:
        strategy: auto             # the conversation up to the last message
        system_prompt_ttl: true    # the system prompt
        tools_ttl: true            # the tool list
      max_tokens: 32000
```

Three of Bedrock's four cache points: a tool loop re-reads its system prompt,
tools and earlier turns from the cache instead of paying for them again on
every call. Loaded memory keeps a cache point of its own
([Memory](../workflows/memory.md#loaded-memory-is-cached-on-bedrock)).
Anything that rewrites the start of the prompt on every call — a timestamp at
the top of a system prompt, say — defeats the cache; append such lines at the
end instead.

## 2. Think where it pays

```yaml
models:
  default:
    thinking: {effort: high, display: summarized}

agents:
  orchestrator:
    thinking: {effort: medium}     # routing and synthesis
  sql_analyst:
    thinking: false                # writes code against a known schema
```

Set thinking on the model as a default, then turn it down per agent
([Chapter 2](../configuration/Chapter_02.md#thinking)). Agents doing
mechanical work against clear instructions rarely gain from it; the agent that
plans and judges does. Adaptive thinking needs a model that supports it — a
config written for Sonnet 5 sent to an older model fails at the provider.

## 3. Give every model its context window

```yaml
models:
  default:
    provider: bedrock
    model_id: us.anthropic.claude-sonnet-5
    context_window: 200000

agents:
  sql_analyst:
    model: default
    memory:
      in_turn_clear_at: 0.3        # clear old results past 60,000 tokens
      keep_tools: [sql___get_schema]
```

Every memory limit is a share of `context_window`; without it an agent keeps
everything and clears nothing. Query results are the bulk of a long analysis,
and an agent rarely needs the ninth-from-last one verbatim. Within a run, once
what the model is sent passes `in_turn_clear_at` (85% by default), older results
are replaced by a line naming the tool and the ids in the result, so the agent
can fetch again what it actually needs
([Chapter 8](../configuration/Chapter_08.md#clearing-old-tool-results)). Keep
reference results such as a schema. Clearing sooner than the default costs a
little cache but saves every call after it.

## 4. Bound what carries across turns

```yaml
agents:
  orchestrator:
    conversation_manager:
      type: strands.agent:SlidingWindowConversationManager
      params: {window_size: 80}
    memory:
      group: orchestrator
  sql_analyst:
    memory:
      group: sql
      compact_at: 0.4
      compact_to: 0.2
      keep_recent_turns: 4
      summarize_model: utility
```

A sliding window bounds what an agent keeps within a run. `memory:` bounds what
it carries into the next turn: once its memory passes `compact_at` of the window,
every turn but the newest `keep_recent_turns` has its tool results replaced by
one-line pointers the agent can call again, and `summarize_model` has a cheap
model condense the oldest turns until the memory fits `compact_to`
([Memory](../workflows/memory.md#compaction-between-runs)).
Agents that share a memory `group` share one memory — useful when two agents
take turns as the same voice.

## 5. Keep toolboxes small

Every tool's schema rides along on every call, and a model choosing among
forty tools chooses worse than one choosing among eight. Kaboo refuses a
workflow that gives an agent more than 20 tools, and splits each service's
tools into narrow MCP clients — an `_explore` client for read-only discovery
beside the full one — so an agent is granted exactly what its job needs
([Call MCP tools as the signed-in user](user-identity-mcp.md#relay-the-token-on-every-mcp-call)).

## 6. Put ceilings on runaway work

- `MaxToolCallsGuard` caps tool calls per invocation, so a confused agent stops
  instead of looping ([Chapter 6](../configuration/Chapter_06.md)).
- [Refusing repeated failures](guard-hooks.md#refuse-a-call-that-has-already-failed-twice)
  stops the commonest loop of all: the same broken call, again.
- A small, deterministic model for utility work — naming a conversation,
  classifying a request — costs a fraction of the analyst model:

    ```yaml
    models:
      utility:
        provider: bedrock
        model_id: us.anthropic.claude-haiku-4-5-20251001-v1:0
        params: {temperature: 0, max_tokens: 200}
    ```

## Measure it

Token usage per run arrives in the activity stream and in `TurnResult.usage_by_run`
in tests; with [telemetry](../evaluation.md#enable-telemetry) on, every model
call's tokens and latency land in your tracing backend. Measure before and
after each change — caching in particular is easy to break silently.
