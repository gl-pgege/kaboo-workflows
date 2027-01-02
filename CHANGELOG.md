# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
## v0.39.1 (2027-01-02)

### Fix

- **A new message while an approval waits no longer breaks the conversation.** The message goes in the same
  model message as the results that close the skipped calls, and the run's context (`ContextHook`) was put at the
  start of it, before the results; Bedrock refuses a call whose results don't come first, so that turn and every
  later one failed. The context now follows the results a message opens with.

## v0.39.0 (2027-01-02)

Upgrade together with kaboo-runtime 0.13, kaboo-react 0.17 and kaboo-workspace 0.6. See docs/upgrading.md#039.

### BREAKING CHANGE

- **Every agent keeps its own memory, kept by the host.** The host hands every agent's memory to each run in the
  hidden state key `kaboo_memory`; the run sends each change back as it happens (`kaboo.memory` events), and builds
  the entry agent fresh from its memory every run. ag-ui-strands' transcript replay is off: history is never rebuilt
  from the client's messages, and only messages no memory has taken in are read. `kaboo_sessions` keeps only
  `approvals` and `paused.delegates`; `kaboo_sessions.history`, the paused-messages checkpoint and `WindowOnStart` are
  gone.
- **`memory:` replaces `history:` and `context.clear_tool_results:`**, with limits as shares of the model's new
  `context_window`: compact between runs past `compact_at` (0.7) down to `compact_to` (0.5), never the last
  `keep_recent_turns` (8), and clear old tool results within a run past `in_turn_clear_at` (0.85). Every agent
  remembers by default (`memory: true`). A model without `context_window` keeps memory in full. A config that still
  sets `history:` or `context:` fails, naming the replacement.
- **Session managers are removed** (`session_manager:` at every level fails, naming the replacement);
  `load_session` takes no `session_id`; the manifest drops its session-manager entries; example 04 is gone.
- **`runtime.persist_session_state` is removed**: what an agent waits on is part of its memory.
- **A new message while a question or approval waits is skipped on the server**, in the same run: open calls are
  closed as skipped (answers already given kept, a paused delegate's open call too), the results close the chat's
  cards, and `kaboo.skipped {interruptIds}` names the interrupts.
- A resume that matches nothing the agent waits on fails with `RESUME_NO_SESSION`.
- Every agent gets strands' `NullConversationManager` unless its config names one (strands' default trimmed to 40
  messages).
- strands-agents 1.69 and ag-ui-strands 1.2.1 or later.

### Feat

- **Stop:** `forwardedProps.kabooCancel` on a request for the thread stops its running agent cleanly
  (`agent.cancel()`); the run ends as usual, with its memory.
- Compaction's summarizer tokens count in the run's `RUN_FINISHED.usage`.
- Memory is written back on every ending (finished, error event, exception); a run that fails keeps what it had.

## v0.38.0 (2027-01-02)

### BREAKING CHANGE

- the entry agent no longer sees attached files by itself. ag-ui-strands used
to fetch every file part in the messages and hand the bytes to the entry agent
whatever its `attachments:` said (so a `reference` or `none` agent saw them, and
a file-only message whose file couldn't be fetched failed with
MEDIA_RESOLUTION_FAILED). The run now works on a copy whose file parts are
notes, `[Attached file: <name>]`, and files reach a model only through the
references: the manifest, the media once for the newest message (`inline`), or
`fetch_attachment`. To keep an entry agent looking at files, give it
`attachments: inline`. `install_agui_strands_fetch` is removed. See
docs/upgrading.md#038.
- a paused run's checkpoint (`kaboo_sessions.paused`) carries the entry
agent's messages, and a process that never ran the thread resumes from them.
An approval paused by an older version has no messages in its checkpoint, so it
can be resumed only by the process that paused it; after a restart it must be
asked again.

### Feat

- **references**: `attachments:` is the only way files reach a model; earlier messages' files are no longer re-sent every turn

### Fix

