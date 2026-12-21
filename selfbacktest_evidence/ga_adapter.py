"""Adapter: Binance Vision numpy bars -> Genetic Algo's bar schema.

The engine's `strategies.simulate` expects dict bars with
ts,o,h,l,c,v,liquidity_sol,spread_bps. Binance Vision gives OHLCV only.

Two fields are therefore PROXIES, and they are stated as such:
  * liquidity_sol  - the engine uses `liquidity_sol * 0.005` as a depth cap on
    position size. On BTCUSDT/ETHUSDT 1-minute bars the quote volume is in the
    millions of USD, so the cap does not bind for any position this engine can
    size (max 7% of a 1.0 unit book). We set it to a large constant and record
    that it is non-binding, rather than inventing a per-bar depth number.
  * spread_bps     - the engine charges spread_bps/2 per side on top of
    slippage. Binance Vision carries no quote data. We charge a flat 1.0 bp,
    which is a realistic top-of-book spread for these two pairs and is an
    ADDITIONAL cost the desk's model does not charge. It makes the engine's
    result strictly more pessimistic than the desk's, never less.

The engine's `satellite` signal needs per-bar `wallet_buys` and its `sitting`
signal needs `bid_ask_ratio`/`ask_depletion`. Neither exists in an exchange
kline archive. Those families are therefore NOT EXPRESSIBLE on this dataset and
produce zero trades by construction. That is reported, not hidden.
"""
from __future__ import annotations

import numpy as np

SPREAD_BPS = 1.0
LIQUIDITY_SOL = 1.0e6  # non-binding depth cap; see module docstring


def to_engine_bars(arr):
    """numpy structured array -> list of engine bar dicts."""
    out = []
    for row in arr:
        out.append({
            "ts": int(row["ts"]),
            "o": float(row["open"]),
            "h": float(row["high"]),
            "l": float(row["low"]),
            "c": float(row["close"]),
            "v": float(row["volume"]),
            "liquidity_sol": LIQUIDITY_SOL,
            "spread_bps": SPREAD_BPS,
        })
    return out


def resample(arr, factor):
    """Aggregate N consecutive 1m bars. Bar-open timestamp convention."""
    if factor <= 1:
        return arr
    n = len(arr)
    m = n // factor
    head = arr[: m * factor]
    o = head["open"].reshape(m, factor)
    h = head["high"].reshape(m, factor)
    lo = head["low"].reshape(m, factor)
    c = head["close"].reshape(m, factor)
    v = head["volume"].reshape(m, factor)
    t = head["ts"].reshape(m, factor)
    out = np.empty(m, dtype=arr.dtype)
    out["ts"] = t[:, 0]
    out["open"] = o[:, 0]
    out["high"] = h.max(axis=1)
    out["low"] = lo.min(axis=1)
    out["close"] = c[:, -1]
    out["volume"] = v.sum(axis=1)
    return out
