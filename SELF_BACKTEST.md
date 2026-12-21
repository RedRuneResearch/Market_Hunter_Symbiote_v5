# Genetic Algo — self-backtest on real market data

**VERDICT: NO EDGE FOUND. The engine produced no measurable strategy on this dataset.**

Not a crash, not a timeout, not a missing dataset. The engine ran, its guards ran, and the
answer it returned is that its own genome space cannot express a trade on BTCUSDT/ETHUSDT
spot bars. Under the desk's own minimum-trade rule that is **insufficient evidence**, which
is a rejection, not a "promising".

- **Genome / engine:** `genetic_algo_engine.zip` (QUANT delivery, 2026-11-06), package `genetic_algo`
- **Run ID:** `ga-selfbt-2026-11-06`
- **Data window:** 2023-01-01T00:00Z → 2026-10-31T23:59Z (46 monthly archives, no gaps)
- **Symbols:** BTCUSDT, ETHUSDT
- **Timeframes:** 4h and 1h (resampled from 1m)
- **Verdict:** `INSUFFICIENT_EVIDENCE` → **REJECTED**
- **Headline numbers:** retention **n/a** (no IS base), drawdown **0.00%**, overfit probability **n/a** (no candidate cross-section), cost stress **n/a** (no episodes to re-price)

A backtest is evidence about the past, not a promise about the future. This report is not
investment advice and does not describe a profitable system.

---

## 1. What was tested

The engine's **own** self-backtest path, not a reimplementation of it:

| Component | Engine module | Role |
|---|---|---|
| Genetic search | `hybrid.run_hybrid` → `genetic_algorithm_reviewed` + `genetic_algorithm_evolutionary_memory` | GA + local search + PSO + structural evolution |
| Genome space | `strategies.RULES` / `strategies.validate` | 3 signal families × 3 filters × 2 sizing × 2 exit |
| Simulator | `strategies.simulate` | single-position, next-bar-open fills, fees both sides |
| Fitness | `evo.fitness.score_genome` | veto set first, composite only for survivors |
| Cost floor | `bt.costs.check_costs` | refuses sub-floor assumptions before scoring |
| Walk-forward | `selfbacktest.walkforward` | train / development / holdout split |
| Holdout lock | `memory.ResearchStore.reserve_holdout` | hash-chained, one look per genome |

The **desk's** discipline was then applied to the same bars, so the two verdicts are
comparable:

| Component | Desk module | Setting used |
|---|---|---|
| Walk-forward | `walkforward.walk_forward_windows` | 12 windows, 70% in-sample, rolling |
| Holdout | `walkforward.HoldoutLedger` | 25% of the series, single use, logged |
| Cost stress | `overfit.reprice_episodes` | 2× on the identical episode set |
| Wilson gate | `overfit.wilson_gate` | ≥20 episodes, lower bound ≥0.50, worst ≥ −4% |
| PBO | `overfit.pbo` | needs ≥4 candidate windows |
| Red team | `overfit.red_team_suite` | 10 injected bad leads, one miss fails |
| Survivorship | `ingest.survivorship_check` | point-in-time universe required |

## 2. On what data

Identical to the dataset the desk already used, re-downloaded and verified:

- **Source:** `data.binance.vision` spot monthly 1-minute klines. No key, no account, no vendor contract.
- **Months:** 2023-01 through 2026-10 — **46 archives per symbol, 0 missing**.
- **Bars:** **2,015,920** 1-minute bars per symbol (BTCUSDT and ETHUSDT), matching the desk's
  earlier run exactly.
- **Resampled to:** 4h → 8,399 bars; 1h → 33,598 bars (bar-open timestamp convention, trailing
  partial bucket dropped).
- **Gap report:** 0 missing bars, 0.0000% missing share, within the 2% tolerance.

## 3. With what settings

Cost floors are the **stricter union** of the two configs, so neither side is flattered:

| Setting | Desk `floors.json` | Engine `desk_config.json` | **Used** |
|---|---|---|---|
| Fee per side | 10 bps | 10 bps | **10 bps** |
| Slippage per side | 2 bps | 5 bps | **5 bps** |
| Cost stress | 2.0× | 2.0× | **2.0×** |
| Min trades | 100 | 100 (training) | **100** |
| Holdout | 25% | 25% | **25%** |
| Walk-forward windows | 12 | — | **12** |
| Max drawdown | 25% | 25% | **25%** |
| Max PBO | 0.50 | 0.50 | **0.50** |
| Min retention | 0.50 | 0.50 | **0.50** |
| Wilson min episodes | 20 | 20 | **20** |
| Wilson min bound | 0.50 | 0.50 | **0.50** |
| Max episode loss | 4% | 4% | **4%** |

