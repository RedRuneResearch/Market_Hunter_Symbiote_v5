# Genetic Algo v5 — what changed, and why

This is the source-change record for the six fixes the owner asked for. Each
section names the file, shows the change, and explains the point of the wiring.
The code itself carries the same explanations as comments, so a reader can
follow it without this document.

The engine was **refactored, not rewritten**. `evo/loop.py`, the frozen wall,
the veto set, the tamper-evident hash manifest and the static-safety guarantees
are all intact and still enforced. The v3/v4 code paths still work.

---

## Fix 1 — real data is the default; synthetic is test-only

**Files:** `data/bars.py` (new), `engine_entrypoint.py`, `scripts/fetch_bars.py`

### The problem
The CLI trained on `synthetic_bars()` — a random walk generated inside the
entrypoint. A random walk has no edge, so every genome correctly failed and the
veto rate sat at 1.0. The number was real; it was a statement about the fixture,
not about the market.

### The change
`data/bars.py` is now the single place the engine obtains bars. It has two
sources and refuses the wrong one:

```python
def load_bars(timeframe="1h", *, symbols=None, root="data/bars",
              source="real", allow_synthetic=False, ...):
    if source == "synthetic":
        if not allow_synthetic:
            raise DataError(
                "synthetic bars refused: source='synthetic' requires "
                "allow_synthetic=True, which only test fixtures set. "
                "The default and only production path is source='real'."
            )
```

The CLI defaults to `--source real` and refuses `--source synthetic` without
`--allow-synthetic`. So no production invocation can silently fall back to a
random walk — the exact failure the owner asked to eliminate.

### A real vendor defect found while doing this
Binance Vision changed the `open_time` column from **milliseconds to
microseconds** starting with the 2025-01 archives. The original fetcher did
`int(raw) // 1000`, correct only for milliseconds. Applied to a microsecond
value it returned a timestamp 1000× too large, silently corrupting **16,056 of
BTCUSDT's 80,581 bars** and making the series non-chronological.

Fixed by inferring the scale from magnitude rather than assuming it:

```python
def to_seconds(raw):
    value = int(raw)
    if value >= 10 ** 15:   return value // 1_000_000   # microseconds
    if value >= 10 ** 12:   return value // 1_000       # milliseconds
    if value >= 10 ** 9:    return value                # seconds
    raise ValueError("implausible epoch value %r" % (raw,))
```

After the fix: 0 corrupted rows, strictly increasing, 2017-08-17 → 2026-10-31.

### Provenance
Every run carries a provenance record naming the vendor, the symbol list, the
native timeframe, the resample rule, the file digests, and **the fields the
archive does not contain**. That last part is what lets a retired family be
traced to a data gap rather than to a bad strategy.

---

## Fix 2 — the evidence-window tension, closed properly

**Files:** `evo/evidence_pool.py` (new), `regime_identity.py`,
`evo/regime_search.py`, `proposals/regime_proposal.py`, `learning/multi_symbol.py` (new)

### The problem
The Wilson gate needs 20 independent days. A 1h environment segment is 5–14
days. Nothing could ever qualify, so the approved list stayed empty.

### The four options, and what was chosen

| Option | Decision | Why |
|---|---|---|
| Pool across symbols sharing a regime and timeframe | **CHOSEN** | "1h heavy selling" is the same environment in BTC as in ETH. A day of each is two independent observations of it. |
| Carry evidence forward across segments of the same regime | **CHOSEN** | Two sightings of one environment are one evidence series. Resetting per segment throws away real evidence. |
| Scale the required episode count to the timeframe | **CHOSEN** | A 1d environment needs more calendar days to reach the same observation count. |
| Overlapping or longer segments | **REJECTED** | Overlapping windows are not independent, so they would inflate the sample without adding information — a quiet weakening. |

### The gate is untouched
`wilson_gate` still requires a lower bound of 0.50, a positive mean and a worst
day no worse than −4%. Pooling changes **which days are counted**, never **how
they are judged**.

### The proof it is not a weakening
`tests/test_v5_fixes.py::test_pooling_still_refuses_random_data` pools **60 days
of random walk across six symbols** and asserts the gate still refuses. It does:
Wilson lower bound 0.428 < 0.50. Pooling adds evidence, not leniency.

### Three sub-defects found by running it

**(a) The recognizer is stateful, so interleaving symbols broke it.**
`RegimeRecognizer` keeps a single `active` regime and a pending-confirmation
counter — right for a live feed, wrong for segmenting a universe. Measured: BTC
produced one 120-bar segment and ETH and SOL produced **none at all**.

Fixed with `TimeframeRegimeBook.classify()`, a stateless classifier: the same
fingerprint always yields the same key, whatever symbol or order it arrived in.

**(b) Regime ids were counter-based, so cross-symbol pooling never happened.**
BTC's heavy selling and ETH's heavy selling got different names. Fixed by
deriving the id from the quantised fingerprint itself:

```python
regime_id = "r-" + _fingerprint_id(vector)
```

Now both hash to the same id and their evidence pools. Measured: 81 segments
across 9 regimes, the top two appearing 31 and 30 times.

