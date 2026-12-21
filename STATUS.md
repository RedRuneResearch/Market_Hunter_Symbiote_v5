# STATUS.md — real status: what works, what is unverified, what is blocked

**Package:** `genetic_algo` (Genetic Algo engine)
**Date:** 2026-11-06
**Author:** QUANT
**One-line status:** the engine is a working, tested, non-custodial research
instrument that **has not found a strategy**. It is not live-tradeable, and the
blocker is the strategy space, not the engine.

This statement is deliberately blunt. It separates what was **run and observed**
from what is **claimed** and from what is **blocked**.

---

## 1. What is genuinely working (verified in this run)

Every item below was executed in a clean extraction of the delivered ZIP, with
`PYTHONPATH` unset. Commands and raw output are in `TEST_RECORD.md`.

| Capability | Evidence |
|---|---|
| **Loads and runs from a clean extraction** | 37/37 runtime modules import; no repair step |
| **Test suite passes** | `60 passed, 20 subtests passed` (55 original + 5 new regression) |
| **Frozen wall refuses tampering** | 5/5 altered frozen keys refused, each naming the key; ceiling branch reachable |
| **Cost floor enforced before scoring** | sub-floor fee/slippage refused at three boundaries |
| **Red-team gate** | exact-match verdicts, control fixture required, no swallowed exceptions |
| **Veto set is real** | survivorship is a member of the veto list; a failing genome is discarded regardless of returns |
| **No silent nulls in the composite** | an uncomputable term raises `IncompleteRun`; the run is marked `INCOMPLETE`, never scored as zero |
| **Holdout lock** | one look per genome; tamper and reorder detected |
| **Determinism** | same seed → byte-identical lineage and registry across 4 separate processes *(after fix D-1)* |
| **Lineage reproducibility** | every bred genome replays to its recorded child byte-for-byte *(after fixes D-2, D-3)* |
| **Generations, elitism, checkpoints** | 3-generation run; gen-2 carries gen-1 survivors; all 7 origins and 6 operator types exercised |
| **Per-generation reports with a lineage table** | `reports/gen-1.md`, `gen-2.md`, `gen-3.md` |
| **Genome is data, never code** | AST scan of 12 core files: 0 `eval`/`exec`/dynamic-import/network violations |
| **Live learning inputs** | 60 trades ingested idempotently (60 new, then 0 new / 60 skipped); losing regime attributed |
| **Proposal transparency is structural** | a proposal without tests cannot be emitted |
| **Single write target** | the engine writes to the genome registry only |

**Three defects were found and fixed during packaging** (all in the
reproducibility path — see `PATCHES.md`): a process-salted `hash()` seed, a
missing PSO branch in `replay()`, and lineage records that did not carry the RNG
stream position. The delivered package's determinism claim was **not true as
shipped**; it is true now, and the fix is covered by regression tests.

---

## 2. What is unverified or unmeasured

| Item | Status |
|---|---|
| **Market performance** | **Not established.** The archive ships no market data. Every number the engine produces on its own is a diagnostic that exercises the instrument, not a market. `is_measurement` is `false` on every packet. |
| **Cost floors (10 bps fee / 5 bps slippage)** | **Placeholders pending the human's ratification.** They are enforced, but they are not yet owner-signed values. |
| **The composite weights** | Signed literals, but not yet ratified by the human as the ranking policy. |
| **Learning across generations** | The mechanism works (loss memory, environment memory, curriculum all populate). The **veto rate is not monotonic** in this run: 0.8750 → 0.5000 → 0.6250. The engine's README cites a 0.75 → 0.5625 → 0.375 decline from an earlier run; that is **not reproduced here**. Treat "the engine learns" as *mechanism verified*, not *improvement guaranteed*. |
| **The `bounce` signal family on majors** | Its thresholds (≥3% trend, ≤12% range, ≥7% breakout) are calibrated for a different volatility regime than BTCUSDT/ETHUSDT spot bars. See §3. |
| **Two of three signal families** | `satellite` needs `wallet_buys`; `sitting` needs `bid_ask_ratio`/`ask_depletion`. Neither field exists in an OHLCV kline archive, so both are **0 fires by construction** — not "tested and failed", but **not expressible** on that data. |
| **Survivorship** | **Unfixable for free.** The free Binance Vision archive lists only pairs still trading today. Every number from it is an **upper bound**. This is a hard FAIL in the veto list. |
| **Spread / quote data** | Binance Vision carries no quote data; spread is a flat 1.0 bp proxy, not a measured top-of-book. |

---

## 3. What is blocked, and why

### 3.1 The engine found no edge on real market data — quoted from the upstream run

The engine's own self-backtest was run on real prices by BACKTEST. The result is
reproduced here **verbatim from that run**, not re-derived:

