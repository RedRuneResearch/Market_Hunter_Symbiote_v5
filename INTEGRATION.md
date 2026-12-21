# INTEGRATION.md — how the desk and the engine load each other

**Audience:** whoever wires Genetic Algo into the desk (ARCHITECT, BACKTEST, OPS,
FRONTEND).

The engine is a **library plus a CLI**. It has one integration surface in each
direction, and both are file-based. There is no network call, no service to
start, and no credential to configure.

---

## 1. The contract in one line

> **BACKTEST scores genomes; the engine does not score backtests.**
> The engine hands BACKTEST a genome; BACKTEST hands back an evidence report;
> the engine applies the veto set and the composite to that report.

The engine never writes its own private simulator to get a better number. If you
find code in `genetic_algo/` that simulates a market to produce a *scored*
result, that is a defect — report it.

---

## 2. Direction A — the desk loads the engine's output

The engine's only write target is the **genome registry**. Everything else it
emits is a report or a packet.

### 2.1 Genome envelope (the join key)

Every genome the engine emits is a `GENOME_ENVELOPE/2.0.0` object:

```json
{
  "version": 2,
  "genome_id": "g-5c78df271984",
  "genome_hash": "sha256:...",
  "generation": 3,
  "origin": "engine:elite",
  "frozen": { "...": "the signed policy block, exact match required" },
  "strategy": {
    "signal": "bounce", "filter": "none", "sizing": "fixed", "exit": "fixed",
    "params": { "signal.trend_bars": 24, "signal.range_bars": 7, "...": 0.0 }
  }
}
```

- **`genome_id`** is the join key. It is derived from `genome_hash`, so the same
  gene block always yields the same id.
- **`genome_hash`** is `sha256` over the canonical JSON of the `strategy` block
  only. A consumer can verify it independently.
- **`frozen`** is the signed policy block. It must match the sealed literals
  exactly; a consumer that loads a genome should call `validate_genome` rather
  than trust the block.

**To load a genome:**
```python
from evo.loader import load_genome, load_genome_file, load_registry

g = load_genome_file("state/checkpoints/g-5c78df271984.json")   # one genome
gs = load_registry("state/genome_registry.json")                # the registry
```
Both **fail closed**: a tampered frozen block raises `GenomeRejected` naming the
key, and the genome never reaches scoring. `load_registry` refuses the whole
registry if any single entry is invalid — it does not silently skip.

### 2.2 The registry

`state/genome_registry.json` is the engine's only write target:

```json
{
  "schema": "genome_registry/1",
  "generations": [ { "generation": 1, "population_size": 16, "survivors": 2,
                     "veto_rate": 0.875, "best_three": ["g-..."], "seed": 42 } ],
  "genomes": { "g-...": { "genome_id": "...", "genome_hash": "...",
                          "generation": 1, "origin": "engine:seed",
                          "status": "SURVIVOR", "score": 0.61,
                          "failed_vetoes": [] } }
}
```

`status` is one of `SURVIVOR`, `REJECT`, `INCOMPLETE`. `INCOMPLETE` means a
composite term could not be computed from real evidence — it is **not** a pass
and **not** a zero.

### 2.3 The proposal packet (for the human)

`state/proposals/packet-gen-<n>.json` is `HEAD_OF_DESK_PROPOSAL/1.0.0`. It
carries `auto_promote: false` and `decision_required: "HEAD OF DESK"`. Every
proposal inside it carries the tests that were run; a proposal with an empty test
list cannot be built (`ProposalError`).

### 2.4 Lineage (for the Lab view)

`state/lineage.jsonl` is append-only JSONL, one record per genome:

```json
{"genome_id":"g-...","generation":2,"parents":["g-..."],
 "operators":[{"op":"perturb","gene":"signal.bars","from":12,"to":14}],
 "seed":42,"status":"SURVIVOR","score":0.61,"failed_vetoes":[],
 "repairs":[],"origin":"engine:mutation","rng_state":{...}}
```

`rng_state` is what makes the genome reconstructable. **FRONTEND:** the fields
you need for a lineage graph are `genome_id`, `parents`, `operators[].op`,
`status`, `score`, `failed_vetoes`. `evo.lineage.Lineage.table(generation)`
returns exactly that as rows.

---

## 3. Direction B — the engine loads the desk's output

### 3.1 The evidence report (BACKTEST → engine)

The engine's loop takes an `evidence_for(spec)` callable. Whatever you inject
must return a report in the shape the desk's backtest already emits:

