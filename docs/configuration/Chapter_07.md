# Chapter 7: Memory — Kept by the Host

[← Back to Table of Contents](README.md) | [← Previous: Hooks](Chapter_06.md)

---

kaboo-workflows keeps no store of its own for what agents remember. The host that serves the workflow, [kaboo-runtime](https://github.com/gl-pgege/kaboo-runtime), owns every agent's memory and hands it to each run in `state.kaboo_memory`. The run sends every change back as it happens, as `kaboo.memory` events, so a stop, a crash or a lost connection never loses what happened before it. There is no store to configure; `memory:` on an agent only decides whether it remembers and how its memory is compacted, in shares of its model's `context_window` (see [Memory](../workflows/memory.md)).

Outside a host, with `load()` or `load_session()`, agents start fresh each time they are built and keep their messages only for as long as the Python objects live.

A pending question or approval is part of the agent's memory too — see [A paused run resumes anywhere](#a-paused-run-resumes-anywhere) at the end of this chapter.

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

## A Paused Run Resumes Anywhere

When an agent waits on a question or a gated tool, what it waits on (strands' interrupt state, with the calls of the batch it already finished) is saved with its memory, in the same `kaboo.memory` change as the messages. There is nothing to configure:

- The run that answers builds the agent fresh from its memory, restores what it waited on, and resumes — on a restarted process, a second replica, or days later.
- A resume whose answers match nothing the agent waits on fails with `RESUME_NO_SESSION` instead of running as if nothing was asked.
- A new message instead of an answer skips what was waiting, in the same run: each open call is closed with "Skipped: the person sent a new message instead of answering" (answers the person already gave are kept), a delegate paused inside the batch has its open call closed the same way, and a `kaboo.skipped` event names the interrupts so the host can record the approvals as skipped.
- Where a delegate paused is carried under `kaboo_sessions.paused.delegates`, with the approvals waiting (`kaboo_sessions.approvals`) that the host matches answers against.

Memory and sessions arrive from the caller, so trusting them means trusting the caller: the AG-UI endpoint is always called by your own server (a browser talks to your API, your API talks to kaboo), never exposed straight to a browser.

Swarm and Graph entries are not covered: strands does not support restoring orchestration node agents, so a multi-agent entry still relies on the process staying up. A plain-agent entry — including one with delegates — is fully covered.

---

[Next: Chapter 8 — Conversation Managers →](Chapter_08.md)
