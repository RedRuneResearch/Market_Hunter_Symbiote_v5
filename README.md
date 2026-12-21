# Market Hunter + Symbiote Vault v5 (patched)

**Offline quantitative research and strategy-promotion pipeline for the Binance top-25 majors.**

This repository holds two things:

1. **Patched Symbiote Vault v5**: the genetic-algorithm / regime-routing research engine ("Genetic Algo"), with six structural defects and data leaks repaired, plus a per-regime failure-memory ledger (`RegimeExclusionLedger`) that keeps failed strategy families blocked (`DO_NOT_RUN`).
2. **Market Hunter** (`hunter/`): a regime-aware mispricing scanner that searches the strategy space still *open* after those exclusions, across Binance spot, USD-M perpetual and funding-rate history from 2020 to 2026. It uses a strict in-sample / out-of-sample split and a Harvey–Liu–Zhu multiple-testing ledger that records every trial.

> **Safety:** offline research only. Nothing here trades live, holds wallet or exchange keys, signs transactions or routes orders. Any use of capital needs a human decision (see [Safety notice](#safety-notice)).

---

## Contents

- [What was fixed in Symbiote v5](#what-was-fixed-in-symbiote-v5)
- [Per-environment failure memory](#per-environment-failure-memory-regimeexclusionledger)
- [Market Hunter architecture](#market-hunter-architecture)
- [Dec 21, 2026 scan results](#dec-21-2026-scan-results-binance-20202026)
- [Repository layout](#repository-layout)
- [Quickstart](#quickstart)
- [Reports and evidence](#reports-and-evidence)
- [Safety notice](#safety-notice)

---

## What was fixed in Symbiote v5

The original v5 handoff had six structural defects and data leaks. Each one is repaired in this copy and covered by a regression test in `tests/test_v5_repairs.py`. Full details are in [`REPORT_2026-12-20.md`](REPORT_2026-12-20.md).

| # | Defect | Root cause in original v5 | Fix |
|---|---|---|---|
| 1 | **Router crash** | `MultiSymbolRound.__init__` never built `self.router`, so `GeneticAlgo.route()` raised `AttributeError`. | `learning/multi_symbol.py` now builds `RegimeExclusionLedger` and `EnvironmentRouter(..., exclusions=...)`. |
| 2 | **Training vs. online regime-key mismatch** | `classify()` hashed quantised 5-feature vectors to `1h:r-<8hex>`, while `observe()` ran a continuous `RegimeRecognizer` that made up keys like `1h:regime-1`. | A shared `TimeframeRegimeBook.canonical_key()` in `regime_identity.py`. `observe()` now uses the same canonical quantised key with 3-bar confirmation hysteresis (for example five inputs of `0.4` give `1h:r-44389a61` on both paths). |
| 3 | **Registry `OBSERVED` promotion, 1-failure discard and double counting** | `approved_for()` returned `OBSERVED` (weight 0) rows; one failure marked a record `DISCARDED`; `MultiSymbolRound.run()` and `ProposalLayer` both called `record_outcome()`. | Approval is limited to `PROBATION`, `APPROVED` and `CONFIRMED` with `weight > 0`. `DISCARD_AFTER_FAILURES = 3` (the state stays `WARNING` until then unless `hard_block=True`). A `record_outcome=False` flag stops the double count. |
| 4 | **Vault integrity (`symbiote.py`)** | `all(result.get('gates', {}).values())` passed on `{}` or missing `gates`, and the `FILES` manifest left out the regime, routing, registry, `evo/`, `learning/`, `proposals/` and policy layers. | `_validate_gates()` rejects missing, empty or non-`True` gates. `FILES` grew to cover the whole environment, routing, registry, exclusions, evolution, learning, proposal and policy layers, including the `hunter/` modules. |
| 5 | **Lookahead and data leaks** | Forced refresh at the last bar and future `min_bars` peeking; `simulate()` read the fill bar's `liquidity_sol`/`spread_bps` at the bar open; `resample()` kept partial daily candles; `_pooled_day` truncated `symbol[:4]`, which caused collisions. | Strictly prefix-invariant `causal_regime_labels()` in `evo/regime_search.py`; open-fill sizing and spread use `bars[i-1]`; `data/bars.py:resample()` drops incomplete buckets (`drop_incomplete=True`); `_pooled_day()` hashes the full symbol with SHA-256. |
| 6 | **No per-environment failure memory** | Nothing structured blocked dead strategy families per regime. | `RegimeExclusionLedger` (`regime_exclusions.py`, `regime_exclusions.json`) plus per-regime tracking in `learning/loss_memory.py`, wired into `EnvironmentRouter`. |

### Per-environment failure memory (`RegimeExclusionLedger`)

- Every failed `(strategy_family, regime_label)` pair is recorded in `regime_exclusions.json` as `DO_NOT_RUN`.
- `EnvironmentRouter.route()`, `is_usable()`, `excluded_families()` and `open_strategy_space()` respect the ledger, so routing and search only consider families that have not already failed in that regime.
- After the Dec 20 evaluation, `vol_break` and `bounce` are excluded in every 6-label regime, and `range_mean_reversion` is excluded in `RANGE`. That leaves `momentum_4h_1d`, `funding_basis`, `volatility_expansion` and `deep_pool_memecoin_scalp` (plus `range_mean_reversion` outside `RANGE`) as the open space Market Hunter searches.
- The Dec 20 majors evaluation found **no** strategy–regime pair that reached `PASS_TO_PAPER`. The repaired earned-regime selector stayed 100% in cash. This is why the search moved to new families.

---

## Market Hunter architecture

| Module | Role |
|---|---|
| `hunter/regime_6label.py` | Causal 6-label regime classifier: `UP_TREND`, `UP_VOLATILE`, `RANGE`, `DOWN_TREND`, `DOWN_VOLATILE`, `THIN`. Every label uses only data available at that bar. It covers about 98.5% of 1h bars, compared with about 20.5% confirmed by v5's 243-key labeler. |
| `hunter/data_feeds.py` | Loads spot 5m bars and resamples them to 1h. Downloads and caches Binance USD-M futures funding rates and perp 1h klines from the public `https://data.binance.vision` archive (no API key). Writes `hunter/cache/manifest.json` with URL and UTC provenance per symbol. Maps `SHIB` to `1000SHIBUSDT` with a 1000x price scale. |
| `hunter/scanner.py` | `MarketHunter`: runs the candidate families (`funding_basis`, `momentum_4h_1d`, `volatility_expansion`, and the other open families) across `ALL` regimes and each of the 6 labels. Applies round-trip cost hurdles, the IS/OOS split, survival rules and the multiple-testing bar, then writes the reports. |
| `hunter/run_hunter.py` | CLI entry point: `python -m hunter.run_hunter` (options: `--refresh-data`, `--no-fetch`, `--symbols`, `--output-dir`, `--exclusions-path`, `--append-trials`). |

**Strict IS / OOS split**

- In-sample (IS): trades before `2024-07-01 00:00 UTC`.
- Out-of-sample (OOS): trades on or after `2024-07-01 00:00 UTC`. OOS data is never used for tuning.
- Trades that straddle the boundary are excluded from both sides.

**Multiple-testing ledger (`reports/trials.csv`)**

- Every candidate × regime pair is logged as one trial, whether it passed or failed. The Dec 21 run logged **98 trials** across the open families and 7 regime buckets.
- Harvey–Liu–Zhu (HLZ) bar: canonical `t > 3.00`. Bonferroni-adjusted for 98 trials: `t >= 3.48`.
- `--append-trials` keeps earlier trials in the ledger, so the trial count (and the adjusted bar) keeps growing honestly as more ideas are tested.

**Cost-hurdle dead-end filtering**

- A candidate is dropped as a dead end when its IS gross return is at or below the round-trip cost (typically 0.30%), when its IS net EV is ≤ 0, when it has fewer than 30 IS trades, or when its IS t-stat is below 2.0.
- Every dropped trial and its drop reason are listed in section 4 of `reports/mispricings.md`, so dead ends are not re-tested by accident.

---

## Dec 21, 2026 scan results (Binance 2020–2026)

**Data:** 22 of the Binance top-25 majors · **1,122,494** spot 1h bars · **1,102,660** USD-M perp 1h bars · **140,571** funding events.
**Trials:** 98 logged · 35 survived IS · **7 OOS-confirmed** · 63 dead ends dropped. 4 of the OOS-confirmed candidate–regime pairs clear the Bonferroni HLZ bar `t >= 3.48`.

### OOS-confirmed survivors

| Rank | Candidate | Family | Regime | IS n | IS net | IS PF | IS t | OOS n | OOS net | OOS PF | OOS t | Bonferroni HLZ |
|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | `fb_carry_pos_168h` | funding_basis | ALL | 857 | +0.750% | 29.52 | +25.11 | 49 | +0.191% | 8.67 | +5.14 | PASS |
| 2 | `fb_carry_pos_168h` | funding_basis | UP_VOLATILE | 191 | +0.810% | 97.94 | +12.24 | 35 | +0.199% | 13.79 | +4.61 | PASS |
| 3 | `mom_ts_1d_donch20_long` | momentum_4h_1d | ALL | 566 | +7.789% | 2.34 | +5.93 | 356 | +3.500% | 1.62 | +2.57 | PASS |
| 4 | `mom_ts_1d_donch20_long` | momentum_4h_1d | UP_VOLATILE | 229 | +10.355% | 2.72 | +4.15 | 138 | +7.382% | 2.22 | +2.60 | PASS |
| 5 | `volexp_4h_flush_snapback` | volatility_expansion | ALL | 286 | +1.983% | 1.67 | +3.05 | 151 | +4.899% | 4.21 | +6.58 | no |
| 6 | `mom_ts_4h_7d_trend_long` | momentum_4h_1d | UP_VOLATILE | 854 | +1.589% | 1.39 | +2.97 | 458 | +1.899% | 1.54 | +2.87 | no |
| 7 | `mom_xs_7d_top3_long` | momentum_4h_1d | ALL | 229 | +2.955% | 1.75 | +2.75 | 128 | +2.574% | 1.90 | +2.31 | no |

Candidate notes:

- `fb_carry_pos_168h`: delta-neutral carry (long spot, short perp) when the 24h mean funding is above +0.03%, held for 168h.
- `mom_ts_1d_donch20_long`: daily Donchian-20 breakout long, exiting on the 10-day low or after 14 days at most.
- `volexp_4h_flush_snapback`: long for 24h after a 4h drop below −8% on volume above 2.5× its 7-day average. Its IS t of +3.05 clears the canonical HLZ bar of 3.00 but not the Bonferroni bar.
- `mom_ts_4h_7d_trend_long`: confirmed only in `UP_VOLATILE`. It failed OOS in `RANGE` (−0.543%) and `UP_TREND` (−0.048%), which supports keeping regimes separate.
- `mom_xs_7d_top3_long`: holds the top 3 majors by 14-day cross-sectional momentum, rebalanced every 7 days.

### Dead ends logged and dropped

- Shorting extreme positive funding (`fb_squeeze_long_fade_24h`: IS net −0.774% in `ALL`).
- Post-settlement 1h snaps (`fb_settlement_post_1h`: IS net −0.401% in `ALL`).
- Daily Donchian breakdown shorts (IS net −2.281%).
- 72h funding carry (`fb_carry_pos_72h`): passed IS but decayed to −0.044% OOS after funding compressed post-2024. Only the 168h hold clears the 0.30% round-trip cost.
- Perp–spot basis snaps (`fb_basis_prem_snap_24h`, `fb_basis_disc_snap_24h`): decayed OOS to −0.813% and −0.060% in `ALL`.

**These survivors are research leads, not approved strategies.** None has yet gone through the full G1–G10 promotion scorecard (2× fees, walk-forward, 7-failure stress test), and none is approved for paper or live trading.

---

## Repository layout

```
.
├── README.md                  this file
├── README_GENETIC_ALGO.md     original Genetic Algo engine README (frozen wall, fitness, constraints)
├── README_V5.md               v5 package layout and run notes
├── REPORT_2026-12-20.md       v5 repair verification + 2020–2026 majors scorecard
├── symbiote.py                tamper-evident strategy vault (hash manifest)
├── regime_exclusions.py/.json RegimeExclusionLedger and per-regime DO_NOT_RUN records
├── regime_identity.py         canonical timeframe-aware regime keys
├── routing.py                 EnvironmentRouter
├── engine_entrypoint.py       CLI: learn / train / route / regimes / status
├── bt/                        backtest adapter, costs, gates, overfit checks, verdicts
├── evo/                       evolutionary search, fitness, lineage, regime search
├── learning/                  training rounds, multi-symbol round, loss/environment memory
├── proposals/                 proposal packets and regime proposals
├── security/                  sealed policy constants and fail-closed loader
├── data/                      bar loader, quality checks, read-only feed clients, 3-symbol bar sample
├── hunter/                    Market Hunter (regime_6label, data_feeds, scanner, run_hunter)
├── reports/                   mispricings.md, trials.csv (Market Hunter output)
├── eval_part2/                Dec 20 majors evaluation outputs
├── scripts/, selfbacktest*/   data fetch, universe build, self-backtest tooling and evidence
├── tests/                     pytest suite
└── docs/                      v5 source changes, status, test record
```

---

## Quickstart

Requires Python 3.11+ and `numpy` + `pytest`.

```bash
git clone https://github.com/RedRuneResearch/Market_Hunter_Symbiote_v5.git
cd Market_Hunter_Symbiote_v5

python3 -m venv .venv
source .venv/bin/activate
pip install numpy pytest

# Full test suite (expected: 174 passed, 20 subtests passed)
pytest tests -q
```

### Running Market Hunter

```bash
python -m hunter.run_hunter
```

- Futures funding and perp klines are downloaded automatically from the public `data.binance.vision` archive into `hunter/cache/` (git-ignored). Use `--refresh-data` to re-download, or `--no-fetch` to use only cached futures data.
- **Spot data caveat:** spot 5m bars are read from `/workspace/quant/regime_long/data5m/<SYMBOL>.npy` by default (`DEFAULT_SPOT_DIR` in `hunter/data_feeds.py`). That directory is not part of this repository. On a fresh clone, either point `DataFeedManager` at a local copy of those Binance spot 5m files or supply the cached `hunter/cache/spot1h_*.npy` and `regime6_*.npy` files. Otherwise the scan stops with `FileNotFoundError: Missing spot 5m file`.
- Output: `reports/mispricings.md` and `reports/trials.csv`.

### Engine CLI

```bash
python3 engine_entrypoint.py status
```

---

## Reports and evidence

| File | What it contains |
|---|---|
| [`reports/mispricings.md`](reports/mispricings.md) | Dec 21 Market Hunter report: data provenance, ranked shortlist, open-space cross-check, dead ends with drop reasons |
| [`reports/trials.csv`](reports/trials.csv) | Full multiple-testing ledger, one row per trial |
| [`REPORT_2026-12-20.md`](REPORT_2026-12-20.md) | The six v5 repairs and the Dec 20 majors evaluation |
| [`regime_exclusions.json`](regime_exclusions.json) | Per-regime `DO_NOT_RUN` exclusions |
| `hunter/cache/manifest.json` (generated locally) | Per-symbol source URLs and UTC coverage for the downloaded futures data |

---

## Safety notice

- **Offline research only.** This code does not trade live, connect to exchange trading APIs, or hold wallet or exchange keys. No private keys, seed phrases or API keys are stored in this repository.
- **Research leads are not approvals.** Passing the Market Hunter OOS and HLZ checks does not make a strategy eligible for paper or live trading. Promotion requires the full gate scorecard and a human decision.
- **Human capital authority is required** for anything that touches funds. Nothing here can promote itself or change a risk limit.

**Disclaimer:** This is research software, not investment advice. Historical results do not guarantee future performance.