- **sessions**: an approval resumed after a restart or on another replica resumes from the agent's own messages saved at the pause, not a rebuild of the client's transcript; with ag-ui-strands 1.2.1, which leaves an unanswered tool call out of that rebuild, the resumed run failed ("toolResult blocks exceed toolUse blocks")

## v0.37.1 (2027-01-01)

### Fix

- **references**: a document block's name is one Bedrock accepts (letters, digits, single spaces, hyphens, parentheses and square brackets), so a file such as `product-catalog.xlsx` sent inline no longer fails the whole turn with a ValidationException; the real name still reaches the model through the manifest

## v0.37.0 (2026-12-29)

### Feat

- **hooks**: a tool can label its own result: an MCP tool's `structuredContent.kaboo_step.label` (for example `Looking up products` for one computer command) becomes the step's `tool_label` and the result's `label` metadata, in place of the tool's fixed label; strands keeps `structuredContent` beside the result, so the model never sees it

## v0.36.0 (2026-12-28)

### Feat

- **hooks**: a `kaboo_approval` reply's `kind` (for example `tool-call` or `script-run`) and `card` (what the service built for the person to see, up to 64 KB) are kept and passed with the approval interrupt, so the UI can show a script card listing what a whole command will change; replies without them are unchanged

## v0.35.2 (2026-12-26)

### Fix

- **hooks**: drop thinking that ends an assistant message before the model sees it, so a reply that stopped for a tool call it never wrote no longer makes Bedrock refuse that turn and every later one (released in 0.34.6 from a branch, missing from 0.34.7 to 0.35.1)

## v0.35.1 (2026-12-26)

### Changed

- **release**: published by GitHub Actions with PyPI Trusted Publishing when main has a version PyPI doesn't; no code changes

## v0.35.0 (2026-12-16)

### Fix

- **references**: Office files (xlsx, xls, docx, doc) reopen with fetch_attachment on later turns
- **fetching**: the ag-ui-strands fetch shim accepts ag-ui-strands 1.2's policy and budget arguments

## v0.34.7 (2026-12-15)

### Fix

- **sessions**: write a paused conversation back even when it holds pictures

## v0.34.6 (2026-12-15)

Published to PyPI separately, from a working tree; not tagged in git.

## v0.34.5 (2026-11-07)

### Fix

- **models**: turn thinking off on Claude Sonnet 5.5 with between_tools

## v0.34.4 (2026-11-03)

### Fix

- **hooks**: fail a call whose reply says ok false, and one the adapter closes
- **hooks**: stream a tool reply whole, naming its images inside the JSON

## v0.34.3 (2026-11-01)

### Fix

- **context**: keep the run context on the question across a hook's resume

## v0.34.2 (2026-10-31)

### Fix

- **context**: give every A2UI context item only to the agents allowed render_a2ui

## v0.34.1 (2026-10-29)

### Fix

- **context**: count images and documents at a fixed cost when estimating tokens

## v0.34.0 (2026-10-27)

### Feat

- **agui**: give the entry agent's tool results their status
- **mcp**: share one session among a run's clients that connect alike
- **agui**: let a browser action answer at once so the run goes on
- **context**: clear old tool results a step of turns at a time
- **context**: put the working view's changes after the prompt's cache point

### Fix

- **agui**: apply the entry agent's window as each run starts

## v0.33.0 (2026-10-26)

### Feat

- **testing**: let a scripted tool step talk and reason before its call

### Fix

- **agui**: let each agent extend only its newest message

## v0.32.0 (2026-10-26)

### Feat

- **subagents**: give sub-agent tool results valid JSON previews and their status

## v0.31.0 (2026-10-25)

### Feat

- **views**: give working views the shared state

## v0.30.0 (2026-10-25)

### Feat

- working views, actor stamps on MCP calls and structured results for state effects

## v0.29.0 (2026-10-24)

### BREAKING CHANGE

