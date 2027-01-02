# Chapter 18: Full Reference — Every Field at a Glance

[← Back to Table of Contents](README.md) | [← Previous: The Loading Pipeline](Chapter_17.md)

---

## Root Config

```yaml
version: "1"          # Optional, defaults to "1"
vars: {}              # Variable definitions (removed after interpolation)
models: {}            # Named model definitions
agents: {}            # Named agent definitions (required: at least one)
orchestrations: {}    # Named orchestration definitions
mcp_servers: {}       # Named MCP server definitions
mcp_clients: {}       # Named MCP client connections
memory: true          # Whether agents without their own memory: remember
attachments: {}       # Global reference/attachment policy (AttachmentsDef)
runtime: {}           # Runtime behavior toggles (RuntimeDef)
telemetry: {}         # OpenTelemetry export (TelemetryDef), off by default
entry: "name"         # Required: entry point agent or orchestration
log_level: "WARNING"  # Optional: DEBUG, INFO, WARNING, ERROR

# Top-level keys beginning x- are stripped before validation, like vars,
# which is what makes them usable as YAML anchor scratch pads.
```

## ModelDef

```yaml
models:
  name:
    provider: bedrock | openai | ollama | gemini | module.path:CustomModel
    model_id: "model-identifier"
    params: {}        # Provider-specific kwargs. For bedrock, client_config:
                      # {read_timeout, connect_timeout, retries: {max_attempts, mode}}
                      # sets the boto client (Chapter 2)
    context_window: null  # The model's input window in tokens; every memory:
                          # limit is a share of it. Without it, memory is kept
                          # in full and nothing is cleared
    thinking: null    # bedrock only: false | true | {effort, display}, the
                      # default for every agent on this model (Chapter 2)
```

## AgentDef

```yaml
agents:
  name:
    type: null                     # Custom factory: module.path:factory_func
    agent_kwargs: {}               # Extra kwargs for Agent() or custom factory
    model: "model_name"            # String ref to models: or inline ModelDef
    thinking: null                 # false | true | {effort, display}, laid over
                                   # the model's thinking: (Chapter 2)
    system_prompt: "..."           # System prompt string
    description: "..."             # Agent description (used in orchestration tools)
    tools: []                      # List of tool spec strings
    hooks: []                      # List of HookDef objects or import path strings
    mcp: []                        # List of MCP client names
    tool_labels: {}                # Tool name -> display label mapping
    conversation_manager: null     # ConversationManagerDef
    stream: null                   # {group, title} — how this agent's output is
                                   # labelled in the event stream (Chapter 15)
    interrupt: null                # InterruptDef (below), or true for the defaults:
                                   # {tools: [], ask_user: true}
    memory: null                   # true/false, or a MemoryDef (below); unset, the
                                   # root memory: decides, with the default limits
    attachments: null              # none | reference | inline | bool | {enabled, inline}
    output_schema: null            # Import path to a Pydantic model the agent must
                                   # return (module.path:Model)
```

## InterruptDef

```yaml
agents:
  name:
    interrupt:
      tools: []                    # Tools that wait for the person's approval before
                                   # running: names, fnmatch globs, or objects:
                                   #   {name, remember: once | thread | always,
                                   #    subject: module.path:fn}
      skip_read_only: false        # Let tools annotated readOnlyHint: true run
      remember: once               # Widest decision a person may make:
                                   # once | thread | always
      ask_user: true               # Grant the built-in multiple-choice ask_user
      ttl_seconds: null            # Approval deadline (metadata.expiresAt), enforced
                                   # by the agent; null waits indefinitely
      tool_approvals: false        # Let tools ask for approval themselves with a
                                   # kaboo_approval reply
```

