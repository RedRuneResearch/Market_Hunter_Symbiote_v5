"""Pure-NumPy causal 6-label regime classifier.

Exact parity port of /workspace/quant/regime_long/core.py::label() with zero
pandas/numba runtime dependencies so it runs cleanly inside sv5venv as well as
system Python.

Labels (priority order):
  THIN          : 24h dollar volume in bottom 10% of trailing 180d
  UP_VOLATILE   : 24h realized vol >= 80th pct of trailing 180d and 4h close > 4h EMA50
  DOWN_VOLATILE : 24h realized vol >= 80th pct of trailing 180d and 4h close <= 4h EMA50
  UP_TREND      : 4h ER(12) >= trailing 180d median and close > EMA50 and EMA slope > 0
  DOWN_TREND    : 4h ER(12) >= trailing 180d median and close < EMA50 and EMA slope < 0
  RANGE         : default when none of the above holds

Hysteresis: a new raw label must persist for confirm (default 3) consecutive
1h bar closes before switching the confirmed label. Strictly backward-looking:
at 1h bar close (ts + 3600), only 4h bars whose close (ts4 + 14400) <= ts + 3600
are visible.
"""
from __future__ import annotations

import bisect
import numpy as np

LABELS = ("UP_TREND", "UP_VOLATILE", "RANGE", "DOWN_TREND", "DOWN_VOLATILE", "THIN")
LABEL_TO_ID = {name: idx for idx, name in enumerate(LABELS)}

LCFG = {
    "ema4h": 50,
    "slope4h": 6,
    "er4h": 12,
    "er_pct": 0.50,
    "vol1h": 24,
    "vol_pct": 0.80,
    "liq1h": 24,
    "liq_pct": 0.10,
    "pct_win_h": 24 * 180,
    "pct_min_h": 24 * 30,
    "confirm": 3,
}


def resample_ohlcv(bars: dict[str, np.ndarray], sec: int) -> dict[str, np.ndarray]:
    """UTC-aligned OHLCV resample from finer bars (e.g., 5m -> 1h, 4h, 1d)."""
    ts = bars["ts"].astype(np.int64)
    if len(ts) == 0:
        return {k: np.empty(0, dtype=bars[k].dtype) for k in ("ts", "o", "h", "l", "c", "v", "qv")} | {
            "n": np.empty(0, dtype=np.int64)
        }
    buckets = ts // sec
    st = np.concatenate(([0], np.flatnonzero(np.diff(buckets)) + 1))
    en = np.concatenate((st[1:], [len(buckets)]))
    return {
        "ts": buckets[st] * sec,
        "o": bars["o"][st].astype(np.float64),
        "h": np.maximum.reduceat(bars["h"], st).astype(np.float64),
        "l": np.minimum.reduceat(bars["l"], st).astype(np.float64),
        "c": bars["c"][en - 1].astype(np.float64),
        "v": np.add.reduceat(bars["v"], st).astype(np.float64),
        "qv": np.add.reduceat(bars["qv"], st).astype(np.float64),
        "n": (en - st).astype(np.int64),
    }


def _ema(x: np.ndarray, span: int) -> np.ndarray:
    """Matches pandas.Series(x).ewm(span=span, adjust=False, min_periods=span).mean()."""
    n = len(x)
    out = np.full(n, np.nan, dtype=np.float64)
    if n == 0:
        return out
    alpha = 2.0 / (span + 1.0)
    val = np.nan
    valid_count = 0
    for i in range(n):
        xi = x[i]
        if np.isnan(xi):
            continue
        valid_count += 1
        if np.isnan(val):
            val = xi
        else:
            val = alpha * xi + (1.0 - alpha) * val
        if valid_count >= span:
            out[i] = val
    return out


def _rolling_sum(x: np.ndarray, win: int, min_periods: int) -> np.ndarray:
    n = len(x)
    out = np.full(n, np.nan, dtype=np.float64)
    if n == 0:
        return out
    valid = ~np.isnan(x)
    vals = np.where(valid, x, 0.0)
    csum = np.concatenate(([0.0], np.cumsum(vals)))
    ccnt = np.concatenate(([0], np.cumsum(valid.astype(np.int64))))
    idx = np.arange(n)
    lo = np.maximum(0, idx - win + 1)
    cnt = ccnt[idx + 1] - ccnt[lo]
    s = csum[idx + 1] - csum[lo]
    mask = cnt >= min_periods
    out[mask] = s[mask]
    return out


def _rolling_std(x: np.ndarray, win: int, min_periods: int) -> np.ndarray:
    """Sample std (ddof=1) matching pandas rolling(win, min_periods).std()."""
    n = len(x)
    out = np.full(n, np.nan, dtype=np.float64)
    if n == 0:
        return out
    valid = ~np.isnan(x)
    vals = np.where(valid, x, 0.0)
    csum = np.concatenate(([0.0], np.cumsum(vals)))
    csum2 = np.concatenate(([0.0], np.cumsum(vals * vals)))
    ccnt = np.concatenate(([0], np.cumsum(valid.astype(np.int64))))
    idx = np.arange(n)
    lo = np.maximum(0, idx - win + 1)
    cnt = ccnt[idx + 1] - ccnt[lo]
    s1 = csum[idx + 1] - csum[lo]
    s2 = csum2[idx + 1] - csum2[lo]
    mask = cnt >= max(min_periods, 2)
    c_f = cnt[mask].astype(np.float64)
    var = (s2[mask] - (s1[mask] * s1[mask]) / c_f) / (c_f - 1.0)
    out[mask] = np.sqrt(np.maximum(var, 0.0))
    return out


