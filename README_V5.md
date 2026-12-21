# Genetic Algo v5 — how to run it

## What is in this ZIP

```
genetic_algo/
  engine_entrypoint.py     the CLI: learn / train / route / regimes / status
  data/bars.py             the real-bar loader (real by default, synthetic refused)
  data/bars/               a 3-symbol sample of real Binance Vision bars
  evo/                     the search: loop, operators, fitness, regime_search,
                           evidence_pool, retired_families
  learning/                training round, multi-symbol round, memories
  proposals/               the environment-to-strategy proposal layer
  bt/                      the backtest adapter, gates, verdicts, costs
  security/                the frozen wall, policy constants, loader
  regime_identity.py       timeframe-aware regime identity and naming
  strategy_registry.py     approved / discarded / blocked lists, spec storage
  precursor.py             the precursor analyser
  patterns.py              candlestick pattern identifier
  symbiote.py              the tamper-evident vault (hash manifest)
  tests/                   the full suite
  docs/                    SOURCE_CHANGES_V5.md, TEST_RECORD_V5.md, STATUS_V5.md
  scripts/fetch_bars.py    the real-data fetcher
```

## Quick start

```bash
cd genetic_algo
python -m pytest tests -q
```

Expected: **157 passed, 20 subtests passed.**

## Running the training round

The ZIP ships a **3-symbol sample** of real bars so the tests and a smoke run
work out of the box. For a full run, fetch the whole universe first:

```bash
python scripts/fetch_bars.py \
  --table data/universe/listing_table.json \
  --out data/bars \
  --symbols BTCUSDT,ETHUSDT,BNBUSDT,XRPUSDT,ADAUSDT,SOLUSDT,DOGEUSDT,LINKUSDT,LTCUSDT,DOTUSDT,AVAXUSDT,TRXUSDT,WAVESUSDT,MATICUSDT,EOSUSDT,ETCUSDT \
  --workers 12
```

That downloads ~125 MB and takes a few minutes. Then:

```bash
# Train on real bars, pooled across symbols
python engine_entrypoint.py train --state state --timeframe 1h --samples 8

# Identify the environment and look up what works there
python engine_entrypoint.py route --state state --timeframe 1h

# The regime book and the strategy lists
python engine_entrypoint.py regimes --state state
```

## The synthetic mode

Synthetic bars exist for tests only and are **refused** unless explicitly
allowed:

```bash
# This is refused:
python engine_entrypoint.py train --state state --source synthetic
#   -> refusing --source synthetic without --allow-synthetic

# This works, and is for tests only:
python engine_entrypoint.py train --state state --source synthetic --allow-synthetic
```

No production path can silently fall back to a random walk.

## What the engine will and will not do

**Will:** load real bars, identify environments by timeframe and fingerprint,
pool evidence across symbols, run the veto set, propose and backtest strategies
per environment, populate the approved list, run the monthly review, write
per-generation reports with lineage.

**Will not:** change a risk limit, sign a transaction, move funds, promote
itself, or write to any table other than the genome registry. It holds no key
material and routes no orders.

## Requirements

Python 3.11. No third-party packages beyond `pytest` for the test suite. The
engine itself is standard library only — no network calls at runtime, no `eval`,
no dynamic imports.

**DISCLAIMER:** As an AI Agent, I cannot provide legally protected, personalized
investment advice. This analysis is for informational purposes only and does not
constitute investment advice or recommendations. Consult a licensed financial
advisor before making investment decisions.