> **Verdict: `INSUFFICIENT_EVIDENCE` → REJECTED.** Not a crash, not a timeout, not
> a missing dataset. The engine ran, its guards ran, and its own genome space
> cannot express a trade on BTCUSDT/ETHUSDT spot bars.
>
> **Headline numbers:** retention **n/a** (no positive IS base) · drawdown
> **0.00%** · overfit probability **n/a** (no candidate cross-section) · cost
> stress **n/a** (no episodes to re-price).
>
> **On what data** — `data.binance.vision` spot monthly 1m klines, 2023-01 →
> 2026-10, **46 archives per symbol, 0 missing, 2,015,920 bars per symbol** for
> BTCUSDT and ETHUSDT. Resampled to 4h (8,399 bars) and 1h (33,598 bars). Gap
> report: 0.0000% missing.
>
> **With what settings** — the stricter union of both configs: fee **10 bps**,
> slippage **5 bps**, stress **2.0×**, min trades **100**, holdout **25%**, 12
> windows, max DD 25%, max PBO 0.50, min retention 0.50, Wilson ≥20 episodes /
> ≥0.50 bound / worst ≥ −4%.
>
> **What passed:** data gaps ✅ · cost floor ✅ · look-ahead guard ✅ · holdout lock
> ✅ · **red-team gate 10/10 caught** ✅.
>
> **What failed:** survivorship ❌ · min trades ❌ (0–1 observed) · retention ❌ ·
> cost stress ❌ · Wilson ❌ · PBO ❌.
>
> **The decisive measurement — three independent methods, all agreeing:**
> - Vectorised census of the whole legal parameter box: 360 `bounce` configs per
>   symbol/TF → **max 4 fires** (BTC 4h), **0** on BTC 1h, 3 on ETH 1h, 5 on ETH 4h.
> - Engine's own simulator at the loosest legal corner: **0 trades** everywhere
>   except **one** ETHUSDT 4h entry that lost −0.2122%.
> - Engine's own `bt.runner.evaluate` on 6 random genomes per symbol/TF: **0
>   trades** in all four combinations.
>
> **Why — the mechanism:** two of three signal families need fields a kline
> archive does not contain. `satellite` needs `wallet_buys`; `sitting` needs
> `bid_ask_ratio`/`ask_depletion`. Both are **0 fires by construction**. `bounce`
> is the only OHLCV-expressible family and its thresholds are calibrated for a
> different volatility regime: it demands a ≥3% trend, a ≤12% range and a ≥7%
> breakout, while BTCUSDT 1h has a median 3-bar range of **0.91%** and only **3
> bars in 33,598** moving more than 7%.
>
> So the engine is not finding no edge — it is **not entering the market at all**.
> Those are different claims, and the distinction is the finding.
>
> **Holdout: UNSPENT.** Spending a single-use holdout on a genome that produced
> 0–1 trades would burn the test for no information. The ledger is intact.
>
> **Recommendation:** do not promote anything from this run; do not spend the
> holdout on this genome space. The blocking issue is **genome-space fit, not the
> optimiser** — the search never got a candidate into the market, so the GA/PSO
> machinery was never actually tested against a market signal.

### 3.2 The blockers, named

| Blocker | Owner | Why it blocks |
|---|---|---|
| **No OHLCV-expressible signal family with volatility-scaled thresholds** | QUANT (engine work) | The search cannot enter the market on majors, so no candidate can be measured. This is the binding constraint. |
| **Order-book and wallet-flow feeds** | **The human** (data-vendor decision) | `satellite` and `sitting` were designed against `wallet_buys`, `bid_ask_ratio`, `ask_depletion`. Without those feeds those families are untestable, not merely untested. |
| **Point-in-time universe (delisted/rugged pairs)** | **The human** (paid vendor) | Survivorship is a hard veto FAIL and cannot be fixed from the free archive. |
| **Ratification of the cost floors and composite weights** | **The human** | They are enforced but are still placeholders. |
| **Promotion of any genome** | **The human** | The engine cannot promote itself; `auto_promote: false`, `decision_required: "HEAD OF DESK"`. |

### 3.3 What is explicitly NOT blocked

The measurement path is built and verified. The harness runs end to end on real
prices; the cost floor, look-ahead guard, holdout lock and red-team gate all
work. **Only the candidate is missing.** Re-running the same harness once a
signal family can fire requires no new engine work.

---

## 4. What this is not

- **Not live-tradeable.** Nothing is deployed, funded, or trading.
- **Not profitable, and not described as profitable.** No edge has been
  demonstrated on any data.
- **Not custodial.** No private key, seed phrase, or signing credential exists
  anywhere in this package. No order has ever been routed.
- **Not self-promoting.** The engine writes to exactly one table (the genome
  registry) and cannot change a risk limit, sign a transaction, move funds, or
  promote itself.
- **Not a substitute for the human's decision.** It prepares a packet; a human
  signs.

---

**DISCLAIMER:** As an AI Agent, I cannot provide legally protected, personalized
investment advice. This analysis is for informational purposes only and does not
constitute investment advice or recommendations. Consult a licensed financial
advisor before making investment decisions. A backtest is evidence about the
past, not a promise about the future.
