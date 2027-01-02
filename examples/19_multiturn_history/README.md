# 19 — Memory across turns

> A delegate sub-agent remembers across turns, and its memory is compacted in
> shares of its model's context window.

## What this shows

- **Every agent remembers** — the host ([kaboo-runtime](https://github.com/gl-pgege/kaboo-runtime))
  keeps each agent's memory and hands it to every run. `memory: false` on an agent
  (or globally) makes it start fresh each turn.
- **`context_window`** on the model sizes everything: `memo`'s model declares
  128,000 tokens.
- **`memory:`** on `memo` compacts its memory between runs once it passes
  `compact_at` (70%): every turn but the newest `keep_recent_turns` (8) is masked,
  and `summarize_model` folds the oldest turns into a summary until it fits
  `compact_to` (50%). The `To remember` list each reply ends with is carried into
  the summary word for word.
- **Without a `context_window`**, memory is kept in full and nothing is cleared.

## Shape

```
assistant_team (delegate):
  coordinator ─▶ memo (memory: compact_at 0.7, compact_to 0.5, summarize_model)
```

## Prerequisites

- AWS credentials configured (`aws configure` or environment variables)
- Dependencies installed: `uv sync`

## Run

```bash
uv run kaboo-serve examples/19_multiturn_history/config.yaml
```

## Proven by

- `tests/e2e/test_cross_cutting.py::test_subagent_history_round_trips_and_accumulates`
  (turn 2 is seeded from turn 1 and grows).
- `tests/e2e/test_cross_cutting.py::test_a_compacted_sub_agent_keeps_a_paused_run_whole_and_masks_all_but_its_newest_call`
  and `::test_a_memory_past_compact_at_is_written_back_with_its_oldest_calls_summarised`
  (compaction).
- `tests/e2e/test_cross_cutting.py::test_memory_false_sub_agents_do_not_persist`
  (the contrast: `memory: false` means no accumulation).

See the [Memory guide](../../docs/workflows/memory.md).