- the kaboo.activity snapshots and deltas, the built-in
ask_user and interrupt.ask_user, the kaboo_history and kaboo_session state
keys, the continuation pause (ContinuationHook, response_budget), the
activity_deltas option and kaboo's own Swarm and Graph bridge are removed.
Clients read SUBAGENT_* events, register browser tools and answer approvals
from native interrupts. Requires ag-ui-strands 1.0.2 or later; upgrade
together with kaboo-runtime 0.8 and kaboo-react 0.12. See docs/upgrading.md.

### Feat

- carry sub-agents, questions, approvals and memory on AG-UI's own events
- stream each sub-agent as SUBAGENT_STARTED, SUBAGENT_FINISHED or
SUBAGENT_ERROR, with its text, reasoning and tool events tagged by
subagentRunId, and its result, usage, tool labels, output schema name and
trace id in the events' standard fields
- client_tools let any agent, delegates included, call tools the browser
runs, such as ask_user and request tools; the run ends with the calls in
RUN_FINISHED.outcome.pendingToolCallIds and the browser's tool messages
answer them
- approvals are ag-ui-strands' native interrupts, with a responseSchema
- keep every agent's transcript and pending state in the server-owned
kaboo_sessions state through a Strands session repository
- state_effects write tool results into a shared workspace as
STATE_DELTA, and each agent reads its own workspace view
- render_a2ui for the agents allowed it, with a surface's actions
arriving as the person's next turn
- GET /invocations/capabilities answers AG-UI AgentCapabilities

### Perf

- stop re-sending the whole transcript as MESSAGES_SNAPSHOT after every
step, so a response grows with its turn rather than with the thread

## v0.28.4 (2026-10-19)

### Fix

- keep an answered gate answered when a hook sends the agent back

## v0.28.3 (2026-10-19)

### Fix

- give each conversation its own agents
- track a delegate coordinator's own tool calls like a plain entry's
- let calls to a busy delegate take turns

## v0.28.2 (2026-10-19)

### Fix

- record every run that streams into an activity group

## v0.28.1 (2026-10-16)

### Fix

- return fetched files in fetch_attachment's result

## v0.28.0 (2026-10-14)

### BREAKING CHANGE

- requires ag-ui-protocol 1.x, ag-ui-strands 1.x, mcp 2 and
strands-agents 1.55+. Custom MCPServer subclasses receive
mcp.server.mcpserver.MCPServer instead of FastMCP, and an http_client or
auth passed to an MCP transport must come from httpx2. See
docs/upgrading.md.

### Feat

- move to the AG-UI 1.0 generation and mcp 2

### Fix

- keep ag-ui-strands from warning on every approval and question

## v0.27.1 (2026-10-14)

### Fix

- cap dependencies at the versions kaboo-workflows is tested with

## v0.27.0 (2026-10-14)

### BREAKING CHANGE

- ask_user refuses free-text questions with a tool error the
model corrects. Only an explicit approval runs a gated call; denials, skips,
expired and unaddressed requests are cancellations. An approval deadline
travels in the interrupt's metadata.expiresAt, not AG-UI's own expiresAt, and
the agent enforces it. Custom request kinds are their own reason type. See
docs/upgrading.md.

### Feat

- opt-in approvals, tool-requested approvals and multiple-choice questions

## v0.26.0 (2026-10-12)

### Feat

- **testing**: ship ScriptedModel and Pipeline, and document how to use the library

### Fix

- **config**: resolve a relative output_schema path from the config file

## v0.25.2 (2026-10-09)

### Fix

- **hooks**: restore a carried gate only on a resume

## v0.25.1 (2026-10-09)

### Fix

- **hooks**: stream a tool's attachment names, never their data

## v0.25.0 (2026-10-09)

### Feat

- **hooks**: unpack media a tool returns as data into media blocks

### Fix

- **hooks**: type the attachments hook against strands' tool result types

## v0.24.0 (2026-10-08)

### Feat

- **auth**: stamp run context headers on relayed MCP calls