**(c) The fingerprint was over-detailed.**
The owner asked for characteristics that are "descriptive but not
over-detailed". A raw continuous fingerprint is over-detailed: measured on 6,000
real BTC 1h bars it produced **75 micro-regimes and zero usable segments**.
Reduced to three descriptive levels per feature (low / neutral / high), which is
the coarsest reading that still separates "heavy selling" from "mild selling".

**(d) The proposal layer measured on one segment.**
The environment that PASSED the pooled gate had its longest single occurrence at
144 bars, and no sampled genome produced the 5 trades needed to score there. The
gate said "this environment has an edge" and the proposal layer said "I cannot
measure it" — the same tension, one layer down. Fixed with
`propose_for_pooled_environment()`, which backtests on every occurrence and
pools the daily episodes.

---

## Fix 3 — the monthly review re-backtests the real spec

**File:** `strategy_registry.py`

### The problem
The registry stored a strategy id, not a genome, so the review reported
`spec not recoverable` and fell back to a proxy.

### The change
`record_outcome()` now takes a `spec`, validated through the frozen wall before
it is written:

```python
def _validated_spec(spec):
    from security.loader import package_strategy, validate_genome
    from strategies import validate as validate_strategy
    validate_strategy(spec)
    envelope = package_strategy(spec, generation=0, origin="registry:store")
    validate_genome(envelope)
    return spec
```

The spec is stored **once, on first sight**, and a later call with a different
spec for the same id is refused — an id must identify exactly one genome, or its
track record would be measuring two different things.

Two further gaps closed:
- `_record_failure()` now carries the spec across from the approved record, so a
  discarded strategy still has a genome for the review to re-test.
- A restored strategy keeps its spec, so it can be reviewed again next month.

The registry cannot become a back door: a tampered frozen block is refused by
`_validated_spec` before it is persisted.

---

## Fix 4 — the precursor analyser searches

**File:** `precursor.py`

### The problem
It probed exactly two genomes — the midpoint of `vol_break` and the midpoint of
`bounce` — so it reported `NO_CANDIDATE` almost always. That was a finding about
the probe, not about the market.

### The change
`_candidate_space()` is now a deterministic, seeded search over the families the
data can express, with an explicit budget (`SEARCH_BUDGET = 24`) and a fixed
seed. It always includes the neutral midpoint of each active family, so it can
never do worse than the old probe. Retired families are excluded by name, so the
budget is never spent on a genome that cannot fire.

A `NO_CANDIDATE` now carries a **reason** naming the budget and the space size,
so a reader can tell "we searched and the space has nothing" from "we did not
look".

---

## Fix 5 — `satellite` and `sitting` formally retired

**File:** `evo/retired_families.py` (new), `proposals/regime_proposal.py`,
`evo/regime_search.py`

### The decision
They are **retired**, and the reason is a fact about the data:

| Family | Needs | Archive has it? |
|---|---|---|
| `satellite` | `wallet_buys` | No — a kline archive has no wallet data |
| `sitting` | `bid_ask_ratio`, `ask_depletion` | No — a kline archive has no order book |

Neither field is synthesised anywhere, so both are **0-fires by construction**.
Leaving them in the genome space would mean the search spends part of every
population on genomes that cannot fire, and the veto rate would then be
measuring a data gap while looking like a finding.

### Retirement is a control, not a comment
`assert_active()` raises by name with the reason attached, and both the proposal
layer and the search read the same list. A caller cannot quietly put a retired
family back into a population.

### It is reversible
The code is intact and the bounds are unchanged. Removing one entry from
`RETIRED` re-enables the family — a human decision, not an engine one. Each
entry records the missing fields and what would un-retire it.

---

## Fix 6 — the end-to-end run on real data

**File:** `learning/multi_symbol.py` (new), `engine_entrypoint.py`

`MultiSymbolRound` runs the whole pipeline on real bars:

1. load real bars for every symbol (`data/bars.py`, real by default)
2. segment each symbol's history by environment (timeframe + fingerprint)
3. **pool** the evidence per (timeframe, regime) across symbols and segments
4. run the **unchanged** Wilson gate over the pooled series
5. propose + backtest per environment, on the pooled evidence
6. feed outcomes into the approved list, with the spec stored
7. monthly review of discarded strategies, re-backtesting the real spec

New CLI commands:

```bash
python engine_entrypoint.py train   --state state --timeframe 1h --samples 10
python engine_entrypoint.py route   --state state --timeframe 1h
python engine_entrypoint.py regimes --state state
```

`train` loads real bars by default. `route` computes the fingerprint from the
most recent real bar, so the live decision path is on real data too.

---

## What was preserved

| Guarantee | Status |
|---|---|
| Frozen-gene wall | Intact. Every genome still goes through `package_strategy` → `validate_genome`. |
| Veto set | Intact. `score_genome` is still the only scorer; gate thresholds unchanged. |
| Tamper-evident hash manifest | Intact. `symbiote.py` unchanged. |
| Static safety | Verified. 0 `eval`/`exec`/dynamic-import/network violations in the new modules. |
| Determinism | Preserved. Explicit seeds, no global RNG, sha256 not the salted builtin `hash`. |
| One write target | Preserved. The engine still writes only the genome registry. |
