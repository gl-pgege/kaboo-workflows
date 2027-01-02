# Upgrading

What changes between releases that you might have to act on, with the code
before and after. Each release lists who is affected; if none of it applies to
you, upgrading is a version bump.

Each release says whether it must go out together with other kaboo libraries;
otherwise they can be upgraded in any order. See
[Upgrading the stack](https://gl-pgege.github.io/kaboo-docs/start-here/#upgrading-the-stack).

## 0.39

0.39 gives every agent, the entry agent included, its own memory kept by the
host, removes session managers, and replaces `history:` and
`context.clear_tool_results:` with one `memory:` block sized from the model's
context window. **Breaking** for every host, and for configs that set
`session_manager:`, `history:`, `context:` or `runtime.persist_session_state`.

**Upgrade together:** kaboo-workflows 0.39, kaboo-runtime 0.13, kaboo-react
0.17 and kaboo-workspace 0.6.

### `session_manager:` is gone

**Who:** configs with `session_manager:` at the top level, on an agent, or on a
delegate, swarm or graph orchestration.

An agent's memory is now kept by the host (kaboo-runtime) and handed to each
run in `state.kaboo_memory`; the run sends every change back as `kaboo.memory`
events (see [Chapter 7](configuration/Chapter_07.md)). A session manager was a
second store of the same history that conflicted with it, so the key is
removed at every level, and a config that still sets it, even to `~`, fails
validation:

```
session_manager was removed in 0.39: an agent's memory is kept by the host
(kaboo-runtime) and handed to each run; remove this key.
```

Delete the key:

```diff
-session_manager:
-  provider: file
-  params:
-    storage_dir: ./.sessions
 agents:
   assistant:
-    session_manager: ~
```

With it go `SessionManagerDef`, `resolve_session_manager`, the swarm and graph
"cannot have a session manager" check, and the `session_manager` entries of the
session manifest (`AgentDescriptor`, `OrchestrationDescriptor` and the
`*ProviderDescriptor` types). A custom agent factory (`type:`) is no longer
passed `session_manager=`.

### `load_session` takes no `session_id`

**Who:** code calling `load_session(config, infra, session_id=...)`.

The id only named a session manager's store, so the argument is removed:

```diff
-resolved = load_session(app_config, infra, session_id=thread_id)
+resolved = load_session(app_config, infra)
```

### `history:` and `context:` become `memory:` and `context_window`

**Who:** configs with `history:` at the top level or on an agent, or
`context:` (`clear_tool_results`) on an agent; code that builds `HistoryPolicy`.

What an agent remembers, how its memory is compacted between runs and when old
tool results are cleared within a run are now one `memory:` block per agent.
Its limits are shares of the model's input window, which the model declares as
`context_window`, instead of token counts set per agent. A config that still
sets `history:` or `context:` fails validation, naming the replacement:

```
history: was replaced in 0.39 by memory:, whose limits are shares of the
model's context_window (...). See docs/upgrading.md#039
context: was removed in 0.39: clear_tool_results is now memory.in_turn_clear_at,
a share of the model's context_window, with memory.min_chars and memory.keep_tools.
```

Before:

```yaml
history: true

models:
  sonnet: {provider: bedrock, model_id: us.anthropic.claude-sonnet-4-5-20250929-v1:0}
  haiku: {provider: bedrock, model_id: us.anthropic.claude-haiku-4-5-20251001-v1:0}

agents:
  sql_analyst:
    model: sonnet
    history:
      group: sql
      keep: masked
      summarize_over: 40000
      summarize_model: haiku
    context:
      clear_tool_results:
        trigger: 60000
        keep_last: 3
        min_chars: 1500
        keep_tools: [warehouse___get_schema]
```

After:

```yaml
models:
  sonnet:
    provider: bedrock
    model_id: us.anthropic.claude-sonnet-4-5-20250929-v1:0
    context_window: 200000
  haiku: {provider: bedrock, model_id: us.anthropic.claude-haiku-4-5-20251001-v1:0}

agents:
  sql_analyst:
    model: sonnet
    memory:
      group: sql
      compact_at: 0.3             # compact past 60,000 tokens...
      compact_to: 0.2             # ...summarising down to 40,000
      keep_recent_turns: 8
      in_turn_clear_at: 0.3       # was clear_tool_results.trigger: 60000
      summarize_model: haiku
      min_chars: 1500
      keep_tools: [warehouse___get_schema]
```

| Before | After |
|--------|-------|
| root `history: false` (the default) | root `memory: true` is the default: every agent remembers. Set `memory: false` at the root, or on an agent, for the old behaviour. |
| `history: true` or `false`, `history.enabled`, `history.group` | `memory: true` or `false`, `memory.enabled`, `memory.group` |
| `history.keep: masked` | Masking happens once the memory passes `memory.compact_at` (0.7) of the window, and spares the newest `keep_recent_turns` (8) turns. `keep: full` is what a model without `context_window` does. |
| `history.summarize_over: N` | `memory.compact_to`, the share a masked memory is summarised down to; the newest turns that fit it are kept, never fewer than `keep_recent_turns`. |
| `history.summarize_model` | `memory.summarize_model` |
| `context.clear_tool_results.trigger: N` | `memory.in_turn_clear_at`, a share of the window (0.85) |
| `clear_tool_results.keep_last`, `step` | Fixed: the last three turns stay, and turns clear three at a time. |
| `clear_tool_results.min_chars`, `keep_tools` | `memory.min_chars`, `memory.keep_tools`, which now spare results from masking as well |

**A model without `context_window` keeps memory in full and clears nothing.**
Add `context_window` to each model whose agents should be compacted. To mask
sooner than a `keep: masked` agent did by default, lower `compact_at` and
`keep_recent_turns` (at least 1: the newest turn always stays whole).

`HistoryPolicy` (for code that builds a `HistoryHook` itself) now takes
`compact_at_tokens`, `compact_to_tokens`, `keep_recent_turns`, `min_chars`,
`keep_tools` and `summarizer`; `keep` and `summarize_over` are gone. With them
go `HistoryDef`, `ClearToolResultsDef` and `ContextDef`.

### The host owns every agent's memory, the entry agent's too

**Who:** everyone serving a workflow (`create_agui_app`, `kaboo-serve`).

Every agent, the entry agent included, now keeps its own memory, which the host
hands each run in the hidden state key `kaboo_memory` and receives back as
`kaboo.memory` events as the agent works
([the contract](workflows/memory.md#how-memory-reaches-the-agent)). The entry
agent no longer rebuilds its history from the client's transcript (ag-ui-strands'
replay is off), and sub-agents' transcripts no longer travel in
`kaboo_sessions.history`.

- **On kaboo-runtime:** upgrade it to 0.13 at the same time; it implements the
  contract. The two can't be upgraded one at a time: an older runtime sends no
  memory, so every run would start with none.
- **On another host:** implement the contract: store each agent's memory
  (versioned), send it in `kaboo_memory` every run, send only messages no memory
  has taken in, and apply `kaboo.memory` changes in order.
- **Existing conversations** have no memory. A host decides what happens to
  them: kaboo-runtime leaves that to the app (EndofSzn makes them read-only).

Check it worked: send a message, then ask about something only the agent's
earlier tool results said; restart the agent service between two turns and ask
again.

### `kaboo_sessions` holds only approvals and paused delegates

**Who:** hosts or tests that read or write `kaboo_sessions`.

`kaboo_sessions.history` and `kaboo_sessions.paused.interrupt_state` are gone
(both are memory now). What remains: `approvals` (what the host matches answers
against) and `paused.delegates`. A run that came in with sessions always writes
them back, emptied when nothing waits, so a host never replays answered
approvals.

### A message sent while something waits is skipped on the server

**Who:** apps whose client answered open requests before sending a new message
(kaboo-react's `skipOpenRequests` before 0.17), and hosts that record approval
decisions.

Send the new message as it is, with answers the person already gave as tool
results. In the same run the agent closes every open call with "Skipped: the
person sent a new message instead of answering" (a delegate paused inside the
batch too), emits the results so the chat's cards close, and sends
`kaboo.skipped {interruptIds}`; kaboo-runtime 0.13 hands those approvals to
`onDecision` as `skipped`. Upgrade kaboo-react to 0.17, which stops answering
them itself.

A resume whose answers match nothing the agent waits on now fails with
`RESUME_NO_SESSION` instead of running as if nothing was asked.

### Stop reaches the agent

**Who:** hosts with a Stop button.

A request with `forwardedProps.kabooCancel: true` for the thread stops its
running agent cleanly (strands closes the calls it hasn't run; the run ends and
its memory goes out). kaboo-runtime 0.13 sends it through its `cancelRun`
option; on AgentCore, send it on the run's own session id. Without it, a stopped
run carries on until it finishes by itself.

### Agents are never trimmed by strands

**Who:** agents without a `conversation_manager:`.

Every agent now gets strands' `NullConversationManager` unless its config names
one. Before, strands' default sliding window kept only the last 40 messages,
silently, even within one long turn. Memory is shortened only by `memory:`
compaction.

### `runtime.persist_session_state` is gone

**Who:** configs that set it.

What an agent waits on is part of its memory, which the host always hands the
run, so the switch has nothing left to turn off. Remove it. The AG-UI endpoint
must be called only by your server, never straight from a browser (it always
should have been).

### Dependencies

strands-agents 1.69 or later (cooperative cancel) and ag-ui-strands 1.2.1 or
later.

## 0.38

0.38 makes `attachments:` the only way files reach a model. **Breaking** for
apps whose entry agent looks at attached files without `inline`.

### The entry agent no longer sees attached files by itself

**Who:** apps whose entry agent reads attached pictures or documents directly,
with `attachments` left at `reference` (the default) or `none`.

Until 0.37, ag-ui-strands fetched every file part in the messages and handed
the bytes to the entry agent, whatever its `attachments:` said, so a
`reference` or even `none` entry agent saw the files (and a file it could not
fetch failed a file-only message with `MEDIA_RESOLUTION_FAILED`). Now each file
part reaches ag-ui-strands as a note, `[Attached file: <name>]`, and files reach
a model only through the references: the manifest (`reference`, `inline`), the
media itself once, for the newest message (`inline`), or `fetch_attachment`
(`tool: true`). Earlier messages' files are no longer re-sent on every turn.

To keep an entry agent looking at files, make it `inline`:

```diff
 agents:
   orchestrator:
+    attachments: inline
```

`install_agui_strands_fetch` is removed: ag-ui-strands no longer fetches a
message's files, so there is nothing to route.

### A paused approval resumes from the agent's own messages

**Who:** apps whose approvals can be answered after a restart or on another
replica (kaboo-runtime behind several instances, or any deploy while an
approval waits).

The paused checkpoint, `kaboo_sessions.paused`, now carries the entry agent's
messages as they stood at the pause, and a process that never ran the thread
resumes from them. Before, it rebuilt them from the client's transcript, which
ag-ui-strands 1.2.1 no longer lets carry an unanswered tool call, so the resumed
run failed with "The number of toolResult blocks … exceeds the number of
toolUse blocks of previous turn". The checkpoint is larger while a run waits
(the conversation, with its pictures) and cleared once the approval is
answered, as before.

An approval paused by 0.37 or older has no messages in its checkpoint: the
process that paused it can still resume it, but after a restart it has to be
asked again.

## 0.32

0.32 keeps a sub-agent's long tool results valid JSON and marks the tool calls
that failed. Nothing is removed, and the other kaboo libraries need no change.

### Long JSON results stay JSON

**Who:** clients that read a sub-agent's long tool results.

A tool result over 16,000 characters was cut mid-value, so a JSON result no
longer parsed. A JSON result is now cut down to valid JSON that fits, with
`_truncated` saying what it left out (see
[Long tool results](recipes/chat-ui-activity.md#long-tool-results)). Other text
is cut as before.

```diff
- {"columns":["id","name"],"untrusted_content":{"rows":[[1,"Acme"],[2,"Globex"],[3,"Init...
+ {"columns":["id","name"],"untrusted_content":{"rows":[[1,"Acme"],[2,"Globex"]],"_truncated":{"rows":190}}}
```

### New

- **Failed tool calls say so.** A sub-agent's `TOOL_CALL_RESULT.metadata` has a
  `status` of `success` or `error`, and a failed call's `error` and, when the
  service suggests one, `fix`. A call fails when strands marks its result an
  error or its JSON reports one, as the MCP gateway does for a rejected HTTP
  call. The result carries the tool's `label` too.

## 0.31

0.31 passes the shared state to working views. Nothing is removed, and the other
kaboo libraries need no change.

### New

- **Views read the shared state.** `ViewRequest.state` is the shared state as of
  the call, state effects included, so a view can render what the effects keep
  (see [Shared state](recipes/shared-state.md#show-what-a-service-holds-working-views)).

## 0.30

0.30 adds working views and actor stamps for the services agents call, and state
effects read structured results. Nothing is removed, and the other kaboo
libraries need no change.

### State effects read `structuredContent`

**Who:** state effects, with a `path` or a `mapper`, on MCP tools that return
`structuredContent`.

An effect's result is the tool's `structuredContent` when the server sends one,
and its text otherwise, parsed as JSON when it is JSON. A mapper written against
such a tool's text now receives the structured value, so the tool can answer the
model in prose and the effect in data (see
[Shared state](recipes/shared-state.md)).

### New

- **Working views.** An agent's `views:` names callables that return a `View`:
  a base rendered at the invocation's first model call and kept on the latest
  person message, where a prompt cache keeps applying, and the changes since,
  rendered at every call. A visualizer sees the dashboard it is building
  without reading it again (see
  [Shared state](recipes/shared-state.md#show-what-a-service-holds-working-views)).
- **Actor stamps.** `MCPCallMetaHook` with `stamp_actor: true` puts
  `kaboo/actor` (`agent`, `thread`, `run`) in each MCP call's `_meta`, so a
  service can attribute every change to the agent and conversation that made it
  (see [Hooks](configuration/Chapter_06.md)).

## 0.29

0.29 moves kaboo-workflows onto AG-UI's own events and state: sub-agents,
questions, approvals and a conversation's memory all use the protocol's
standard fields. Upgrade it together with kaboo-runtime 0.8 and kaboo-react
0.12; older clients don't read the new events. It needs ag-ui-strands 1.0.2 or
later:

```diff
- "ag-ui-strands>=1.0.1,<2",
+ "ag-ui-strands>=1.0.2,<2",
```

### Sub-agents are `SUBAGENT_*` events

**Who:** everyone serving through `create_agui_app`, and clients that read the
`kaboo.activity` activity.

Every agent a delegate runs streams as `SUBAGENT_STARTED`, its tagged text,
reasoning and tool events, and `SUBAGENT_FINISHED` or `SUBAGENT_ERROR` (see
[Sub-agents in a chat UI](recipes/chat-ui-activity.md)). The `kaboo.activity`
snapshots and deltas are gone, and with them the option that tuned them:

```diff
- create_agui_app("config.yaml", activity_deltas=True)
+ create_agui_app("config.yaml")
```

A structured output's schema name is in `SUBAGENT_FINISHED.metadata.outputSchema`,
a tool label in `TOOL_CALL_START.metadata.label`, the run's trace id in
`RUN_FINISHED.metadata.traceId` and each sub-agent's in
`SUBAGENT_STARTED.metadata.traceId`. `RUN_FINISHED.usage` counts every agent.

### The browser's tools replace the built-in `ask_user`

**Who:** agents with `interrupt: true` or `interrupt.ask_user`, and code that
imports `kaboo_workflows.tools.ask_user`.

A question is now a tool the browser runs, like a file request. Allow it with
`client_tools`, on any agent, delegates included, and register it in the
browser (kaboo-react's `useAskUserTool`):

```diff
  agents:
    field_agent:
-     interrupt: true
+     client_tools: [ask_user]
```

```diff
  interrupt:
    tools: [submit_report]
-   ask_user: false
```

The run ends with the call in `RUN_FINISHED.outcome.pendingToolCallIds`, and the
browser's tool message answers it. Questions are no longer interrupts; only
approvals are. See [Human-in-the-loop](workflows/human-in-the-loop.md).

### Approvals use ag-ui-strands' native interrupts

**Who:** clients that render approvals.

An approval is published by ag-ui-strands and filled in by kaboo:
`reason: "kaboo:approval"`, the call's `toolCallId` (a delegate's own call),
the delegate's `subagentRunId` and a `responseSchema`. `metadata` holds the
same fields as before. Resume entries are unchanged.

### A conversation's memory moves to `kaboo_sessions`

**Who:** hosts that store or inspect `kaboo_history` or `kaboo_session`.

```diff
- state.kaboo_history            # sub-agent transcripts
- state.kaboo_session            # a pending gate
+ state.kaboo_sessions.history   # every agent's transcript
+ state.kaboo_sessions.paused    # the paused checkpoint
+ state.kaboo_sessions.approvals # the approvals it waits on
```

A run writes it back as one `STATE_DELTA` instead of in a `STATE_SNAPSHOT`.
kaboo-runtime 0.8 keeps it on the server. Conversations stored before 0.29 go on,
but their sub-agents start without the old memory, and a pause opened before the
upgrade can't be resumed: answer waiting approvals before upgrading.

### No more `MESSAGES_SNAPSHOT`, and no continuation pause

**Who:** clients that rebuilt their transcript from `MESSAGES_SNAPSHOT`, and
hosts that pass `response_budget`.

A run no longer re-sends the whole conversation after every step, so a response
grows with its turn, not with the thread
([Response size](concepts.md#response-size)). Build the transcript from the
events, as CopilotKit does. With responses that small, the continuation pause is
gone:

```diff
- create_agui_app("config.yaml", response_budget=CONTINUATION_BUDGET)
+ create_agui_app("config.yaml")
```

`ContinuationHook`, `CONTINUATION_TYPE`, `ResponseBudget`,
`set_response_budget` and `get_response_budget` are removed, and no run pauses
with `kaboo:continuation`. Keep a host-side backstop that closes a response just
under the host's cap ([Serve on AgentCore](recipes/production-serving.md#stay-under-the-response-cap)).

### Swarm and Graph entries run on ag-ui-strands' bridge

**Who:** services whose entry is a swarm or a graph.

kaboo's own multi-agent bridge is removed. A Swarm or Graph entry streams its
nodes as steps, with their text in the main transcript, and a Graph's
`chat_output` no longer picks the one node that speaks. A delegate entry is
unaffected; see [Swarm + graph](workflows/swarm-and-graph.md).

### New

- **`client_tools`** on any agent: the browser's tools it may call, with their
  context. See [Ask the user](recipes/asking-the-user.md).
- **`state_effects`** and per-agent **`workspace`** views. See
  [Shared state](recipes/shared-state.md).
- **`render_a2ui`** for the agents allowed it, and surface actions as the
  person's turn. See [Generative UI](recipes/generative-ui.md).
- **`GET /invocations/capabilities`** answers AG-UI `AgentCapabilities`.

### Testing

**Who:** tests that read `TurnResult`.

- `TurnResult.groups` holds the sub-agent groups folded from the events, keyed
  by `subagentRunId`. The entry agent has no group (no `inlineChatOwner`), and a
  structured output is `result`, with `outputSchemaName`.
- `TurnResult.messages()` builds the transcript from what the run sent and
  streamed, instead of reading the last `MESSAGES_SNAPSHOT`.
- `TurnResult.text()` is the entry agent's reply alone.
- Answer a browser tool with `turn(tools=[...], messages=[*r.messages(), tool_message])`
  ([Testing](testing.md#browser-tools-approvals-and-resume)).

## 0.28.1

**Who:** agents with `attachments: { tool: true }` whose model opens a picture,
PDF or video with `fetch_attachment`, and code that reads that tool's result.

`fetch_attachment` now returns the file in its own result. Before, the tool
returned only text and the `ReferenceHook` added the file to the latest user
message, which is the one holding the tool's result, so the file came before
it. Bedrock refuses a tool call that isn't followed directly by its result, and
OpenAI's Chat Completions API got the file as a user message between the call
and its result, so the run failed right after the fetch. strands formats a file
in a tool result for each provider: Bedrock takes pictures, PDFs and video in
the result, and on OpenAI and Ollama pictures reach the model too.

```diff
  fetch_attachment("img_1")
- {"status": "success", "content": [{"text": "Loaded 'a.png' (image/png). It is now included in the conversation — read it directly to answer."}]}
+ {"status": "success", "content": [{"text": "Loaded 'a.png' (image/png)."}, {"image": {"format": "png", "source": {"bytes": b"..."}}}]}
```

Two providers can't show the model a file in a tool result: strands sends one
to Gemini as JSON inside the function response, and keeps a PDF inside the
tool message on OpenAI's Chat Completions API, which takes only text there. An
agent on either that has to look at files should use `attachments: { inline: true }`,
which puts them in the person's message instead.

## 0.28

kaboo-workflows moves to the AG-UI 1.0 generation of `ag-ui-protocol` and
`ag-ui-strands`, and to `mcp` 2.

### Dependencies

**Who:** apps that pin any of these packages themselves.

```diff
- "strands-agents>=1.44.0,<2.0.0",
- "mcp>=1.24.0,<2",
- "ag-ui-strands>=0.2.0,<0.3",
- "ag-ui-protocol>=0.1.19,<1",
+ "strands-agents>=1.55.0,<2.0.0",
+ "mcp>=2.0.0,<3",
+ "httpx2>=2.5.0,<3",
+ "ag-ui-strands>=1.0.1,<2",
+ "ag-ui-protocol>=1.0.0,<2",
```

Tested with strands-agents 1.61, mcp 2.1, ag-ui-strands 1.0.1 and
ag-ui-protocol 1.0.0. Approvals and questions resume exactly as before:
kaboo-workflows answers them itself rather than through ag-ui-strands' own
interrupt protocol.

Clients need no change: kaboo-runtime 0.6 and kaboo-react 0.10 work with 0.28,
and kaboo-runtime 0.7 and kaboo-react 0.11 work with 0.27. Runs now also carry
ag-ui-strands' `RAW` events, one per model call with its usage and latency.

### AG-UI activity deltas carry typed patch operations

**Who:** code that reads `ag_ui.core` events in Python, such as tests that
inspect the activity stream.

`ag-ui-protocol` 1.0 types `ActivityDeltaEvent.patch` as JSON Patch operation
models instead of dicts. What goes over the wire is unchanged; read the patch as
a client receives it:

```diff
- ops = event.patch
+ ops = event.model_dump(mode="json", by_alias=True, exclude_none=True)["patch"]
```

### Custom MCP servers get the SDK's `MCPServer`

**Who:** anyone who subclasses `kaboo_workflows.mcp.MCPServer` or sets
`server_params`.

mcp 2 renamed `FastMCP` to `MCPServer` in `mcp.server.mcpserver`, and
`_register_tools` receives that class. Its `tool()` decorator is unchanged.

```diff
- from mcp.server.fastmcp import FastMCP
+ from mcp.server.mcpserver import MCPServer as SdkMCPServer
  from kaboo_workflows.mcp import MCPServer

  class CalculatorServer(MCPServer):
-     def _register_tools(self, mcp: FastMCP) -> None:
+     def _register_tools(self, mcp: SdkMCPServer) -> None:
          @mcp.tool()
          def add(a: float, b: float) -> float: ...
```

`server_params` still reach the server's constructor, which no longer takes
`host`, `port`, `stateless_http` or `json_response`. kaboo-workflows passes the
host and port from the server's definition, and serves `streamable-http`
stateless with JSON responses as before.

### MCP clients take `httpx2`

**Who:** anyone who passes `transport_options.http_client` or
`transport_options.auth` in code, or writes their own auth for an MCP client.
YAML `auth:` settings need no change.

mcp 2 makes its HTTP requests with `httpx2`, so a client or auth you pass must
come from it. kaboo-workflows' `RelayTokenAuth`, `StaticTokenAuth` and
`M2MClientCredentialsAuth` are `httpx2.Auth` strategies now.

```diff
- import httpx
+ import httpx2

- transport_options={"http_client": httpx.AsyncClient(auth=RelayTokenAuth())}
+ transport_options={"http_client": httpx2.AsyncClient(auth=RelayTokenAuth())}
```

Other code of yours that uses the `mcp` package directly follows mcp's own 2.0
migration.

### Bedrock prompt caching settings

**Who:** Bedrock models that set `cache_prompt` or `cache_tools`.

strands deprecates both in favor of `cache_config` fields. They still work, with
a warning:

```diff
  params:
-   cache_prompt: default
-   cache_tools: default
-   cache_config: {strategy: auto}
+   cache_config: {strategy: auto, system_prompt_ttl: true, tools_ttl: true}
```

### Question `input_type` is removed in 0.29

The deprecated `input_type` and question `type` (see 0.27) still work in 0.28,
and are removed in 0.29.

## 0.27.1

**Who:** anyone who installed 0.27.0 fresh, or pins one of these packages
themselves.

0.27.0 allowed dependency versions it was never tested with, and a fresh
install picked up `ag-ui-strands` 1.0, whose own interrupt tracking refuses a
resumed run (`PENDING_INTERRUPTS`), so every approval and question failed on
resume. The ranges now stop at the versions kaboo-workflows is tested with:

```diff
- "ag-ui-strands>=0.2.0",
- "ag-ui-protocol>=0.1.19",
- "mcp>=1.24.0",
- "langfuse>=3.0.0",
+ "ag-ui-strands>=0.2.0,<0.3",
+ "ag-ui-protocol>=0.1.19,<1",
+ "mcp>=1.24.0,<2",
+ "langfuse>=3.0.0,<5",
```

`strands-agents` keeps `<2.0.0` and is tested up to 1.61. If your app pins a
newer version of one of these, pip now reports the conflict instead of
installing a combination that doesn't work.

## 0.27

Questions are multiple choice only, tool approvals gain opt-in remembered
decisions, and every answer the person can give reaches the model as approved,
denied with a reason, or skipped.

### `ask_user` asks multiple-choice questions only

**Who:** every agent with `interrupt: true` or `interrupt.ask_user`, and any
prompt that teaches the model `input_type` or free-text questions.

Every question now offers two or more options, `multiple` makes it
multi-select, and the person can always pick **Other** and answer in their own
words. The agent never lists "Other" itself; the tool strips it. A call
without enough options gets a tool error that teaches the rule, so the model
asks again with options instead of reaching the person.

```diff
- ask_user(question="What should I focus on?")
- ask_user(question="Which sectors?", input_type="checkbox", options=["B2B", "B2C"])
+ ask_user(question="What should I focus on?", options=["Revenue", "Churn", "Costs"])
+ ask_user(question="Which sectors?", options=["B2B", "B2C"], multiple=True)
```

Update prompts the same way:

```diff
  system_prompt: |
-   Use input_type "radio" when one option applies and "checkbox" when several do.
+   Ask with ask_user, offering options; set multiple when several can apply.
```

**Deprecated, removed in 0.29:** `input_type` and a question's `type` of
`radio` or `checkbox` still work, as single and multi-select, and log a
deprecation warning. `text` is refused. Question requests also still carry
`type` for kaboo-react before 0.10.

The answer reaches the model as before — a `{question: answer}` map — with a
list for multi-select and the person's own words for Other. A skipped question
returns "The person skipped this question."

### Custom requests are their own kind, not text questions

**Who:** tools that raise a `form` interrupt with a text question and a
discriminator such as `kind` or `kaboo_kind`, to make a UI show a file or data
source picker.

Raise your own request kind instead. kaboo-react renders it with the renderer
you register for that `type`, and shows a minimal card with Skip when nothing is
registered.

```diff
  response = tool_context.interrupt(
      name="request_datasources",
      reason={
-         "type": "form",
-         "kind": "datasources",
-         "kinds": kinds,
-         "questions": [{"question": reason, "type": "text"}],
+         "type": "datasources",
+         "message": reason,
+         "kinds": kinds,
      },
  )
```

A skipped request answers `{"status": "cancelled", "skipped": True}`, so a tool
that already treats `"cancelled"` as "no answer" needs no change. See
[Ask the user](recipes/asking-the-user.md).

### Only an approval runs a gated call

**Who:** clients and custom approval cards that resume tool gates.

A gated call runs only when the answer's `status` is `"approved"`. Before, any
answer other than `"cancelled"` ran it.

```diff
  resume = [{"interruptId": gate_id, "status": "resolved", "payload": {"status": "approved"}}]
- resume = [{"interruptId": gate_id, "status": "resolved", "payload": {"status": "rejected"}}]
+ resume = [{"interruptId": gate_id, "status": "resolved", "payload": {"status": "cancelled", "reason": "Use the final title"}}]
```

- **Deny** with `{"status": "cancelled", "reason"?}`. The model reads
  "Declined: <reason>".
- **Skip** with a plain AG-UI `cancelled` entry, or by sending a message. The
  model reads "Skipped: …".
- **Approve** with `{"status": "approved", "scope"?, "tool_input"?}`.

The model's wording changed: "User rejected this action." is now "Declined.",
and a call closed by a new message reads "Skipped: the person sent a message
instead of answering."

### A message sent while something waits skips it

**Who:** hosts and clients; no config change.

A run that cancels every open request and ends with a new user message — the
AG-UI form of "the person moved on" — is a new turn: the waiting calls close as
skipped, their activity cards close, and the agent answers the message. A plain
new message (no `resume`) did this already. kaboo-react 0.10 sends it for you.

### The deadline moved into `metadata`, and the agent enforces it

**Who:** agents with `interrupt.ttl_seconds`, and clients that read the AG-UI
interrupt's `expiresAt`.

The AG-UI client refuses to resume a thread, or to send anything on it, once an
open interrupt's own `expiresAt` has passed — the chat was stuck. The deadline
now travels only in `metadata.expiresAt`, and an approval answered after it does
not run.

```diff
- const deadline = interrupt.expiresAt
+ const deadline = interrupt.metadata?.expiresAt
```

Without `ttl_seconds`, approvals wait indefinitely, like questions.

### Remembered approvals (opt-in)

**Who:** anyone who wants "Allow for this chat" or "Always allow".

```yaml
interrupt:
  tools:
    - "merchant___*"
    - { name: sql___run_query, remember: once }
  skip_read_only: true
  remember: thread
```

- `tools` takes names, globs, or `{name, remember, subject}` objects.
- `skip_read_only` lets tools annotated `readOnlyHint: true` run without asking.
- `remember` is the widest scope a person may choose: `once` (the default),
  `thread` or `always`.
- `subject` is an import spec deciding what a remembered decision covers.

Wider scopes are offered only when the host remembers decisions: it sends
`forwardedProps.kaboo_grants` and the run publishes its open requests in
`kaboo_session.approvals`. kaboo-runtime 0.6 does both when given a grant store.
See [Human-in-the-loop](workflows/human-in-the-loop.md#remembered-approvals).

### Tools can ask for approval themselves (opt-in)

**Who:** anyone whose tools are generic (one tool that does many things, such
as a GraphQL `run_mutation`) and whose service already knows what each call
needs.

```yaml
interrupt:
  tool_approvals: true
```

A tool that won't run a call yet returns a `kaboo_approval` reply instead of a
result. The run pauses with an approval request carrying the tool's `request`
ID, and the tool is called once more if the person approves. The host must
tell the tool's service about the decision before the run continues
(kaboo-runtime 0.6's `onDecision`). Nothing changes until you turn it on. See
[Tools that enforce their own approvals](workflows/human-in-the-loop.md#tools-that-enforce-their-own-approvals),
including the checklist for the service.

### For hosts

- Open approval requests are published in `state.kaboo_session.approvals`,
  from both the single-agent and the Swarm/Graph adapters: `interruptId`,
  `toolCallId`, `tool`, `subject`, `scopes`, `input`, `expiresAt`, and
  `request` when a tool asked for the approval. Forward a decision with a
  `request` to that tool's service, and don't store it as a grant.
- The tool's activity entry records how a gated call was decided
  (`approval: {decision, by, scope?, reason?}`).
- The private `_build_resume_responses` helpers are replaced by one shared
  builder in `kaboo_workflows.adapters._interrupts`.