## v0.23.0 (2026-10-07)

### Feat

- **engine**: cache Bedrock conversations and write memory summaries off the critical path

## v0.22.1 (2026-10-07)

### Fix

- **context**: join a split transcript's turns before every model call

## v0.22.0 (2026-10-06)

### Feat

- **models**: thinking as a model default and a per-agent override

## v0.21.6 (2026-10-05)

### Fix

- **context**: leave an agent's own calls alone, and never open a message with a cache point

## v0.21.5 (2026-10-05)

### Fix

- **agui**: count cache writes in a run's cache hit rate

## v0.21.4 (2026-10-05)

### Fix

- **context**: leave out the structured copy strands keeps of an MCP result

## v0.21.3 (2026-10-05)

### Fix

- **context**: keep or clear a batch of parallel results as one turn

## v0.21.2 (2026-10-05)

### Feat

- **history**: let a Bedrock sub-agent read its memory from the cache — an agent seeded with memory on a `BedrockModel` without `cache_config` sends its model a `cachePoint` after the last loaded message, so every later turn of the call reads the memory from the prompt cache; cache points are never written back, and run usage (`usageByRun`) gains `cacheHitRate` for a run that used the cache
- **history**: summarise a masked memory that outgrows its budget — `history.summarize_over` (tokens) with `summarize_model` folds the oldest calls into one leading pair, "Summary of your earlier work in this conversation", keeping the newest calls that fit and copying `To remember` blocks verbatim; a failed summary writes back the masked memory
- **history**: write back a masked copy of a sub-agent's memory — `history.keep: masked` writes back each finished call with its brief, text, tool calls and report but without its tool results or reasoning, keeps a call paused on an interrupt whole, masks a memory stored in full when it loads, and leaves the run's own transcript whole
- **context**: clear old tool results once a call's input grows — `context.clear_tool_results` (`trigger`, `keep_last`, `min_chars`, `keep_tools`) replaces older results in the copy sent to the model with `Result cleared (<tool>, <ids>): call it again to see it.`, never a delegate's report, and the same way on every later call
- **context**: show a model the calls it cannot make as notes — a `toolUse` for a tool the running agent lacks, in the chat or in loaded memory, reaches its model as `Earlier step (<tool>, a tool you don't have): asked …; returned …`; the chat, `MESSAGES_SNAPSHOT` and written-back history keep the original calls. Requires strands-agents 1.44 or later
- **models**: give a bedrock model's client its configured timeouts — `params.client_config` (`read_timeout`, `connect_timeout`, `retries: {max_attempts, mode}`) becomes the model's `boto_client_config`, checked when the config loads; an unset `read_timeout` keeps strands' 120 seconds

### Fix

- **history**: give a forked delegate entry its entry agent's memory — a delegate orchestration's fork, such as `analyze_sql` forking `sql_analyst` with `history: {group: sql}`, now reads and writes the transcript its entry agent's `history:` names

### Refactor

- **hooks**: group the transcript transforms by what they do

## v0.21.1 (2026-10-02)

### Fix

- **tools**: hand a structured delegate's output back to its parent — a delegate with an `output_schema` whose final message holds only the forced structured-output tool call now returns that output as JSON text instead of an empty result
- **agui**: give a later delegation to the same group its own activity group — a start whose `toolCallId` differs from the existing group's moves that group, and every group nested under it, to `<group>@<toolCallId>` and opens the group afresh, so the new inline card binds instead of staying on "Loading…"; a resume of the same delegation still reuses its group

## v0.21.0 (2026-09-20)

### BREAKING CHANGE

- a group's `timeline` tool entries carry `toolUseId` instead
of an embedded `tool`, the `tokens` field is gone, and activity arrives as one
`ACTIVITY_SNAPSHOT` per response followed by `ACTIVITY_DELTA` patches. Clients
reading `timeline[].tool` or `tokens` need kaboo-react 0.9 or later, which
resolves the reference and applies the patches. Pass `activity_deltas=False`
to `create_agui_app` to keep sending snapshots.

