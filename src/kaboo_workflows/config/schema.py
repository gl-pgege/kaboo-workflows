"""Pydantic models for YAML configuration validation.

Pure data models — no runtime imports (Agent, MCPClient, etc.).
Validation catches user errors at parse time with clear messages.

Key Features:
    - Discriminated union for orchestration modes (delegate, swarm, graph)
    - Cross-section name collision detection via joint namespaces
    - Reference field descriptors for automated name sanitization
    - Inline and named model/hook resolution
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

SESSION_MANAGER_REMOVED = (
    "session_manager was removed in 0.39: an agent's memory is kept by the host "
    "(kaboo-runtime) and handed to each run; remove this key. "
    "See docs/upgrading.md#039"
)


def _reject_session_manager(data: Any) -> Any:
    """Fail a config that still sets the removed ``session_manager:`` key."""
    if isinstance(data, dict) and "session_manager" in data:
        raise ValueError(SESSION_MANAGER_REMOVED)
    return data


class BedrockRetriesDef(BaseModel):
    """botocore retry settings for a Bedrock model's client."""

    model_config = ConfigDict(extra="forbid")

    max_attempts: int | None = Field(default=None, ge=0)
    mode: Literal["legacy", "standard", "adaptive"] | None = None


class BedrockClientConfigDef(BaseModel):
    """The ``params.client_config`` a Bedrock model may carry.

    Converted to a botocore ``Config`` and passed to strands ``BedrockModel`` as
    ``boto_client_config``. Timeouts are in seconds. A ``read_timeout`` left
    unset keeps strands' Bedrock default (120) rather than botocore's (60).
    """

    model_config = ConfigDict(extra="forbid")

    read_timeout: float | None = Field(default=None, gt=0)
    connect_timeout: float | None = Field(default=None, gt=0)
    retries: BedrockRetriesDef | None = None


class ThinkingDef(BaseModel):
    """Adaptive thinking settings: a model's default, or an agent's override of it.

    For a Bedrock model they become ``additionalModelRequestFields``:
    ``thinking: {type: adaptive, display}`` and ``output_config: {effort}``. A field
    left unset is not sent, so the model's own default applies to it.
    """

    model_config = ConfigDict(extra="forbid")

    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    display: Literal["summarized", "omitted"] | None = None


class ModelDef(BaseModel):
    """LLM model configuration."""

    provider: str
    model_id: str
    params: dict[str, Any] = Field(default_factory=dict)
    thinking: ThinkingDef | bool | None = None
    """Whether the model thinks before it answers, for every agent that uses it.

    ``false`` turns thinking off and ``true`` turns adaptive thinking on; a mapping
    turns it on with an ``effort`` and a ``display``. Unset sends nothing, so the
    provider's default applies. An agent's own ``thinking:`` is laid over this one.
    Bedrock models only.
    """

    @model_validator(mode="after")
    def _validate_thinking(self) -> ModelDef:
        """Accept ``thinking`` on Bedrock models only, and only once per model."""
        if self.thinking is None:
            return self
        if self.provider.lower() != "bedrock":
            raise ValueError(
                f"thinking is supported on bedrock models only, not provider '{self.provider}'."
            )
        if "thinking" in (self.params.get("additional_request_fields") or {}):
            raise ValueError(
                "A bedrock model takes thinking or params.additional_request_fields.thinking, "
                "not both."
            )
        return self

    @model_validator(mode="after")
    def _validate_bedrock_client_config(self) -> ModelDef:
        """Check a Bedrock model's ``params.client_config`` against the keys it may set."""
        if self.provider.lower() != "bedrock" or "client_config" not in self.params:
            return self
        try:
            client_config = BedrockClientConfigDef.model_validate(self.params["client_config"])
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(part) for part in ("client_config", *first["loc"]))
            raise ValueError(f"params.{where}: {first['msg']}") from None
        self.params["client_config"] = client_config.model_dump(exclude_none=True)
        return self


class HookDef(BaseModel):
    """Hook provider reference.

    ``type`` must be a ``module.path:ClassName`` import path or a
    ``./file.py:ClassName`` file-based import path.  The resolver raises
    ``ValueError`` if there is no colon separator.  ``params`` are forwarded
    as constructor kwargs.
    """

    type: str
    params: dict[str, Any] = Field(default_factory=dict)


