"""Learning layer: the engine improves from its own losses and failures.

This is what makes the engine learn from failure rather than restart each time.
Three memories, all persisted across runs:

  * `loss_memory`   — every genome that was vetoed, why, and what it looked
                      like. The engine does not re-propose a shape that already
                      failed for the same reason.
  * `env_memory`    — the market environments observed (regime fingerprints and
                      their outcomes), so a strategy is proposed for the regime
                      it was measured in.
  * `curriculum`    — the search-space adjustments the engine derives from its
                      own failures: which gene regions are dead, which bounds
                      are being pressed, which operators are productive.

The memory is data. It is loaded at the start of a run and written at the end,
so a new run starts from what the last one learned instead of from zero.
"""