### Feat

- **agui**: continue a run that outgrows one response
- **agui**: stop re-sending the activity tree on every change

## v0.20.0 (2026-09-11)

### BREAKING CHANGE

- the `obo` MCP auth strategy and `OBOTokenAuth` are gone.
`build_auth("obo", ...)` now raises ValueError, and `type: obo` fails config
validation.

### Feat

- **auth**: remove the obo strategy

## v0.19.0 (2026-08-26)

### Feat

- send an outbound token in several headers

## v0.18.0 (2026-08-20)

### Feat

- ``obo`` auth exchanges the inbound user token for a workload access token itself when given ``workload_name``, so an agent whose runtime does not hand one in can still reach ``GetResourceOauth2Token``
- ``obo`` auth forwards ``custom_parameters`` to the token exchange, which is what makes an Entra ID credential provider's ``requested_token_use=on_behalf_of`` a configuration value rather than a library change

### Fix

- ``obo`` auth always sends ``scopes``, which the AgentCore API declares required; omitting it failed the call for any client that configured no scopes

## v0.17.7 (2026-08-20)

### Fix

- cold resume drops the client's replayed tool-result message for the interrupts being resumed, so strands' own resolution supplies the single authoritative toolResult instead of Bedrock rejecting the turn for having more toolResult than toolUse blocks

## v0.17.6 (2026-08-17)

### Feat

- eval report lines include a ``trajectory`` array with per-call agent attribution (agent, name, status, kind)

## v0.17.5 (2026-08-16)

### Fix

- eval run capture records the entry agent's own tool calls (from the AG-UI stream) alongside sub-agent activity, deduplicating delegations that surface on both channels

## v0.17.4 (2026-08-16)

### Fix

- eval runs parse ``state.kaboo_references`` like the server path, so item-supplied datasource references reach the ReferenceHook and reference tools
- form-interrupt mapping tolerates question entries without a ``question`` key instead of raising ``KeyError``

## v0.17.3 (2026-08-16)

### Fix

- Langfuse eval push uses ``dataset.run_experiment`` so runs appear as v4 experiments

## v0.17.2 (2026-08-16)

### Fix

- Langfuse eval push uses the v4 observation + dataset-run-item APIs (``DatasetItem.run`` was removed)

## v0.17.1 (2026-08-16)

### Fix

- register the ``run_succeeded`` eval scorer (class existed, ``build_scorer`` did not)

## v0.17.0 (2026-08-16)

### Feat

- first-class evaluation — OTel tracing, feedback trace ids, golden-dataset eval runner

## v0.16.0 (2026-08-12)

### Feat

- capture cache reads and dollar cost in AGENT_COMPLETE usage

## v0.15.3 (2026-08-11)

### Fix

- make the end-of-run activity flush deterministic

## v0.15.2 (2026-08-11)

### Fix

- flush queued activity before the terminal run event

## v0.15.1 (2026-08-11)

### Fix

- count the entry agent's token usage in the run rollup

## v0.15.0 (2026-08-11)

### Feat

- accumulate token usage into activity snapshots
- escape literal dollar-brace in config interpolation
- configurable timeout for streamable-http MCP transports

## v0.14.0 (2026-08-09)

### Feat

