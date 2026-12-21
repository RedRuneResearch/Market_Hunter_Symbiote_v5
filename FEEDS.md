# Data feeds for the `satellite` and `sitting` signal families

**Status: specification only. Nothing here is purchased, connected, or wired.**
This document exists so the owner can make a buying decision. No vendor is
recommended as a purchase; the prices are what the vendors publish, checked
2026-11-06, and they change.

---

## 1. Why these two families need external data

The engine has three signal families. Two of them read fields that a kline
archive does not contain:

| Family | Field it reads | Present in Binance Vision klines? |
|---|---|---|
| `satellite` | `wallet_buys` — a list of `{wallet, ts, quality, quality_asof_ts}` | **No** |
| `sitting` | `bid_ask_ratio`, `ask_depletion` | **No** |
| `bounce` | OHLC only | Yes |
| `vol_break` (new) | OHLC only | Yes |

In the v1 self-backtest, `satellite` and `sitting` produced **0 fires by
construction** — not "tested and failed", but "the field was absent so the
condition could never be true". That is the correct behaviour (the engine does
not invent data), but it means those two families are untested against a
market until the feeds below exist.

---

## 2. Field-by-field mapping

### 2.1 `wallet_buys` (used by `satellite`)

The engine's contract, from `strategies.py`:

```python
for event in bar.get("wallet_buys", []):
    if (start <= event["ts"] <= now["ts"]
        and event["quality_asof_ts"] <= event["ts"]   # no look-ahead
        and event["quality"] >= params["signal.quality"]
        and event["wallet"]):
        wallets.add(event["wallet"])
return len(wallets) >= ceil(params["signal.wallets"])
```

So each event needs four things:

| Engine field | Meaning | Required property |
|---|---|---|
| `wallet` | A stable identifier for the buying address | Must be stable across time; must not be a per-trade id |
| `ts` | When the buy was **observed on chain** | Epoch seconds, UTC |
| `quality` | A 0–1 score for how good that wallet is | Must be computable from data available at `quality_asof_ts` |
| `quality_asof_ts` | When that score became knowable | **Must be ≤ `ts`** or the engine refuses the event |

`quality_asof_ts` is the anti-look-ahead guard. A vendor that gives you a
wallet's *current* PnL label but not *when that label was computed* cannot
satisfy this contract. This is the single hardest requirement in the whole
specification, and it is the one most likely to disqualify a cheap vendor.

**What maps to it:**

| Vendor | Endpoint | Fields | Granularity | History | Price |
|---|---|---|---|---|---|
| **Nansen** | `smart-money/dex-trades`, `tgm/who-bought-sold`, `tgm/flows` | `trader_address`, `token_address`, `block_timestamp`, `side`, `amount_usd`, plus a `smart_money` label per address | Per trade (event-level) | Varies by chain; Solana/EVM trade history is deep, label history is not published as a time series | **$0.01/call** basic, **$0.05/call** premium (x402, USDC on Base/Solana); subscription tiers quoted |
| **Arkham** | Entity/address API, transfers | `from.address`, `to.address`, `token`, `timestamp`, `usd_value`, entity labels | Per transfer | Multi-year for major chains | Quote-based; free tier limited |
| **Dune** | Custom SQL over decoded tables | Raw `dex.trades` rows: `tx_from`, `block_time`, `amount_usd` | Per trade | Full chain history | Free tier; paid from ~$349/mo |
| **Allium** | Wallet / token endpoints | Address-level flows, labels | Per transfer | Multi-year | Quote-based |

**Honest assessment of `quality`:** none of these vendors sells a
point-in-time wallet-quality score. Nansen's "Smart Money" label is a
*current* classification. To satisfy `quality_asof_ts` you must either
(a) compute quality yourself from the trade history up to `ts` — which is
possible with Dune or Nansen trade data and is the only fully honest route —
or (b) accept that the label is look-ahead-contaminated and record that
limitation. Option (b) would fail the engine's own guard, which is the point
of the guard.

**Cost to run `satellite` on one symbol for one year at 1h granularity:**
- Nansen at $0.01/call, one call per hour: 8,760 calls ≈ **$88/symbol/year**.
- But `satellite` needs *per-wallet* events, not a token summary, so the real
  call count is per-token-per-window, not per-bar. Budget **$300–$900 per
  symbol-year** and treat that as an estimate, not a quote.

### 2.2 `bid_ask_ratio` and `ask_depletion` (used by `sitting`)