Scopes wider than `once` are offered only when the host remembers decisions
(`forwardedProps.kaboo_grants`). See
[Human-in-the-loop](../workflows/human-in-the-loop.md#approving-tool-calls), and
[Tools that enforce their own approvals](../workflows/human-in-the-loop.md#tools-that-enforce-their-own-approvals)
for `tool_approvals`.

## MemoryDef

```yaml
agents:
  name:
    memory:                        # Shares are of the model's context_window
      enabled: true                # Remember across turns of the conversation
      group: null                  # Shared memory bucket (default: the agent's path)
      compact_at: 0.7              # Between runs, compact once memory passes this share
      compact_to: 0.5              # ...summarising down to this share (with summarize_model)
      keep_recent_turns: 8         # Newest turns, never masked or summarised (>= 1)
      in_turn_clear_at: 0.85       # Within a run, clear old tool results from what the
                                   # model is sent past this share (Chapter 8)
      summarize_model: null        # A name under models:; without it compaction only masks
      keep_tools: []               # Tools whose results are never cleared or masked
      min_chars: 1500              # Shorter results are never cleared or masked
```

`0 < compact_to < compact_at <= 1` and `0 < in_turn_clear_at <= 1`. A model
without `context_window` keeps memory in full and clears nothing. A delegate
orchestration's forked agent remembers exactly as its `entry_name` agent's
`memory:` says. See [Memory](../workflows/memory.md).

## AttachmentsDef

```yaml
attachments:
  default: reference | none        # Baseline for agents without their own attachments:
  tool: true                       # Expose list_references / fetch_attachment tools
  base_url: null                   # Origin for the host's own attachment routes
  authorization: null              # forwarded_props:<key> | env:<VAR> (own-origin only)
  content_url_template: null       # e.g. /attachments/{id}/content — upgrades
                                   # attachment-kind object refs to fetchable transport
```

Per-agent override on `AgentDef.attachments` (shorthands normalize to `{enabled, inline}`):

```yaml
agents:
  vision:
    attachments: inline            # manifest + inline media (ContentBlocks)
  researcher:
    attachments: reference         # manifest only (inherits if omitted)
  writer:
    attachments: none              # excluded from references
```

## RuntimeDef

```yaml
runtime:
  persist_session_state: true        # Carry pending interrupts on the AG-UI state
                                     # channel, so an approval survives a restart
                                     # (Chapter 7). Disable only when the AG-UI
                                     # endpoint is exposed straight to a browser.
  allow_invocation_overrides: false  # DEPRECATED — apply forwardedProps.agent_config
                                     # (system_prompt / model_id) per invocation.
                                     # Submit a config instead (Chapter 13).
```

## TelemetryDef

```yaml
telemetry:
  enabled: false                   # Opt in; KABOO_TELEMETRY_ENABLED overrides
  service_name: kaboo-workflows    # OTel service name
  console: false                   # Also export spans to stdout
  sample_ratio: 1.0                # 0.0-1.0
  trace_attributes: {}             # Static attributes on every span
  otlp:
    endpoint: null                 # Falls back to KABOO_OTLP_ENDPOINT / OTEL_*
    headers: null                  # Falls back to KABOO_OTLP_HEADERS / OTEL_*
```

Telemetry is initialised once per process, first call wins, so it is not
something a per-run submitted config can change.

## HookDef

```yaml
hooks:
  # Inline object form
  - type: module.path:ClassName    # or ./file.py:ClassName
    params: {}                     # Constructor kwargs

  # String shorthand (no params)
  - module.path:ClassName
```

## ConversationManagerDef

```yaml
conversation_manager:
  type: strands.agent:SlidingWindowConversationManager
  params: {}                       # Constructor kwargs (window_size, etc.)
```

## MCPServerDef

```yaml
mcp_servers:
  name:
    type: ./server.py:create       # Factory function: module.path:func or ./file.py:func
    params: {}                     # Forwarded to factory (port, host, etc.)
```

## MCPClientDef

```yaml
mcp_clients:
  name:
    # Exactly one of:
    server: "server_name"          # Reference to mcp_servers entry
    url: "https://..."             # External MCP server URL
    command: ["cmd", "arg"]        # Stdio subprocess command

    transport: null                # Override: "streamable-http" | "sse" | "stdio"
    params: {}                     # Forwarded to strands MCPClient
                                   # (prefix, startup_timeout, tool_filters)
    transport_options: {}          # Transport-specific options. Declare once per
                                   # client — a second block silently replaces it.
    tool_labels: {}                # Tool name -> display label (agent labels win)
    auth: null                     # Outbound auth; "relay" shorthand expands to the
                                   # block below. Not valid with command:.
```

### MCPClientAuthDef

```yaml
    auth:
      type: relay | m2m | static
      params:
        header: Authorization      # One name, or a list to send the token twice
        scheme: Bearer             # "" sends the raw value
        # relay:  token
        # static: token (required)
        # m2m:    token_url, client_id, client_secret, scope, audience, extra
```

`relay` resolves the caller's identity from the request context, so it only
works when clients are resolved per run. See [Chapter 9](Chapter_09.md).

## DelegateOrchestrationDef

```yaml
orchestrations:
  name:
    mode: delegate
    entry_name: "agent_name"       # Agent blueprint to fork
    connections:
      - agent: "target_name"      # Agent or orchestration name
        description: "..."         # Tool description for LLM
    hooks: []                      # Additional hooks
    agent_kwargs: {}               # Override agent kwargs (merged)
```

## SwarmOrchestrationDef

```yaml
orchestrations:
  name:
    mode: swarm
    agents: [agent1, agent2]       # Participating agents
    entry_name: "agent1"           # Starting agent
    chat_output: null              # Member agent whose text becomes the reply
    max_handoffs: 20               # Max handoffs
    max_iterations: 20             # Max iterations
    execution_timeout: 900.0       # Total timeout (seconds)
    node_timeout: 300.0            # Per-agent timeout (seconds)
    hooks: []                      # Swarm-level hooks
```

## GraphOrchestrationDef

```yaml
orchestrations:
  name:
    mode: graph
    entry_name: "start_node"       # Node with no incoming edges
    chat_output: null              # Node whose text becomes the reply
    edges:
      - from: "node_a"
        to: "node_b"
        condition: null            # Optional: ./file.py:func or module:func
    max_node_executions: null      # Safety cap for loops
    execution_timeout: null        # Total timeout (seconds)
    node_timeout: null             # Per-node timeout (seconds)
    reset_on_revisit: false        # Reset agent state on revisit
    hooks: []                      # Graph-level hooks
```

## create_agui_app

```{.python notest}
create_agui_app(
    config_path,                    # Base config. With session_config_key set, the
                                    # layer every submitted config merges over.
    endpoint="/invocations",
    ping_path="/ping",
    cors_origins=None,              # Defaults to ["*"]
    cors_allow_credentials=True,
    auth=None,                      # Inbound verifier -> Principal (raise to reject)
    session_config_key=None,        # forwardedProps key carrying this run's config.
                                    # None serves config_path alone.
    allowed_mcp_hosts=None,         # Hosts a submitted mcp_client URL may point at
)
```

`session_config_key` changes the shape of the service, not just a setting: each run gets its own agents, orchestration, entry and MCP client sessions, released when its stream ends. See [Chapter 13](Chapter_13.md) for the merge rules and [Chapter 17](Chapter_17.md) for the pipeline.

---

[Next: Chapter 19 — Attachments & Multimodal →](Chapter_19.md)

**Bonus**: [Quick Recipes →](Quick_Recipes.md)