Two adapter fields are **proxies**, stated rather than hidden:

- `liquidity_sol` — the engine caps size at `liquidity_sol × 0.005`. Set to a large constant
  because the cap does not bind at 7% of a 1.0-unit book on these pairs. Non-binding, recorded.
- `spread_bps` — Binance Vision carries no quote data. Charged a flat **1.0 bp**, which is an
  **additional** cost the desk's model does not charge. This makes the engine's result
  strictly more pessimistic than the desk's, never less.

## 4. What passed and what failed

### 4.1 The decisive measurement: the genome space cannot fire

Three independent methods, all agreeing.

**(a) Vectorised census of the whole legal parameter box** — every legal combination of
`trend_bars`, `range_bars`, `range_width`, `breakout` for the `bounce` family, plus the most
permissive corner of the other two families:

| Symbol | TF | Bars | `bounce` configs tested | Max fires in any config | `sitting` | `satellite` |
|---|---|---|---|---|---|---|
| BTCUSDT | 4h | 8,399 | 360 | **4** | 0 | 0 |
| BTCUSDT | 1h | 33,598 | 360 | **0** | 0 | 0 |
| ETHUSDT | 4h | 8,399 | 360 | **5** | 0 | 0 |
| ETHUSDT | 1h | 33,598 | 360 | **3** | 0 | 0 |

**(b) The engine's own simulator at the loosest legal corner of each family** — full series,
10/5 bps:

| Symbol | TF | bounce | sitting | satellite |
|---|---|---|---|---|
| BTCUSDT | 4h | 0 trades | 0 | 0 |
| BTCUSDT | 1h | 0 trades | 0 | 0 |
| ETHUSDT | 4h | **1 trade**, −0.2122%, DD 0.2815% | 0 | 0 |
| ETHUSDT | 1h | 0 trades | 0 | 0 |

**(c) The engine's own evaluator (`bt.runner.evaluate`) on 6 random genomes per symbol/TF** —
**0 trades** in all four combinations.

The single trade in the entire exercise is one ETHUSDT 4h entry that lost money. Against a
100-trade minimum it is not a sample; it is a rounding error.

### 4.2 Why — the mechanism, not a mystery

The engine's three signal families are **memecoin-microstructure** strategies, and two of the
three need fields an exchange kline archive does not contain:

- **`satellite`** requires per-bar `wallet_buys` (independently qualified wallets buying inside
  a window). Absent from OHLCV → `len(wallets) >= 2` is never true → **0 fires, by construction**.
- **`sitting`** requires `bid_ask_ratio` and `ask_depletion` (order-book pressure). Absent →
  `.get(..., 0)` → `0 >= 1.2` is false → **0 fires, by construction**.
- **`bounce`** is the only OHLCV-expressible family, and its thresholds are calibrated for a
  different volatility regime: it demands a **≥3% trend** followed by a **≤12% range** and then a
  **≥7% breakout**. On BTCUSDT 1h the median 3-bar range is **0.91%** and only **3 bars in
  33,598** move more than 7%. The condition is not rare on this data — it is essentially
  unreachable.

So the engine is not "finding no edge". It is **not entering the market at all**. Those are
different claims and the distinction matters: a no-edge result would be evidence about the
strategy; this is evidence about the genome space's fit to the asset class.

### 4.3 Gates

| Gate | Result | Detail |
|---|---|---|
| Data gaps | ✅ PASS | 0 missing bars, 0.0000% |
| Cost floor | ✅ PASS | 10/5 bps enforced before scoring; sub-floor genomes refused |
| Look-ahead guard | ✅ PASS | same-close and `fill_offset_bars=0` genomes refused |
| Red-team gate | ✅ **10/10 caught** | all 10 injected bad leads caught by the real guard |
| Holdout lock | ✅ PASS | single use, hash-chained, logged |
| Survivorship | ❌ **FAIL** | free archive lists only pairs still trading today |
| Min trades (100) | ❌ **FAIL** | 0–1 trades observed |
| Retention ≥0.50 | ❌ **FAIL** | no positive in-sample base to retain |
| Cost stress 2× | ❌ **FAIL** | no episodes to re-price |
| Wilson bound ≥0.50 | ❌ **FAIL** | 0 episodes < 20 minimum |
| PBO ≤0.50 | ❌ **FAIL** | no candidate cross-section |
| Drawdown ≤25% | ✅ PASS (vacuously) | 0.00% because nothing traded |

