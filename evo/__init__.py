"""Evolution layer: the genome as data, the loop as an offline process.

This package is the mutating strategy layer. It writes to exactly one place —
the genome registry — and it can never change a risk limit, sign a transaction,
move funds, or promote itself.

Modules:
  loader      — load a genome envelope, fail closed on a tampered frozen block
  validate    — schema + bounds + forbidden-key validation, no string execution
  operators   — mutation and crossover with bounds enforced in code
  fitness     — the veto set first, then the weighted composite
  loop        — generations, elitism, checkpoints, kill switch
  lineage     — every genome reconstructable from seed, parents, operators
  report      — per-generation reports with a lineage table
"""