- **adapters**: runtime-submitted workflow configs — `create_agui_app(session_config_key="workflow_config")` reads each run's own YAML from `forwardedProps` and builds that run's agents, orchestration, entry and MCP client sessions, releasing them when the stream ends. One process now serves many workflows, and editing one takes effect on the next turn with no restart and no file on disk. `allowed_mcp_hosts=` bounds what a submitted config may connect to
- **config**: session overlay merge — `load_session_config(base_raw, overlay)` layers a submitted config over the service's base: `agents` / `orchestrations` / `entry` are replaced, `models` / `mcp_clients` are unioned with the overlay winning a clash, singletons are last-wins, `mcp_servers` and `command:` clients are rejected. The two halves of `load_config` are now separately available as `parse_config_sources` (parse once at boot, keep raw) and `validate_raw_config`
- **runtime**: pending human-in-the-loop interrupts survive a restart with no store to configure — the open gate travels on the AG-UI state channel under `kaboo_session` beside `kaboo_history`, and is restored onto whichever agent serves the resume, including a cold one. On by default; disable with `runtime.persist_session_state: false` when the AG-UI endpoint is exposed straight to a browser
- **mcp**: `MCPLifecycle.start(pin_clients=False)` and `resolve_run_clients(config, infra)` for client sessions owned by a run rather than the process. `MCPClientError: the client session is not running` stops being possible rather than being retried, and `relay` / `obo` auth becomes reachable because the client starts inside the request

### Fix

- **config**: a raw YAML string is no longer probed as a filesystem path. A submitted config over the OS filename limit raised `ENAMETOOLONG`, and one containing a URL was reported as a missing file

### Deprecated

- **runtime**: `runtime.allow_invocation_overrides` and `forwardedProps.agent_config` (`system_prompt` / `model_id`), removed in 0.15.0. A submitted config expresses both, plus the structure they could not reach. Migrating:

  ```python
  # Before — the host projects two fields onto a fixed workflow.
  app = create_agui_app("config.yaml")             # runtime.allow_invocation_overrides: true
  forwarded_props = {"agent_config": {"system_prompt": prompt, "model_id": model}}

  # After — the host submits the workflow.
  app = create_agui_app("config.yaml", session_config_key="workflow_config")
  forwarded_props = {"workflow_config": f"agents:\n  assistant:\n    model: {model}\n    system_prompt: |\n      {prompt}\nentry: assistant"}
  ```

  Keep shared `models:` and `mcp_clients:` in `config.yaml`; the overlay references them by name.

## v0.13.0 (2026-08-02)

### Feat

- **context**: `forwarded_props` is now first-class — the AG-UI request's `forwardedProps` (the host's per-run side channel: run-scoped credentials, tenant context, per-run agent config) is bound per request and readable anywhere via `get_forwarded_props()`; every agent also receives a copy in its state (`ForwardedPropsHook`)
- **attachments**: pluggable, optionally-authorized reference fetching — all attachment URL fetches funnel through `fetch_reference_bytes`; configure `attachments.base_url` / `authorization` (`forwarded_props:<key>` or `env:<VAR>`, applied strictly to own-origin URLs) or register a custom `ReferenceFetcher` via `set_reference_fetcher`; ag-ui-strands' entry-message media fetching is routed through the same funnel (gaining the scheme guard and 25 MB cap)
- **attachments**: `content_url_template` — object references of kind `"attachment"` with a `meta.url` (or a synthesizable one) are upgraded to fetchable attachment transport, so `fetch_attachment` works on every turn, not only the first
- **runtime**: config-gated per-invocation agent overrides — `runtime.allow_invocation_overrides: true` applies `forwardedProps.agent_config` (`system_prompt` / `model_id`) to the executing per-thread agent before each invocation, letting one runtime process serve many host-defined agent types
- **models**: the `openai` provider now defaults `client_args.timeout` to 180s and `max_retries` to 2, so a stalled provider/router connection fails visibly instead of hanging a run forever; user-supplied values always win

## v0.12.0 (2026-07-23)

### Feat

- **hooks**: MCPCallMetaHook — per-call MCP `_meta` stamping (per-request credentials and `toolCallId` correlation on shared MCP clients)
- **hooks**: `interrupt.ttl_seconds` — tool-gate interrupts carry an `expiresAt` ISO-8601 timestamp (AG-UI `Interrupt.expiresAt`) for client countdowns and server-side expiry
- **hooks**: tool-gate approvals accept an edited `tool_input` in the resume payload (AG-UI `approveWithEdits`) — the gated call executes with the user's arguments
- **multiagent**: per-thread interrupt-state isolation on shared Swarm/Graph orchestrators — a gate paused on one conversation is parked per thread and can no longer be observed or clobbered by runs on another; orchestrator runs are serialized (single-flight)