The engine's contract:

```python
now.get("bid_ask_ratio", 0) >= params["signal.bid_ratio"]   # 1.2 .. 4.0
now.get("ask_depletion", 0) >= params["signal.ask_eaten"]   # 0.2 .. 0.9
```

| Engine field | Definition the engine assumes | Derivation from L2 |
|---|---|---|
| `bid_ask_ratio` | Total resting bid size ÷ total resting ask size, within a fixed depth band around mid | Sum bid sizes / sum ask sizes over the top N levels |
| `ask_depletion` | Fraction of the ask book that was consumed over the bar | 1 − (ask size at bar end ÷ ask size at bar start), same band |

Both are **derived**, not sold directly. You buy L2 snapshots or L2 event
streams and compute them. That means the vendor must give you enough depth
levels and enough snapshots per bar to make the ratio meaningful.

| Vendor | Product | Fields | Granularity | History | Price |
|---|---|---|---|---|---|
| **Tardis.dev** | Historical L2 (`book`, `book_delta`, `book_snapshot_*`) | `timestamp`, `asks[[price,size]]`, `bids[[price,size]]`, `is_snapshot` | Tick-level, full book, replayable | 4 years (yearly billing), 12 months (quarterly), 4 months (monthly) | **$350–$3,500/mo** depending on tier and billing; **$300 minimum order** |
| **Kaiko** | L1/L2 data | Full book snapshots, 2 per minute, all bids/asks | 2 snapshots/min; aggregated depth at 1m/1h/1d | Since 2010 for L1; L2 tick-level tier | **From $1,000/mo (L1) to $2,500/mo (L2 tick-level)**; enterprise quote |
| **CoinAPI** | Order Book L2 | `bids[]`, `asks[]` with price+size, exchange and CoinAPI timestamps | REST snapshots; WebSocket Book/Book5/Book20/Book50 | Historical snapshots via REST; full depth via Flat Files | **From $79/mo** (Startup, 1k REST credits/day); L2 add-on **+$99/mo**; LMAX L2 unlock **+$500/mo** |
| **Amberdata** (now Kaiko) | Order book events + snapshots | Tick-level deltas, snapshots, top-of-book | Tick-level | Spot from 2011-08; secondly from 2021-08 | Quote-based; acquired by Kaiko 2026-06 |
| **Binance Vision** | *Futures* aggregated depth only | Not L2 | — | — | Free, but **does not cover spot L2** |

**Cost to run `sitting` on one symbol for one year:**
- Tardis at the $350/mo tier covers 4 years of history and unlimited symbols
  within the plan — **$4,200/year** for the whole desk, not per symbol.
- Kaiko L2 at $2,500/mo — **$30,000/year**.
- CoinAPI at $79 + $99 = $178/mo — **$2,136/year**, but REST snapshots are
  normalized L2 snapshots, not a complete tick record, so `ask_depletion`
  computed from them will be coarse.

---

## 3. What I would actually buy, and in what order

**Nothing, yet.** The honest sequencing is:

1. **First, exhaust the free path.** `vol_break` now fires on majors using
   only free klines. Run it through the full gate stack before spending
   anything. If it does not survive, the paid feeds do not rescue it — they
   would just give a second family the same chance to fail.
2. **If `satellite` is the real target**, the cheapest honest route is
   **Dune** (free tier, SQL over decoded DEX trades) to build your own
   point-in-time wallet-quality series. It is more work than Nansen and it is
   the only route that satisfies `quality_asof_ts` without hand-waving.
3. **If `sitting` is the real target**, **Tardis.dev at $350/mo** is the
   cheapest product that gives replayable full-depth L2 with 4 years of
   history. Kaiko is better data at 7x the price; CoinAPI is cheaper but its
   REST snapshots are too coarse for `ask_depletion`.

**Total to unblock both families honestly: roughly $4,200–$5,000/year**
(Tardis) plus engineering time to build the wallet-quality series. That is a
real number the owner should see before approving, and it is a decision for
the human, not for this engine.

---

## 4. What the engine does with these feeds once they exist

Nothing changes in the engine. The bar loader already accepts optional
`wallet_buys`, `bid_ask_ratio` and `ask_depletion` fields; a bar without them
simply cannot fire those families. Wiring a feed means writing a loader that
emits bars with those fields populated, and recording the feed's provenance in
the bar metadata so the survivorship and look-ahead gates can see it.

**No feed is connected. No credential exists. No purchase has been made.**