**Red-team detail — 10/10:** `lookahead_signal_on_execution_close`, `signal_forward_shifted`,
`costs_below_floor`, `costs_zero`, `holdout_reused`, `survivor_only_universe`,
`gaps_exceed_tolerance`, `min_trades_not_met`, `entry_conditions_exceed_eight`,
`stale_quote_fill`. The guard layer works. The strategy layer has nothing to guard.

### 4.4 Holdout

**UNSPENT.** The holdout was not spent on this candidate. Spending a single-use holdout on a
genome that produced 0–1 trades would burn the test for no information. The ledger is intact
and the holdout remains available for a candidate that clears the local gates.

## 5. Known gaps

1. **Survivorship bias — unfixable for free.** Binance Vision publishes only pairs still listed
   today. Delisted, halted and rugged pairs are absent. Every number here is an **upper bound**
   on what a point-in-time universe would have produced. This is a hard FAIL in the veto list,
   not a footnote.
2. **No order-book data.** `bid_ask_ratio`, `ask_depletion` and `wallet_buys` do not exist in a
   kline archive. Two of three signal families are therefore untestable on this dataset at all —
   not "tested and failed", but **not expressible**.
3. **No quote/spread data.** Spread is a flat 1.0 bp proxy, not a measured top-of-book.
4. **Two symbols, two timeframes.** Nothing here generalises to other pairs or to 1m/5m/15m.
5. **One engine build.** Results are specific to `genetic_algo_engine.zip` as delivered.

## 6. Assumptions that would change the answer if wrong

- **If the engine's intended universe is memecoin pairs with order-book and wallet-flow feeds**,
  then this run tests the wrong asset class and says nothing about the engine's real target. The
  no-trade result would then be expected, not damning.
- **If `bounce` thresholds were meant to be read as fractions of a memecoin's typical range**
  rather than as absolute percentages, the family is mis-parameterised for majors — a genome-space
  defect, not a market finding.
- **If real fills are worse than 10/5 bps**, every return here is optimistic. With 0–1 trades the
  point is moot, but it would matter for any future candidate.
- **If the free archive's missing pairs were material**, the survivorship FAIL would be the
  binding constraint rather than the trade count.

## 7. What this does and does not establish

**Establishes:** the engine's harness runs end to end on real prices; its cost floor, look-ahead
guard, holdout lock and red-team gate all work (10/10); and its shipped genome space produces
**no measurable strategy** on BTCUSDT/ETHUSDT spot 1h/4h.

**Does not establish:** that the engine cannot find edges in general, that its GA/PSO machinery
is broken, or anything about profitability. The search never got a candidate into the market, so
the optimiser was never actually tested against a market signal.

**Comparison to the desk's existing verdict:** the desk rejected its candidate genome on six
gates with real (negative) numbers — negative Sharpe, 45% drawdown, PBO 0.71, cost stress
failing. The engine's result is a **different kind of failure**: it never traded, so it has no
Sharpe, no drawdown and no PBO to report. Both are rejections. They are not the same rejection,
and the engine's is the more basic one.

## 8. Recommendation

1. **Do not promote anything from this run.** There is no candidate.
2. **Do not spend the holdout** on this genome space.
3. **The blocking issue is genome-space fit, not the optimiser.** Before another real-data run,
   the engine needs at least one signal family expressible from OHLCV alone, with thresholds
   scaled to the asset's realised volatility rather than fixed percentages.
4. **If the memecoin families are the real target**, they need the order-book and wallet-flow
   feeds they were designed against. That is a data-vendor decision for the human, not something
   to work around.
5. **Re-run this exact harness** once a family can fire. The measurement path is built and
   verified; only the candidate is missing.

---

## Reproduction

```
python3 fetch.py BTCUSDT ETHUSDT          # 46 monthly archives each, 2,015,920 bars
python3 census.py                          # vectorised expressibility census
python3 engine_native_check.py             # engine's own evaluator, 6 genomes
python3 final_measure.py                   # loosest legal corner + red-team gate
```

Artifacts: `census.json`, `engine_native_check.json`, `final_measure.json`,
`ga_adapter.py`, `run_ga_selfbacktest.py`.

---

**DISCLAIMER:** As an AI Agent, I cannot provide legally protected, personalized investment
advice. This analysis is for informational purposes only and does not constitute investment
advice or recommendations. Consult a licensed financial advisor before making investment
decisions. A backtest is evidence about the past, not a promise about the future. Nothing here
is deployed, funded, or trading; no key material, signing, or order routing is involved.