class ConversationManagerDef(BaseModel):
    """Conversation manager configuration.

    ``type`` must be a ``module.path:ClassName`` import path or a
    ``./file.py:ClassName`` file-based import path.  The resolver raises
    ``ValueError`` if there is no colon separator.  ``params`` are forwarded
    as constructor kwargs.

    Built-in strands classes:

    - ``strands.agent:SlidingWindowConversationManager``
    - ``strands.agent:SummarizingConversationManager``
    - ``strands.agent:NullConversationManager``
    """

    type: str
    params: dict[str, Any] = Field(default_factory=dict)


class MCPServerDef(BaseModel):
    """MCP server definition."""

    type: str
    params: dict[str, Any] = Field(default_factory=dict)


class MCPClientAuthDef(BaseModel):
    """Outbound auth for an MCP client (streamable-http / SSE only).

    ``type`` selects a built-in strategy from
    :func:`~kaboo_workflows.auth.build_auth`:

    - ``relay`` — forward the inbound caller token (see
      :class:`~kaboo_workflows.auth.RelayTokenAuth`).
    - ``m2m`` — client-credentials machine token
      (:class:`~kaboo_workflows.auth.M2MClientCredentialsAuth`).
    - ``static`` — a fixed token (:class:`~kaboo_workflows.auth.StaticTokenAuth`).

    ``params`` are forwarded as constructor kwargs to the chosen strategy.
    ``header`` accepts a list as well as a single name, which is what a managed
    AgentCore Gateway needs: it authenticates the caller on ``Authorization``
    and then replaces that header with its own outbound credential, so a token
    the target must also see has to be sent twice.

    Note: ``relay`` derives from the *per-request* caller identity and
    are reliable only when the MCP client is created per request (started inside
    the request context). On a long-lived shared client (``create_agui_app``),
    prefer ``static`` / ``m2m`` (machine identity) unless the deployment is
    process-per-session (e.g. AgentCore Runtime).
    """

    type: Literal["relay", "m2m", "static"]
    params: dict[str, Any] = Field(default_factory=dict)


class MCPClientDef(BaseModel):
    """MCP client connection definition.

    Exactly one of ``server``, ``url``, or ``command`` must be set.

    ``params`` are forwarded to strands MCPClient (e.g., startup_timeout,
    tool_filters, prefix). ``transport_options`` are forwarded to the
    transport factory (e.g., headers, auth, timeout, http_client). ``auth``
    declaratively attaches an outbound auth strategy (see
    :class:`MCPClientAuthDef`).
    """

    server: str | None = None
    url: str | None = None
    command: list[str] | None = None
    transport: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    transport_options: dict[str, Any] = Field(default_factory=dict)
    tool_labels: dict[str, str] = Field(default_factory=dict)
    auth: MCPClientAuthDef | str | None = None

    @model_validator(mode="after")
    def _normalize_auth(self) -> MCPClientDef:
        """Normalize ``auth: <strategy>`` shorthand to a full MCPClientAuthDef."""
        if isinstance(self.auth, str):
            self.auth = MCPClientAuthDef(type=cast("Any", self.auth))
        return self

    @model_validator(mode="after")
    def _exactly_one_connection_mode(self) -> MCPClientDef:
        """Validate that exactly one of server/url/command is set."""
        modes = [self.server is not None, self.url is not None, self.command is not None]
        count = sum(modes)
        if count == 0:
            raise ValueError(
                "MCPClientDef requires exactly one of 'server', 'url', or 'command'; got none."
            )
        if count > 1:
            raise ValueError(
                "MCPClientDef requires exactly one of 'server', 'url', or 'command'; got multiple."
            )
        if self.auth is not None and self.command is not None:
            raise ValueError(
                "MCPClientDef 'auth' is not supported for stdio (command) transport; "
                "use 'url' or 'server' (HTTP/SSE)."
            )
        return self


ApprovalScope = Literal["once", "thread", "always"]