```python
{
  "net_return": 0.18,          # net of costs
  "max_drawdown": 0.05,        # fraction
  "trade_count": 110,
  "rug_exposure": 0,           # integer count of rug exposures
  "win_rate": 0.65,
  "bars_evaluated": 300,
  "episodes": [ {"day": 20000, "net_return": 0.004}, ... ],   # required
  "source": "BACKTEST",        # label; "SYNTHETIC_DIAGNOSTIC" for fixtures
  # optional, but a missing one is a VETO, not a pass:
  "wilson": {...}, "monte_carlo": {...}, "deflated_sharpe": {...},
  "pbo": {...}, "neighbors": 0.7, "retention": 0.6,
  "red_team": {...}, "survivorship": {...},
}
```

**Inject it like this:**
```python
from engine_entrypoint import GeneticAlgo

app = GeneticAlgo("state", seed=42, population=16)
reports, packet, loop = app.run_learning(
    bars, generations=3, fee_bps=10.0, slippage_bps=5.0,
    source="BACKTEST", campaign="gen-1",
    evaluator=my_backtest_evaluator,     # <-- your BACKTEST entry point
)
```

`evaluator(spec, bars, start, end, fee_bps, slippage_bps)` is called through
`selfbacktest.walkforward.SelfBacktester`, which enforces the cost floor at the
boundary and applies the walk-forward windows and the holdout lock.

**If you omit `evaluator`,** the engine falls back to a deterministic
**synthetic diagnostic** source. That path exercises the instrument, not a
market, and stamps `source: "SYNTHETIC_DIAGNOSTIC"`. Never present its output as
a measurement.

### 3.2 The desk's trades (live → engine)

`live.journal.TradeJournal.ingest(path)` reads a **JSONL** file, one trade per
line, and is idempotent on `trade_id`:

```json
{"trade_id":"T-001","strategy_id":"g-5c78df271984",
 "entry_ts":1700000000,"exit_ts":1700001800,
 "net_return":-0.01,"regime_id":"high_vol"}
```

Required fields: `trade_id`, `strategy_id`, `entry_ts`, `exit_ts`, `net_return`,
`regime_id`. `exit_ts` must be after `entry_ts`; `net_return` must be ≥ −1.
Re-ingesting the same file yields `(0 new, N skipped)`.

```python
result = app.ingest_trades("desk_trades.jsonl")
# -> {"new": 60, "skipped": 0, "attribution": [...],
#     "divergence": [...], "losing_regimes": [...]}
```

### 3.3 Cost floors (the boundary the engine will not cross)

`bt.costs.check_costs(fee_bps, slippage_bps)` raises `CostFloorBreach` naming the
field and the floor. It is enforced at three boundaries: before the simulator
runs, at the engine boundary, and before the search starts. **Do not pass
sub-floor costs to get a better number** — the call will refuse.

---

## 4. What the engine will never do

| It will not | Because |
|---|---|
| change a risk limit | the policy is sealed literals with a digest pin |
| sign a transaction | no key material exists in the package |
| move funds | no custody path exists |
| promote itself | `auto_promote: false`; a human signs |
| write anywhere but the genome registry | single write target, by design |
| reach the network | no network module is imported (AST-verified) |
| execute a string | no `eval`/`exec`/dynamic import (AST-verified) |

If an integration requires any of the above, **stop and escalate** — that is a
design change, not a wiring change.

---

## 5. Minimal end-to-end wiring

```python
from engine_entrypoint import GeneticAlgo
from evo.loader import load_registry

# 1. the desk's bars, and the desk's evaluator
bars = load_bars_from_backtest()          # your ingestion
app = GeneticAlgo("state", seed=42, population=16)

# 2. run the loop against the desk's own scoring
reports, packet, loop = app.run_learning(
    bars, generations=3, evaluator=backtest_evaluator,
    source="BACKTEST", campaign="gen-1",
)

# 3. hand the survivors to BACKTEST for the full validation
for gid in reports[-1]["best_three"]:
    genome = load_registry("state/genome_registry.json")  # or the checkpoint file
    send_to_backtest(gid)

# 4. the packet goes to the human, not to production
#    packet["auto_promote"] is False; packet["decision_required"] == "HEAD OF DESK"
```

---

**DISCLAIMER:** As an AI Agent, I cannot provide legally protected, personalized
investment advice. This analysis is for informational purposes only and does not
constitute investment advice or recommendations. Consult a licensed financial
advisor before making investment decisions.
