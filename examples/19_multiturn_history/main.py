"""19_multiturn_history — Sub-agent memory sized from the model's context window.

assistant_team(delegate): coordinator -> memo(memory: {...}). The `memo`
sub-agent remembers across turns, and its memory is compacted once it passes
`compact_at` of its model's `context_window`.

The host keeps each agent's memory between runs; the full round-trip is best
seen through the AG-UI server with kaboo-runtime:

    uv run kaboo-serve examples/19_multiturn_history/config.yaml

Usage (REPL):
    uv run python examples/19_multiturn_history/main.py
"""

from __future__ import annotations

from pathlib import Path

CONFIG = Path(__file__).parent / "config.yaml"
STARTER = "Remember that my favorite language is Rust."


def main() -> None:
    from kaboo_workflows import load

    resolved = load(CONFIG)
    entry = resolved.entry
    print(f"\n{52 * '-'}")
    print(f"Try: {STARTER}\n")
    print("coordinator -> memo (remembers across turns)")
    print("Type a message and press Enter. Empty line to exit.\n")
    try:
        while True:
            msg = input("You: ").strip()
            if not msg:
                break
            print()
            entry(msg)
            print("\n" + 52 * "-" + "\n")
    except KeyboardInterrupt:
        print("\nGoodbye!")
    finally:
        resolved.mcp_lifecycle.stop()


if __name__ == "__main__":
    from kaboo_workflows import cli_errors

    with cli_errors():
        main()