def _rolling_rank_pct(x: np.ndarray, win: int, min_periods: int) -> np.ndarray:
    """Trailing percentile rank of x[i] within x[max(0, i-win+1)..i] (past-only)."""
    n = len(x)
    out = np.full(n, np.nan, dtype=np.float64)
    if n == 0:
        return out
    window_sorted: list[float] = []
    for i in range(n):
        if i >= win:
            old = x[i - win]
            if not np.isnan(old):
                pos = bisect.bisect_left(window_sorted, float(old))
                if pos < len(window_sorted):
                    window_sorted.pop(pos)
        xi = x[i]
        if not np.isnan(xi):
            xf = float(xi)
            bisect.insort(window_sorted, xf)
            m = len(window_sorted)
            if m >= min_periods:
                lo = bisect.bisect_left(window_sorted, xf)
                hi = bisect.bisect_right(window_sorted, xf)
                avg_rank = 0.5 * (lo + 1 + hi)
                out[i] = avg_rank / m
    return out


def label_6_causal(
    h1: dict[str, np.ndarray],
    h4: dict[str, np.ndarray],
    cfg: dict | None = None,
) -> np.ndarray:
    """Return int8 array of length len(h1['ts']) with values -1 (unconfirmed) or 0..5.

    Indices map to LABELS = ('UP_TREND', 'UP_VOLATILE', 'RANGE', 'DOWN_TREND',
    'DOWN_VOLATILE', 'THIN'). Valid at each 1h bar's close (ts + 3600).
    """
    c = dict(LCFG)
    if cfg:
        c.update(cfg)

    c4 = h4["c"].astype(np.float64)
    e4 = _ema(c4, c["ema4h"])
    sl = np.full_like(e4, np.nan)
    if len(e4) > c["slope4h"]:
        sl[c["slope4h"] :] = e4[c["slope4h"] :] - e4[: -c["slope4h"]]

    k = c["er4h"]
    net = np.full_like(c4, np.nan)
    if len(c4) > k:
        net[k:] = np.abs(c4[k:] - c4[:-k])
    diff_c4 = np.empty_like(c4)
    diff_c4[0] = np.nan
    diff_c4[1:] = np.abs(np.diff(c4))
    path = _rolling_sum(diff_c4, k, k)
    with np.errstate(invalid="ignore", divide="ignore"):
        er = net / path
    erp = _rolling_rank_pct(er, c["pct_win_h"] // 4, c["pct_min_h"] // 4)

    j = np.searchsorted(h4["ts"] + 14400, h1["ts"] + 3600, side="right") - 1
    ok4 = j >= 0
    jj = np.clip(j, 0, max(len(c4) - 1, 0))
    if len(c4) == 0:
        return np.full(len(h1["ts"]), -1, dtype=np.int8)

    up = ok4 & (c4[jj] > e4[jj])
    dn = ok4 & (c4[jj] < e4[jj])
    slope_up = ok4 & (sl[jj] > 0)
    slope_dn = ok4 & (sl[jj] < 0)
    trending = ok4 & (erp[jj] >= c["er_pct"])

    c1 = h1["c"].astype(np.float64)
    lr = np.empty_like(c1)
    lr[0] = np.nan
    lr[1:] = np.diff(np.log(c1))
    vol = _rolling_std(lr, c["vol1h"], c["vol1h"])
    volp = _rolling_rank_pct(vol, c["pct_win_h"], c["pct_min_h"])

    qv24 = _rolling_sum(h1["qv"].astype(np.float64), c["liq1h"], c["liq1h"])
    liqp = _rolling_rank_pct(qv24, c["pct_win_h"], c["pct_min_h"])

    ready = ok4 & np.isfinite(e4[jj]) & np.isfinite(sl[jj]) & np.isfinite(erp[jj]) & np.isfinite(volp) & np.isfinite(liqp)

    raw = np.full(len(c1), -1, dtype=np.int8)
    raw[ready] = 2  # RANGE default
    raw[ready & trending & up & slope_up] = 0  # UP_TREND
    raw[ready & trending & dn & slope_dn] = 3  # DOWN_TREND
    hi_vol = ready & (volp >= c["vol_pct"])
    raw[hi_vol & up] = 1  # UP_VOLATILE
    raw[hi_vol & ~up] = 4  # DOWN_VOLATILE
    raw[ready & (liqp < c["liq_pct"])] = 5  # THIN

    confirm = int(c["confirm"])
    out = np.full(len(c1), -1, dtype=np.int8)
    cur = -1
    for i in range(len(raw)):
        r = int(raw[i])
        if r < 0:
            cur = -1
        elif cur < 0 or (i >= confirm - 1 and all(int(raw[i - q]) == r for q in range(confirm))):
            cur = r
        out[i] = cur
    return out