class InterruptToolDef(BaseModel):
    """One entry of ``interrupt.tools``: the tools it matches and its overrides.

    ``name`` is a tool name or an ``fnmatch`` glob (``merchant___*``).
    ``remember`` overrides the agent's ``interrupt.remember`` for these tools.
    ``subject`` is an import spec for ``(tool_name, tool_input) -> {key, label}
    | str | None`` that decides what a remembered decision covers; ``None`` from
    it means the call needs no approval.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    remember: ApprovalScope | None = None
    subject: str | None = None


class InterruptDef(BaseModel):
    """Interrupt configuration for an agent.

    ``tools`` lists the tools that wait for the person's approval before they
    run: names, ``fnmatch`` globs, or :class:`InterruptToolDef` objects. An
    empty list means no tool gate.

    ``skip_read_only`` lets tools annotated ``readOnlyHint: true`` run without
    asking. Tools without annotations follow MCP's defaults and count as not
    read-only.

    ``remember`` is the widest decision a person may make: ``once`` (the
    default) asks every time, ``thread`` adds "allow for this chat", ``always``
    adds "always allow". Scopes beyond ``once`` are only offered when the host
    remembers decisions (it sends ``forwardedProps.kaboo_grants``).

    ``ttl_seconds`` optionally gives every approval this agent raises a
    deadline (``expiresAt`` in the request's metadata). The agent enforces it:
    an approval answered after the deadline does not run the call. ``None``
    (default) lets approvals wait indefinitely, like questions.

    ``tool_approvals`` lets tools ask for approval themselves: a tool whose
    service enforces approvals replies ``kaboo_approval`` instead of running,
    the run pauses with an approval request, and the tool is called once more
    if the person approves (see :class:`~kaboo_workflows.hooks.ToolApprovalHook`).
    Off by default; with it off, such a reply reaches the model unchanged.
    """

    tools: list[InterruptToolDef] = Field(default_factory=list)
    skip_read_only: bool = False
    remember: ApprovalScope = "once"
    ttl_seconds: int | None = Field(default=None, gt=0)
    tool_approvals: bool = False

    @model_validator(mode="before")
    @classmethod
    def _expand_tool_names(cls, data: Any) -> Any:
        """Accept a bare tool name or glob as shorthand for ``{name: ...}``."""
        if isinstance(data, dict) and isinstance(data.get("tools"), list):
            data = {
                **data,
                "tools": [{"name": t} if isinstance(t, str) else t for t in data["tools"]],
            }
        return data


class StreamDef(BaseModel):
    """Stream group configuration for agent activity visibility.

    Both fields are optional — when omitted, the agent's declared name
    is used as the group and a humanized version as the title.
    """

    group: str | None = None
    title: str | None = None


class HistoryDef(BaseModel):
    """Per-agent conversation history configuration.

    History is client-driven and stateless on the server: an agent's
    transcript travels in the AG-UI ``state`` blob (``state.kaboo_sessions``),
    keyed per agent, and is seeded/captured around each invocation.

    - ``enabled`` — whether this agent remembers across turns of the same
      conversation. When false the agent runs fresh each turn.
    - ``group`` — optional shared-transcript bucket. Agents that declare the
      same ``group`` share one history key, so they read/write a single
      transcript (e.g. ``researcher`` + ``fact_checker`` sharing context).
      When omitted, the agent's stable dot-path is used as its key.
    - ``keep`` — ``"full"`` writes the transcript back as captured.
      ``"masked"`` writes back a copy in which every finished call keeps its
      brief, its text, its tool calls and its final report, drops reasoning
      and the ``structuredContent`` strands keeps beside an MCP tool's result,
      and has each tool result replaced by a ``Result cleared (…)`` placeholder
      unless the result is shorter than the agent's
      ``context.clear_tool_results.min_chars`` (1500 without one), its tool is
      in that block's ``keep_tools``, or it is a delegate's report. A call
      paused on an interrupt is written back whole. Only the written-back copy
      is masked: a second call in the same run still sees everything. A
      transcript stored in full is masked when the agent loads it.
    - ``summarize_over`` — with ``keep: masked``, a token estimate (four
      characters a token) the written-back memory may not exceed. Past it, the
      oldest calls are summarised by ``summarize_model`` into one leading pair,
      keeping the newest calls that fit. Blocks of a report that open with a
      ``To remember`` heading or line are copied into the summary verbatim. If
      summarising fails, the masked memory is written back as it is.
    - ``summarize_model`` — the name of a model under ``models:``; required with
      ``summarize_over``.
    """

    enabled: bool = True
    group: str | None = None
    keep: Literal["full", "masked"] = "full"
    summarize_over: int | None = Field(default=None, gt=0)
    summarize_model: str | None = None

    @model_validator(mode="after")
    def _validate_summary(self) -> HistoryDef:
        """Require ``keep: masked`` and a ``summarize_model`` for ``summarize_over``."""
        if self.summarize_over is None:
            return self
        if self.keep != "masked":
            raise ValueError("history.summarize_over needs keep: masked.")
        if self.summarize_model is None:
            raise ValueError(
                "history.summarize_over needs summarize_model, the name of a model under models:."
            )
        return self


class ClearToolResultsDef(BaseModel):
    """Clear old tool results from what an agent's model is sent.

    Before each model call, once the estimated input (system prompt plus
    messages, at four characters a token) exceeds ``trigger`` tokens, every tool
    result outside the last ``keep_last`` turns is replaced by ``Result cleared
    (<tool>[, <id>=<value>…]): call it again to see it.``, carrying up to ten
    ids found in the result. A turn is every result of one model response, so
    parallel calls stay or go together and the newest turn, not yet read, is
    always sent whole. Results under ``min_chars`` characters, results of tools
    in ``keep_tools`` and results of delegates are never cleared, and the calls
    themselves always stay. Only the copy sent to the model changes.

    Turns clear ``step`` at a time (``keep_last`` when unset), so the messages a
    prompt cache covers change once every ``step`` turns rather than on every
    call: between clearings the kept turns grow from ``keep_last`` to
    ``keep_last + step - 1``.
    """

    trigger: int = Field(gt=0)
    keep_last: int = Field(default=3, ge=1)
    step: int | None = Field(default=None, ge=1)
    min_chars: int = Field(default=1500, ge=0)
    keep_tools: list[str] = Field(default_factory=list)


class ContextDef(BaseModel):
    """What an agent's model is sent on each call (``context:`` on an agent)."""

    clear_tool_results: ClearToolResultsDef | None = None


class AttachmentsDef(BaseModel):
    """Global reference/attachment behavior.

    References (file attachments and custom entities cited via ``@`` in the
    frontend) are propagated to in-scope agents as a lightweight text manifest,
    with an optional shared tool to fetch/resolve them on demand.

    - ``default`` — baseline policy for agents that do not set their own
      ``attachments:``. ``"reference"`` injects the manifest; ``"none"``
      excludes agents by default.
    - ``tool`` — expose the built-in ``list_references`` / ``fetch_attachment``
      tools so in-scope agents can resolve a reference to text/bytes/URL.
    - ``base_url`` — origin for the host's own attachment content routes.
      Relative reference URLs resolve against it, and ``authorization`` applies
      only to URLs under it (credentials are never sent to other origins;
      presigned/public URLs keep the default unauthenticated fetch).
    - ``authorization`` — where to read the bearer token for own-origin
      fetches: ``forwarded_props:<key>`` (run-scoped token from the AG-UI
      forwardedProps side channel) or ``env:<VAR>`` (static token).
    - ``content_url_template`` — URL template (``{id}`` placeholder, relative
      to ``base_url`` or absolute) for attachment-kind object references that
      arrive without a URL. Setting it upgrades those references to fetchable
      attachment transport on every turn, not only the first.
    """

    default: Literal["reference", "none"] = "reference"
    tool: bool = True
    base_url: str | None = None
    authorization: str | None = None
    content_url_template: str | None = None

    @model_validator(mode="after")
    def _validate_fetch_config(self) -> AttachmentsDef:
        if self.authorization is not None and not self.authorization.startswith(
            ("forwarded_props:", "env:")
        ):
            raise ValueError(
                "attachments.authorization must be 'forwarded_props:<key>' or 'env:<VAR>', "
                f"got {self.authorization!r}"
            )
        if self.content_url_template is not None and "{id}" not in self.content_url_template:
            raise ValueError(
                "attachments.content_url_template must contain the '{id}' placeholder, "
                f"got {self.content_url_template!r}"
            )
        return self


class TelemetryOTLPDef(BaseModel):
    """OTLP trace export target.

    - ``endpoint`` — OTLP/HTTP base URL (e.g. a collector or Langfuse's
      ``/api/public/otel``). ``/v1/traces`` is appended when missing. Falls
      back to ``KABOO_OTLP_ENDPOINT`` then ``OTEL_EXPORTER_OTLP_ENDPOINT``.
    - ``headers`` — request headers, either a mapping or a ``k=v,k2=v2``
      string (the ``OTEL_EXPORTER_OTLP_HEADERS`` wire format). Falls back to
      ``KABOO_OTLP_HEADERS`` then ``OTEL_EXPORTER_OTLP_HEADERS``.
    """

    endpoint: str | None = None
    headers: dict[str, str] | str | None = None


class TelemetryDef(BaseModel):
    """Opt-in OpenTelemetry tracing (off by default, zero-overhead when off).

    When enabled, the process initializes strands' OpenTelemetry integration
    (agent / model / tool spans with GenAI semantic conventions) and exports
    them via OTLP to any backend (Langfuse, Phoenix, a bare collector, …).
    Every span is additionally stamped with kaboo's conversation context
    (``session.id`` = thread id, ``user.id`` from the authenticated caller,
    ``kaboo.run.id`` / ``kaboo.turn.id``) plus any static ``trace_attributes``.

    Telemetry is process-wide: it initializes once at boot from the base
    config. Per-run session configs cannot toggle it. The
    ``KABOO_TELEMETRY_ENABLED`` env var overrides ``enabled`` in either
    direction (kill switch / opt-in without a config edit).

    ``sample_ratio`` applies parent-based trace-id ratio sampling (1.0 =
    every trace) so large pipelines can trace a fraction of traffic.
    """

    enabled: bool = False
    service_name: str = "kaboo-workflows"
    otlp: TelemetryOTLPDef = Field(default_factory=TelemetryOTLPDef)
    console: bool = False
    sample_ratio: float = Field(default=1.0, ge=0.0, le=1.0)
    trace_attributes: dict[str, Any] = Field(default_factory=dict)


class RuntimeDef(BaseModel):
    """Runtime behavior toggles.

    - ``allow_invocation_overrides`` — **deprecated, removed in 0.15.0.** When
      ``True``, a run's ``forwardedProps.agent_config`` (``system_prompt`` /
      ``model_id``) is applied to the executing per-thread agent before each
      invocation. Submit the run's whole config instead
      (``create_agui_app(session_config_key=...)``): it expresses the prompt and
      model along with the structure this flag could not reach.
    - ``persist_session_state`` — carry agent session state (pending interrupts)
      on the AG-UI state channel, so a paused approval survives a restart
      without configuring a session store. On by default, because the AG-UI
      client is normally a host server and the channel is server-to-server. Set
      ``False`` when the endpoint is exposed directly to browsers: a client that
      can edit gate state could approve its own interrupts.
    """

    allow_invocation_overrides: bool = False
    persist_session_state: bool = True


class AgentAttachmentsDef(BaseModel):
    """Per-agent reference policy (normalized form).

    - ``enabled`` — whether this agent is in scope for references at all. When
      ``False`` the agent receives no manifest (``attachments: none``).
    - ``inline`` — whether the agent additionally receives resolved media as
      strands ``ContentBlock``s so a vision/doc-capable model literally sees the
      file (heavier; opt-in per agent).
    """

    enabled: bool = True
    inline: bool = False


class AgentDef(BaseModel):
    """Top-level agent definition.

    All agents are defined flat under the ``agents:`` section.
    Multi-agent orchestration is configured separately in the ``orchestrations:`` section.

    ``tools`` accepts spec strings:

    - ``"module.path:function_name"`` — single function from module
    - ``"module.path"`` — all ``@tool`` functions in module
    - ``"./path/to/file.py:function_name"`` — single function from file
    - ``"./path/to/file.py"`` — all ``@tool`` functions in file
    - ``"./path/to/dir/"`` — all ``@tool`` functions in directory

    ``hooks`` accepts import-path strings (``"module.path:ClassName"`` or
    ``"./file.py:ClassName"``) or inline :class:`HookDef` objects with
    explicit type + optional params.
    """

    type: str | None = None
    """Custom agent factory import path.

    Format: ``module.path:ClassName`` or ``./file.py:ClassName``.
    When set, the factory is called instead of ``strands.Agent()`` directly.
    The ``agent_kwargs`` dict is spread as ``**kwargs`` to this factory.
    """
    agent_kwargs: dict[str, Any] = Field(default_factory=dict)
    """Additional keyword arguments passed to strands.Agent() or custom factory.

    Valid Agent parameters: messages, callback_handler,
    record_direct_tool_call, trace_attributes, state, plugins,
    structured_output_prompt, structured_output_model, tool_executor,
    retry_strategy, concurrent_invocation_mode, load_tools_from_directory.

    Warning: Use at your own risk — no schema-level validation is performed.
    Agent.__init__ has 24 explicit parameters and no **kwargs; any invalid
    key will raise TypeError at construction time.
    """
    model: str | ModelDef | None = None
    thinking: ThinkingDef | bool | None = None
    """This agent's thinking, laid over its model's ``thinking:``.

    ``false`` wins outright; a mapping overrides only the fields it sets, so
    ``{effort: low}`` keeps the model's ``display``; ``true`` takes the model's
    settings. Unset, the agent thinks as its model does.
    """
    system_prompt: str | None = None
    description: str | None = None
    tools: list[str] = Field(default_factory=list)
    client_tools: list[str] = Field(default_factory=list)
    """Browser tools this agent may call, by name: the tools the client declares
    in ``RunAgentInput.tools`` and runs itself, such as ``ask_user``. Each call
    pauses the run until the browser answers it. Delegated agents included."""
    workspace: list[str] = Field(default_factory=list)
    """Parts of the shared state this agent sees at every model call, as JSON
    Pointers (``/kaboo_workspace/dashboards``): what the conversation has built
    so far, current as of that call, so the agent need not look it up."""
    views: list[str] = Field(default_factory=list)
    """Working views, as import specs (``module.path:name`` or ``./file.py:name``)
    of callables taking a :class:`~kaboo_workflows.hooks.ViewRequest`. Each
    returns a :class:`~kaboo_workflows.hooks.View`: a base the agent sees for the
    whole invocation, rendered once at its first model call, and the changes
    since that base, rendered at every call (see
    :class:`~kaboo_workflows.hooks.ContextHook`)."""
    hooks: list[HookDef | str] = Field(default_factory=list)
    mcp: list[str] = Field(default_factory=list)
    tool_labels: dict[str, str] = Field(default_factory=dict)
    conversation_manager: ConversationManagerDef | None = None
    stream: StreamDef | None = None
    interrupt: InterruptDef | None = None
    history: HistoryDef | bool | None = None
    context: ContextDef | None = None
    attachments: AgentAttachmentsDef | str | bool | None = None
    output_schema: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_session_manager(cls, data: Any) -> Any:
        return _reject_session_manager(data)

    @model_validator(mode="after")
    def _normalize_history(self) -> AgentDef:
        """Normalize ``history: true|false`` shorthand to a full HistoryDef."""
        if self.history is True:
            self.history = HistoryDef()
        elif self.history is False:
            self.history = HistoryDef(enabled=False)
        return self

    @model_validator(mode="after")
    def _normalize_attachments(self) -> AgentDef:
        """Normalize ``attachments:`` shorthand to a full AgentAttachmentsDef.

        Accepts ``none``/``false`` (excluded), ``reference`` (manifest only),
        ``inline``/``true`` (manifest + inline media), or a full mapping. Leaves
        ``None`` untouched so the agent inherits the global default.
        """
        att = self.attachments
        if att is None or isinstance(att, AgentAttachmentsDef):
            return self
        if att is False or att == "none":
            self.attachments = AgentAttachmentsDef(enabled=False)
        elif att is True or att == "inline":
            self.attachments = AgentAttachmentsDef(enabled=True, inline=True)
        elif att == "reference":
            self.attachments = AgentAttachmentsDef(enabled=True, inline=False)
        else:
            raise ValueError(
                f"Invalid attachments value {att!r}. Use 'none', 'reference', "
                "'inline', a boolean, or a mapping like {inline: true}."
            )
        return self


# --- Orchestration Models --- #


class DelegateConnectionDef(BaseModel):
    """A delegation connection: orchestrator calls agent as a tool."""

    agent: str
    description: str


class DelegateOrchestrationDef(BaseModel):
    """Delegate mode: entry agent calls other agents as tools.

    A **new** Agent is constructed from the ``entry_name`` agent's blueprint
    (model, system_prompt, hooks, tools, etc.) with delegate tools added for
    each connection. The original agent is never mutated.

    Entry point is explicit via ``entry_name`` (consistent with swarm/graph).

    ``agent_kwargs`` is **merged** over the entry agent's ``agent_kwargs`` —
    orchestration values win on conflict, unset keys are inherited.
    """

    mode: Literal["delegate"] = "delegate"
    entry_name: str
    connections: list[DelegateConnectionDef]
    hooks: list[HookDef | str] = Field(default_factory=list)
    agent_kwargs: dict[str, Any] = Field(default_factory=dict)
    """Merged over the entry agent's ``agent_kwargs`` (orchestration wins).

    Common uses: ``system_prompt``, ``callback_handler``, ``conversation_manager``.
    """

    @model_validator(mode="before")
    @classmethod
    def _no_session_manager(cls, data: Any) -> Any:
        return _reject_session_manager(data)

    @classmethod
    def reference_fields(cls) -> dict[str, str]:
        """Return mapping of JSON paths to reference types for name sanitization."""
        return {
            "entry_name": "node",
            "connections[].agent": "node",
        }


class SwarmOrchestrationDef(BaseModel):
    """Swarm mode: collaborative handoffs between peer agents.

    Agents transfer control to each other via handoff_to_agent tool.
    Uses strands Swarm under the hood.

    ``chat_output`` names the member agent whose streamed text becomes the
    assistant reply when the swarm is a first-class AG-UI entry. When omitted,
    the adapter emits the final active node's text once the run completes.
    """

    mode: Literal["swarm"] = "swarm"
    agents: list[str]
    entry_name: str
    chat_output: str | None = None
    max_handoffs: int = 20
    max_iterations: int = 20
    execution_timeout: float = 900.0
    node_timeout: float = 300.0
    hooks: list[HookDef | str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _no_session_manager(cls, data: Any) -> Any:
        return _reject_session_manager(data)

    @model_validator(mode="after")
    def _validate_chat_output(self) -> SwarmOrchestrationDef:
        """Ensure ``chat_output`` (when set) names a member agent."""
        if self.chat_output is not None and self.chat_output not in self.agents:
            raise ValueError(
                f"swarm chat_output '{self.chat_output}' is not one of the swarm "
                f"agents: {sorted(self.agents)}."
            )
        return self

    @classmethod
    def reference_fields(cls) -> dict[str, str]:
        """Return mapping of JSON paths to reference types for name sanitization."""
        return {
            "entry_name": "node",
            "chat_output": "node",
            "agents[]": "node",
        }


class GraphEdgeDef(BaseModel):
    """An edge in a graph orchestration."""

    from_agent: str = Field(alias="from")
    to_agent: str = Field(alias="to")
    condition: str | None = None
    model_config = {"populate_by_name": True}


class GraphOrchestrationDef(BaseModel):
    """Graph mode: DAG-based orchestration with conditional edges.

    Agents execute in parallel batches based on dependency order.
    Uses strands Graph under the hood.

    ``chat_output`` names the node whose streamed text becomes the assistant
    reply when the graph is a first-class AG-UI entry. When omitted, the
    adapter streams the sole terminal node (a node with no outgoing edges) if
    there is exactly one, otherwise it emits the final node's text on
    completion.
    """

    mode: Literal["graph"] = "graph"
    edges: list[GraphEdgeDef]
    max_node_executions: int | None = None
    execution_timeout: float | None = None
    node_timeout: float | None = None
    reset_on_revisit: bool = False
    entry_name: str
    chat_output: str | None = None
    hooks: list[HookDef | str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _no_session_manager(cls, data: Any) -> Any:
        return _reject_session_manager(data)

    def node_ids(self) -> set[str]:
        """Return every node id referenced by this graph (entry + edge ends)."""
        ids = {self.entry_name}
        for edge in self.edges:
            ids.add(edge.from_agent)
            ids.add(edge.to_agent)
        return ids

    def terminal_nodes(self) -> list[str]:
        """Return nodes with no outgoing edge (candidate chat-output nodes)."""
        sources = {edge.from_agent for edge in self.edges}
        return sorted(n for n in self.node_ids() if n not in sources)

    @model_validator(mode="after")
    def _validate_chat_output(self) -> GraphOrchestrationDef:
        """Ensure ``chat_output`` (when set) names a graph node."""
        if self.chat_output is not None and self.chat_output not in self.node_ids():
            raise ValueError(
                f"graph chat_output '{self.chat_output}' is not a node in the "
                f"graph: {sorted(self.node_ids())}."
            )
        return self

    @classmethod
    def reference_fields(cls) -> dict[str, str]:
        """Return mapping of JSON paths to reference types for name sanitization."""
        return {
            "entry_name": "node",
            "chat_output": "node",
            "edges[].from": "node",
            "edges[].to": "node",
        }


OrchestrationDef = Annotated[
    DelegateOrchestrationDef | SwarmOrchestrationDef | GraphOrchestrationDef,
    Field(discriminator="mode"),
]


# Sections that hold named dict collections (merged across config sources).
# IMPORTANT: these must exactly match the dict field names on AppConfig below.
COLLECTION_KEYS = ("models", "mcp_servers", "mcp_clients", "agents", "orchestrations")

# Groups of sections that share a lookup namespace — names must be unique within each group.
# mcp_servers / mcp_clients are independent namespaces and intentionally excluded.
JOINT_NAMESPACES: tuple[tuple[str, ...], ...] = (("agents", "orchestrations"),)


class StateEffectDef(BaseModel):
    """A tool's result written into the shared state the client and every agent see.

    ``tool`` names the tool, or an ``fnmatch`` glob of names. With ``mapper``,
    an import path to a callable taking a
    :class:`~kaboo_workflows.hooks.StateEffectCall` and returning JSON Patch
    operations on the state; with ``path``, the tool's parsed result is written
    to that JSON Pointer whole. Each effect reaches the client as a
    ``STATE_DELTA`` and every later model call's workspace view.
    """

    model_config = ConfigDict(extra="forbid")

    tool: str = Field(min_length=1)
    mapper: str | None = None
    path: str | None = None

    @model_validator(mode="after")
    def _one_way(self) -> StateEffectDef:
        if (self.mapper is None) == (self.path is None):
            raise ValueError("a state effect takes either a mapper or a path")
        return self


class AppConfig(BaseModel):
    """Root YAML configuration.

    Orchestrations are defined as a dict of named orchestration blocks
    that can reference each other for arbitrary nesting.
    """

    # IF YOU ADD A NEW SECTION, UPDATE:
    # 1. COLLECTION_KEYS above (if it's a named dict collection)
    # 2. JOINT_NAMESPACES above (if it shares a namespace with another section)

    version: str = "1"
    """Schema version — omit to use the default ``"1"``."""
    models: dict[str, ModelDef] = Field(default_factory=dict)
    mcp_servers: dict[str, MCPServerDef] = Field(default_factory=dict)
    mcp_clients: dict[str, MCPClientDef] = Field(default_factory=dict)
    agents: dict[str, AgentDef] = Field(default_factory=dict)
    state_effects: list[StateEffectDef] = Field(default_factory=list)
    orchestrations: dict[str, OrchestrationDef] = Field(default_factory=dict)
    entry: str
    history: bool = False
    """Global default for per-agent ``history:``.

    Applies to any agent that does not set its own ``history:``. Defaults to
    ``False`` so sub-agents are stateless per run unless opted in. The entry
    agent is unaffected — its transcript is always the CopilotKit chat.
    """
    attachments: AttachmentsDef = Field(default_factory=AttachmentsDef)
    """Global reference/attachment policy (manifest + optional resolver tool)."""
    browser_actions: list[str] = Field(default_factory=list)
    """Browser tools that act without answering, such as opening a canvas.

    An agent whose ``client_tools`` names one gets a real tool with the name and
    schema the client declared, which answers at once, so the agent goes on with
    its turn in the same run. The client carries the call out from the stream,
    as it does ``render_a2ui``. Every other browser tool waits for its answer.
    """
    runtime: RuntimeDef = Field(default_factory=RuntimeDef)
    """Runtime behavior toggles (per-invocation agent overrides, …)."""
    telemetry: TelemetryDef = Field(default_factory=TelemetryDef)
    """Opt-in OpenTelemetry tracing (see :class:`TelemetryDef`)."""
    log_level: str = "WARNING"

    @model_validator(mode="before")
    @classmethod
    def _no_session_manager(cls, data: Any) -> Any:
        return _reject_session_manager(data)

    @model_validator(mode="after")
    def _validate_entry_ref(self) -> AppConfig:
        """Ensure entry references a defined agent or orchestration."""
        valid_names = set(self.agents) | set(self.orchestrations)
        if self.entry not in valid_names:
            raise ValueError(
                f"entry '{self.entry}' is not defined under agents: or orchestrations:.\n"
                f"Available: {', '.join(sorted(valid_names)) or '(none)'}"
            )
        return self

    @model_validator(mode="after")
    def _validate_no_name_collisions(self) -> AppConfig:
        """Ensure no name collisions within shared namespaces (see :data:`JOINT_NAMESPACES`)."""
        for namespace in JOINT_NAMESPACES:
            entries = [(key, set(getattr(self, key))) for key in namespace]
            for i, (section_a, names_a) in enumerate(entries):
                for section_b, names_b in entries[i + 1 :]:
                    overlap = names_a & names_b
                    if overlap:
                        raise ValueError(
                            f"Name collision between {section_a} and {section_b}: "
                            f"{sorted(overlap)}.\n"
                            f"Names must be unique within each section."
                        )
        return self
