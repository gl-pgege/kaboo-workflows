# Chapter 7: Memory — Kept by the Host

[← Back to Table of Contents](README.md) | [← Previous: Hooks](Chapter_06.md)

---

kaboo-workflows keeps no store of its own for what agents remember. The host that serves the workflow, [kaboo-runtime](https://github.com/gl-pgege/kaboo-runtime), owns every agent's memory and hands it to each run in `state.kaboo_memory`. The run sends every change back as it happens, as `kaboo.memory` events, so a stop, a crash or a lost connection never loses what happened before it. There is no store to configure; `memory:` on an agent only decides whether it remembers and how its memory is compacted, in shares of its model's `context_window` (see [Memory](../workflows/memory.md)).

Outside a host, with `load()` or `load_session()`, agents start fresh each time they are built and keep their messages only for as long as the Python objects live.

Pending human-in-the-loop interrupts are a separate concern and are handled for you — see [Pending interrupts survive a restart without a store](#pending-interrupts-survive-a-restart-without-a-store) at the end of this chapter.

## The Multi-Tenant Server Pattern

For web servers where each HTTP request needs its own agents:

```{.python notest}
from kaboo_workflows import load_config, resolve_infra, load_session

# Once at startup
app_config = load_config("config.yaml")
infra = resolve_infra(app_config)
infra.mcp_lifecycle.start()

# Per request
def handle_request(message: str):
    resolved = load_session(app_config, infra)
    return resolved.entry(message)
```

MCP servers are shared across sessions (started once), but agents are created fresh per session.

## Pending Interrupts Survive a Restart Without a Store

Memory holds the *conversation*. A pause is different: when an agent waits on a question or a gated tool, what has to survive is the open gate, and it lives in the agent object's own interrupt state. That object is per-process, so before this existed a restart between the question and the answer stranded the approval — the user clicked approve and got "No agent session found for resume".

There is nothing to configure. Serving through `create_agui_app`, the paused checkpoint travels on the AG-UI **state channel** under `kaboo_sessions.paused`, beside the agents' transcripts:

- On the way out, it is written in the run's closing `STATE_DELTA`, which your host already persists.
- On the way in, it is read from `RunAgentInput.state` and restored onto the agent that runs the resume — including one that has never seen the conversation, which is how a resume works after a restart, on a second replica, or when the session is rebuilt per run.
- A new message instead of a resume supersedes the gate, on a fresh process as on a warm one. Nothing is restored, the paused call is closed, and the cleared state goes out, so a host replaying an older snapshot cannot bring back a gate already answered.

Hosts on [kaboo-runtime](https://github.com/gl-pgege/kaboo-runtime) get this end to end for free, because the runtime persists state snapshots per thread and replays them into the next run.

Turn it off in the one case where it would be wrong:

```yaml
runtime:
  persist_session_state: false
```

The gate arrives from the client, so trusting it means trusting the client. That is correct when the AG-UI endpoint is called by your own server (the supported topology — a browser talks to your API, your API talks to kaboo), and wrong if you expose `/invocations` straight to a browser, where a user could hand you back a gate you never issued.

Two details worth knowing:

- A warm agent's own state wins over the incoming copy, so a stale snapshot cannot resurrect a gate that was already answered.
- Swarm and Graph entries are not covered: strands does not yet support persistence for orchestration node agents, so a multi-agent entry still relies on the process staying up. A plain-agent entry — including one with delegates — is fully covered.

---

[Next: Chapter 8 — Conversation Managers →](Chapter_08.md)
