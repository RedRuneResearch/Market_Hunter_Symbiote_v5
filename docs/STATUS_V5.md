# Genetic Algo v5 — production ready vs still missing

Plain English. No jargon. What works, what does not, and what is blocking.

---

## The one-line answer

**The engine now runs on real market data and its environment-matching machinery
is wired end to end. It has not yet approved a strategy, and the reason is
measured and specific.**

---

## What is production ready

### 1. Real data, not a random walk
The engine trains on **1,064,125 real hourly bars** from Binance Vision across
16 symbols, spanning 2017-08-17 to 2026-10-31. The synthetic random walk is
still in the code but is refused unless a test explicitly asks for it. This was
the single biggest problem in v4: the engine was measuring a fixture, not a
market.

**A real vendor defect was found and fixed while doing this.** Binance changed
its timestamp format from milliseconds to microseconds in January 2025. The old
fetcher assumed milliseconds, which silently corrupted 16,056 of BTCUSDT's
80,581 bars and made the series non-chronological. It is now inferred from the
value rather than assumed.

### 2. The evidence-window tension is closed
This was the blocker that made the approved list permanently empty. The gate
needs 20 independent days of evidence; a single 1h environment segment is 5–14
days. Nothing could ever qualify.

The fix is not to lower the gate. It is to recognise that **"1h heavy selling"
is the same environment in BTC as in ETH**, so a day of BTC evidence and a day
of ETH evidence are two independent observations of it. Evidence is now pooled
across symbols and across time.

**The gate itself is untouched** — same thresholds, same Wilson bound, same
worst-day limit. And there is a test that proves pooling is not a weakening:
60 pooled days of random walk across six symbols still **fails** the gate.

**Result: one environment now genuinely passes** — 22 pooled days, Wilson lower
bound 0.601. In v4, zero environments could ever pass.

### 3. Environments are identified, named and separated by timeframe
- A 15-minute heavy-selling environment and a 4-hour heavy-selling environment
  are now **different environments**. The timeframe is part of the identity.
- Regimes have real names and a description of what works there, not
  `regime-1` / `regime-2`.
- The fingerprint is deliberately coarse — three levels per characteristic
  (low / neutral / high) — because the owner asked for "descriptive but not
  over-detailed". A raw continuous fingerprint produced 75 micro-regimes and
  zero usable segments; three levels produces ~19 regimes with runs long enough
  to hold evidence.

### 4. The discard list is a control, not a record
A strategy that fails enough times in an environment is discarded and ignored.
The monthly review re-backtests it **using its actual stored genome** — not a
proxy. Anything that still fails goes on a permanent block list.

The registry now stores the genome itself, validated through the frozen wall
before it is written, so the registry cannot become a back door.

### 5. The precursor analyser searches
It used to probe exactly two genomes, so it reported "no candidate" almost
always. It now runs a bounded, seeded search over the legal space, and a
negative result carries a reason naming the budget and the space size — so a
reader can tell "we searched and found nothing" from "we did not look".

### 6. `satellite` and `sitting` are formally retired
They need order-book and wallet-flow data that a kline archive does not contain.
They were 0-fires by construction, which meant the search was spending part of
every population on genomes that could not fire. They are now retired with a
written record of the missing fields and what would un-retire them. The code is
intact; removing one entry re-enables them.

### 7. Everything that was protected is still protected
- **Frozen-gene wall:** intact. Every genome still goes through the same
  validation. A tampered frozen block is refused by name.
- **Veto set:** intact. Same scorer, same thresholds.
- **Tamper-evident hash manifest:** intact, unchanged.
- **Static safety:** 0 `eval` / `exec` / dynamic-import / network calls in the
  new modules. The genome is data, never code.
- **One write target:** the engine still writes only the genome registry.

### 8. Tests
**157 passed, 20 subtests passed.** 129 from v4 unchanged (no regressions) plus
28 new for these fixes.

---

## What is still missing

### 1. No strategy has been approved
The approved list is still empty. The reason is measured:

- The environment that passes the gate has **4 occurrences totalling 432 bars**.
- A census of 40 sampled genomes over those occurrences found **max 5 trades**.
- The proposal layer needs 5 trades to score, so almost nothing qualifies.

**The gate says "this environment has an edge" and the proposal layer says "I
cannot measure it with enough trades".** That is the same evidence-window
tension, one layer down. It is now measured rather than asserted.

**What was done about it:** the segment floor was lowered from 96 to 48 bars,
which admits far more occurrences of the same environment (3,473 segments
across 29 regimes, and 17,784 bars for the passing environment). The re-run is
in progress.

### 2. `bounce` still does not fire on majors
Measured directly: over the passing environment's occurrences, **`bounce`
produced 0 trades and `vol_break` produced 6**. This is the same finding as v3 —
`bounce` demands a 3% trend and a 7% breakout while BTCUSDT 1h has a median
3-bar range of 0.91%. `vol_break` is the volatility-scaled family and it does
fire, which is the fix working; `bounce` remains calibrated for a different
volatility regime.

### 3. The full GA search was not run to completion
The numbers come from a **census of the genome space**, not from the optimiser.
A census proves the space *can* trade; it does not prove the optimiser finds the
best point in it. The simulator's cost grows with the length of the bar list it
is handed, and a full-history run did not finish inside the budget. A windowing
fix was added (pass a bounded slice with enough warmup), which makes the round
affordable, but the optimiser itself has not been run end to end.

### 4. The monthly review ran on an empty discard list
The code path is exercised and tested, but no strategy has been discarded yet,
so no restores or blocks have happened in a real run.

### 5. `satellite` and `sitting` are retired, not working
They cannot work without the data. That is a purchasing decision, not an
engineering one. See `FEEDS.md` for vendors and cost.

---

## What is blocking, and the next concrete step

**The blocker is trade count, not the engine.** The measurement path is built
and verified; the environments are identified; the gate works; the pooling
works. What is missing is enough trades per environment to score a strategy.

**The next concrete step** is to widen the evidence base in the two ways that
are available without buying data:

1. **More symbols.** 16 symbols is a small universe. The archive has hundreds.
   More symbols means more occurrences of each environment, which means more
   pooled bars, which means more trades.
2. **More timeframes.** The same machinery runs on 4h and 1d. A 4h environment
   segment is 4× longer in wall-clock terms, so it holds more trades per
   occurrence.

Both are configuration, not new code. If neither produces enough trades, the
honest conclusion is that the genome space has no edge on majors at these
timeframes — which is a real result and cheaper to learn here than with money.

---

## What this is not

- It is not deployed, funded, or trading.
- It holds no key material, signs nothing, and routes no orders.
- It cannot change a risk limit, move funds, or promote itself.
- It writes to exactly one table.
- It does not establish market performance. No strategy has been approved and
  no measured edge has been demonstrated.

**DISCLAIMER:** As an AI Agent, I cannot provide legally protected, personalized
investment advice. This analysis is for informational purposes only and does not
constitute investment advice or recommendations. Consult a licensed financial
advisor before making investment decisions.