### Fix

- **multiagent**: swarm/graph interrupt descriptors now carry `toolCallId` and `expiresAt` — the mapper is shared with the single-agent path instead of a drifting copy

## v0.11.0 (2026-07-14)

### Feat

- **auth**: pluggable inbound and outbound MCP authentication

## v0.10.0 (2026-07-13)

### Feat

- **references**: configurable attachments & multimodal references

## v0.9.0 (2026-06-22)

### Feat

- **tools**: add serialize_multiagent_result (#62)

### Fix

- **events**: rename error event data key from message to text (#63)

## v0.8.0 (2026-06-22)

### Feat

- **events**: make session id explicit in event stream (#61)

## v0.7.0 (2026-06-21)

### Feat

- **hooks**: include text and message in AGENT_COMPLETE event (#60)

## v0.6.0 (2026-06-20)

### BREAKING CHANGE

- Renamed `complete` event type to` agent_complete`. Any client, integration, or custom hook relying on the `complete` or `COMPLETE` event type must be updated to use `agent_complete` / `AGENT_COMPLETE` instead.

### Fix

- **manifest**: add delegate orchestration entry agent to agents collection

### Refactor

- **events**: rename complete event type to agent_complete

## v0.5.0 (2026-05-24)

### Feat

- **events**: add SESSION_START and SESSION_END lifecycle events (#47)

## v0.4.0 (2026-05-23)

### Feat

- **event_publisher**: Surface agent interrupts as stream events
- **converters**: replace native tool_calls deltas with completed details blocks (#45)

### Fix

- **session-manager**: eliminate session manager double-folder bug (#44)

## v0.3.0 (2026-05-20)

### Feat

- **tools**: preserve full message content across delegation boundary

## v0.2.0 (2026-04-12)

### Feat

- **renderers**: add `typewriter_delay` parameter to `AnsiRenderer` (#28)

## v0.1.2 (2026-03-27)

### Fix

- **tools**: support legacy strands module-based tool pattern (#14)
- add Windows path support (#13)
- align strands-agents version constraint in extras with main dependency (#10)

## v0.1.1 (2026-03-24)

### Fix

- use absolute URL for logo image in README (#8)

## v0.1.0 — 2026-03-23

Initial public release of **kaboo-workflows** — declarative multi-agent orchestration for [strands-agents](https://github.com/strands-agents/harness-sdk).

### Added

- **YAML-first configuration** — define models, agents, tools, hooks, MCP servers, and orchestration topology in a single YAML file
- **Full YAML power** — environment variable interpolation (`${VAR:-default}`), anchors (`&ref` / `*ref`), `x-` scratch-pad keys, and multi-file config merging
- **Multi-model support** — Bedrock, OpenAI, Ollama, Gemini; swap provider with one line
- **MCP servers & clients** — launch local Python servers, connect to remote HTTP endpoints, or spawn stdio subprocesses; lifecycle management with startup ordering, readiness polling, and graceful shutdown
- **Orchestration modes** — Delegate (agent-as-tool), Swarm (peer handoffs), Graph (DAG pipelines) — arbitrarily nestable
- **Event streaming** — unified async event queue across any orchestration depth (tokens, tool calls, handoffs, completions)
- **Session persistence** — file, S3, or Bedrock AgentCore Memory backends; agents remember across restarts
- **Custom agent factories** — plug in your own `Agent` subclass or factory via the `type:` key
- **Hooks** — lifecycle callbacks (`before_invoke`, `after_invoke`, etc.) declared in YAML and implemented in Python
- **`load()` API** — single entry point that resolves, validates, and wires the full agent system; returns plain `strands` objects with no wrappers

### Contributors

- [@galuszkm](https://github.com/galuszkm) — initial design and implementation
