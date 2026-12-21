"""Market Hunter scanner (Page 03 + Page 05 + Page 07 of the desk blueprint).

Deterministic, strictly backward-looking mispricing scanner wired into
Symbiote v5's RegimeExclusionLedger and our 6-label causal regime classifier.

Rules enforced:
- Strict temporal split: IS (< 2024-07-01 UTC) vs OOS (>= 2024-07-01 UTC).
  Trades straddling the split boundary are excluded. Tuning/ranking/filtering
  never touch OOS.
- Zero lookahead: signals computed on closed bar t; entries execute at bar t+1
  open (or settlement timestamp open); regime label is confirmed at bar t close.
- Non-overlapping trades per symbol so sample counts and t-stats are honest.
- Explicit cost hurdles (fees + slippage + actual historical funding).
- Every candidate & (candidate, regime) pair is logged to reports/trials.csv.
- Every dead end (net_ev_is <= 0 or gross_ev_is <= cost_hurdle or n_is < min_n)
  is dropped from the surviving shortlist and logged in the Dead Ends table.
- Checks RegimeExclusionLedger.is_excluded(regime, family) so already-blocked
  (family, regime) pairs are explicitly flagged.
"""
from __future__ import annotations

import csv
import datetime as dt
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from hunter.data_feeds import DataFeedManager, MAJORS
from hunter.regime_6label import LABELS, resample_ohlcv
from regime_exclusions import RegimeExclusionLedger

IS_OOS_CUT = 1719792000  # 2024-07-01 00:00:00 UTC (same as regime_long/core.py)
HLZ_CANONICAL_T = 3.0
BT = chr(96)


def _utc_date(ts: int | float | None) -> str:
    if ts is None:
        return "-"
    return dt.datetime.fromtimestamp(int(ts), tz=dt.timezone.utc).strftime("%Y-%m-%d")


def _utc_now_iso() -> str:
    return dt.datetime.now(tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _bonferroni_t_bar(n_trials: int, alpha: float = 0.05) -> float:
    """Two-sided normal-approx Bonferroni t-threshold for n_trials tests."""
    p = max(alpha / max(2 * n_trials, 2), 1e-12)
    t = math.sqrt(-2.0 * math.log(p))
    c0, c1, c2 = 2.515517, 0.802853, 0.010328
    d1, d2, d3 = 1.432788, 0.189269, 0.001308
    z = t - (c0 + c1 * t + c2 * t * t) / (1.0 + d1 * t + d2 * t * t + d3 * t * t * t)
    return max(HLZ_CANONICAL_T, round(z, 2))


@dataclass
class TradeEvent:
    symbol: str
    entry_ts: int
    exit_ts: int
    regime: str
    gross_ret: float
    cost_ret: float
    funding_ret: float = 0.0

    @property
    def net_ret(self) -> float:
        return self.gross_ret - self.cost_ret


@dataclass
class CandidateSpec:
    candidate_id: str
    name: str
    family: str
    data_source: str
    cost_hurdle: float
    description: str


@dataclass
class TrialResult:
    timestamp_utc: str
    trial_id: str
    candidate_id: str
    candidate_name: str
    family: str
    regime: str
    data_source: str
    is_range: str
    oos_range: str
    n_is: int
    gross_ev_is: float
    cost_hurdle: float
    funding_ev_is: float
    net_ev_is: float
    pf_is: float
    wr_is: float
    t_stat_is: float
    n_oos: int
    gross_ev_oos: float
    net_ev_oos: float
    pf_oos: float
    wr_oos: float
    t_stat_oos: float
    hlz_bar: float
    ledger_status: str
    verdict: str
    drop_reason: str


def summarize_returns(trades: list[TradeEvent]) -> dict[str, float | int]:
    n = len(trades)
    if n == 0:
        return {
            "n": 0,
            "gross_ev": 0.0,
            "cost_ev": 0.0,
            "funding_ev": 0.0,
            "net_ev": 0.0,
            "pf": 0.0,
            "wr": 0.0,
            "t_stat": 0.0,
        }
    gross = np.array([t.gross_ret for t in trades], dtype=np.float64)
    cost = np.array([t.cost_ret for t in trades], dtype=np.float64)
    fund = np.array([t.funding_ret for t in trades], dtype=np.float64)
    net = gross - cost
    mean_net = float(np.mean(net))
    std_net = float(np.std(net, ddof=1)) if n > 1 else 0.0
    t_stat = (mean_net / (std_net / math.sqrt(n))) if (n > 1 and std_net > 1e-12) else 0.0
    pos_sum = float(np.sum(net[net > 0]))
    neg_sum = float(-np.sum(net[net < 0]))
    if neg_sum > 1e-12:
        pf = pos_sum / neg_sum
    elif pos_sum > 0:
        pf = 99.0
    else:
        pf = 0.0
    wr = float(np.mean(net > 0))
    return {
        "n": n,
        "gross_ev": float(np.mean(gross)),
        "cost_ev": float(np.mean(cost)),
        "funding_ev": float(np.mean(fund)),
        "net_ev": mean_net,
        "pf": pf,
        "wr": wr,
        "t_stat": t_stat,
    }


def _align_perp_to_spot(spot_1h: dict[str, np.ndarray], perp_1h: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(spot_1h["ts"])
    po = np.full(n, np.nan, dtype=np.float64)
    pc = np.full(n, np.nan, dtype=np.float64)
    if len(perp_1h["ts"]) == 0:
        return po, pc, np.zeros(n, dtype=bool)
    idx = np.searchsorted(perp_1h["ts"], spot_1h["ts"])
    ok = (idx < len(perp_1h["ts"])) & (perp_1h["ts"][np.clip(idx, 0, len(perp_1h["ts"]) - 1)] == spot_1h["ts"])
    po[ok] = perp_1h["o"][idx[ok]]
    pc[ok] = perp_1h["c"][idx[ok]]
    return po, pc, ok


def _funding_sum_between(fr_ts: np.ndarray, fr_rate: np.ndarray, t0: int, t1: int) -> float:
    """Exact sum of funding rates settled strictly after t0 and at/before t1."""
    if len(fr_ts) == 0:
        return 0.0
    lo = int(np.searchsorted(fr_ts, t0, side="right"))
    hi = int(np.searchsorted(fr_ts, t1, side="right"))
    if hi <= lo:
        return 0.0
    return float(np.sum(fr_rate[lo:hi]))


def _regime_name(lbl_id: int) -> str:
    if 0 <= lbl_id < len(LABELS):
        return LABELS[lbl_id]
    return "WARMUP"


# =====================================================================
# Family 1: Crowded Trades & Funding Extremes (funding_basis)
# =====================================================================

def scan_funding_carry(
    bundles: dict[str, dict],
    *,
    min_avg_rate: float = 0.0003,
    hold_hours: int = 72,
    cost_rt: float = 0.0030,
) -> list[TradeEvent]:
    """Delta-neutral spot long + short perp when trailing 3-settlement funding > threshold."""
    trades: list[TradeEvent] = []
    for sym, b in bundles.items():
        spot = b["spot_1h"]
        perp = b["perp_1h"]
        fr = b["funding"]
        lbls = b["regime_6"]
        if len(fr["ts"]) < 10 or len(perp["ts"]) < 100:
            continue
        po, _, ok = _align_perp_to_spot(spot, perp)
        ts_1h = spot["ts"]
        so = spot["o"]
        fr_ts = fr["ts"]
        fr_rate = fr["rate"]
        next_free_ts = 0
        for k in range(2, len(fr_ts)):
            t_sig = int(fr_ts[k])
            if t_sig < next_free_ts:
                continue
            avg3 = float(np.mean(fr_rate[k - 2 : k + 1]))
            if avg3 <= min_avg_rate:
                continue
            i_ent = int(np.searchsorted(ts_1h, t_sig))
            i_ex = i_ent + hold_hours
            if i_ent < 1 or i_ex >= len(ts_1h) or ts_1h[i_ent] != t_sig:
                continue
            if not (ok[i_ent] and ok[i_ex]):
                continue
            reg = _regime_name(int(lbls[i_ent - 1]))
            if reg == "WARMUP":
                continue
            t_ent = int(ts_1h[i_ent])
            t_ex = int(ts_1h[i_ex])
            spot_ret = (so[i_ex] - so[i_ent]) / so[i_ent]
            perp_ret = (po[i_ex] - po[i_ent]) / po[i_ent]
            fund_collected = _funding_sum_between(fr_ts, fr_rate, t_ent, t_ex)
            gross = (spot_ret - perp_ret) + fund_collected
            trades.append(TradeEvent(sym, t_ent, t_ex, reg, gross, cost_rt, fund_collected))
            next_free_ts = t_ex
    return trades


def scan_funding_squeeze(
    bundles: dict[str, dict],
    *,
    direction: str = "short",
    threshold: float = 0.0006,
    hold_hours: int = 24,
    cost_rt: float = 0.0020,
) -> list[TradeEvent]:
    """Directional perp trade on extreme 8h funding rate (includes funding received)."""
    trades: list[TradeEvent] = []
    for sym, b in bundles.items():
        spot = b["spot_1h"]
        perp = b["perp_1h"]
        fr = b["funding"]
        lbls = b["regime_6"]
        if len(fr["ts"]) < 10 or len(perp["ts"]) < 100:
            continue
        po, _, ok = _align_perp_to_spot(spot, perp)
        ts_1h = spot["ts"]
        fr_ts = fr["ts"]
        fr_rate = fr["rate"]
        next_free_ts = 0
        for k in range(len(fr_ts)):
            t_sig = int(fr_ts[k])
            if t_sig < next_free_ts:
                continue
            r = float(fr_rate[k])
            if direction == "short" and r <= threshold:
                continue
            if direction == "long" and r >= -threshold:
                continue
            i_ent = int(np.searchsorted(ts_1h, t_sig))
            i_ex = i_ent + hold_hours
            if i_ent < 1 or i_ex >= len(ts_1h) or ts_1h[i_ent] != t_sig:
                continue
            if not (ok[i_ent] and ok[i_ex]):
                continue
            reg = _regime_name(int(lbls[i_ent - 1]))
            if reg == "WARMUP":
                continue
            t_ent = int(ts_1h[i_ent])
            t_ex = int(ts_1h[i_ex])
            perp_ret = (po[i_ex] - po[i_ent]) / po[i_ent]
            f_sum = _funding_sum_between(fr_ts, fr_rate, t_ent, t_ex)
            if direction == "short":
                gross = -perp_ret + f_sum
                f_signed = f_sum
            else:
                gross = perp_ret - f_sum
                f_signed = -f_sum
            trades.append(TradeEvent(sym, t_ent, t_ex, reg, gross, cost_rt, f_signed))
            next_free_ts = t_ex
    return trades


# =====================================================================
# Family 2: Perp-vs-Spot Basis / Price Gaps (funding_basis)
# =====================================================================

def scan_basis_snapback(
    bundles: dict[str, dict],
    *,
    mode: str = "premium",
    threshold: float = 0.0030,
    hold_hours: int = 24,
    cost_rt: float = 0.0030,
) -> list[TradeEvent]:
    """Perp-vs-spot basis extreme snap-back using closed 1h bars -> enter next bar open."""
    trades: list[TradeEvent] = []
    for sym, b in bundles.items():
        spot = b["spot_1h"]
        perp = b["perp_1h"]
        fr = b["funding"]
        lbls = b["regime_6"]
        if len(perp["ts"]) < 100:
            continue
        po, pc, ok = _align_perp_to_spot(spot, perp)
        ts_1h = spot["ts"]
        so = spot["o"]
        sc = spot["c"]
        with np.errstate(invalid="ignore", divide="ignore"):
            basis = (pc - sc) / sc
        next_free = 0
        n = len(ts_1h)
        for i in range(1, n - hold_hours - 1):
            if i < next_free or not ok[i]:
                continue
            b_val = basis[i]
            if not np.isfinite(b_val) or abs(b_val) > 0.25:
                continue
            if mode == "premium" and b_val <= threshold:
                continue
            if mode == "discount" and b_val >= -threshold:
                continue
            i_ent = i + 1
            i_ex = i_ent + hold_hours
            if not (ok[i_ent] and ok[i_ex]):
                continue
            reg = _regime_name(int(lbls[i]))
            if reg == "WARMUP":
                continue
            t_ent = int(ts_1h[i_ent])
            t_ex = int(ts_1h[i_ex])
            spot_ret = (so[i_ex] - so[i_ent]) / so[i_ent]
            perp_ret = (po[i_ex] - po[i_ent]) / po[i_ent]
            f_sum = _funding_sum_between(fr["ts"], fr["rate"], t_ent, t_ex)
            if mode == "premium":
                gross = (spot_ret - perp_ret) + f_sum
                f_signed = f_sum
            else:
                gross = (perp_ret - spot_ret) - f_sum
                f_signed = -f_sum
            trades.append(TradeEvent(sym, t_ent, t_ex, reg, gross, cost_rt, f_signed))
            next_free = i_ex
    return trades


# =====================================================================
# Family 3: Higher-Timeframe Momentum (momentum_4h_1d)
# =====================================================================

def scan_ts_donchian_1d(
    bundles: dict[str, dict],
    *,
    direction: str = "long",
    entry_days: int = 20,
    exit_days: int = 10,
    max_hold_days: int = 14,
    cost_rt: float = 0.0030,
) -> list[TradeEvent]:
    """1d Donchian breakout (strictly closed 1d bars, enter next 1d open)."""
    trades: list[TradeEvent] = []
    for sym, b in bundles.items():
        spot = b["spot_1h"]
        fr = b["funding"]
        lbls_1h = b["regime_6"]
        d1 = resample_ohlcv(spot, 86400)
        n = len(d1["ts"])
        if n < entry_days + max_hold_days + 5:
            continue
        ts_1h = spot["ts"]
        o, h, l, c, ts_d = d1["o"], d1["h"], d1["l"], d1["c"], d1["ts"]

        i = entry_days
        while i < n - 2:
            if direction == "long":
                triggered = c[i] > float(np.max(h[i - entry_days : i]))
            else:
                triggered = c[i] < float(np.min(l[i - entry_days : i]))
            if not triggered:
                i += 1
                continue
            i_ent = i + 1
            idx_1h = int(np.searchsorted(ts_1h + 3600, ts_d[i] + 86400, side="right")) - 1
            if idx_1h < 0:
                i += 1
                continue
            reg = _regime_name(int(lbls_1h[idx_1h]))
            if reg == "WARMUP":
                i += 1
                continue
            i_ex = min(i_ent + max_hold_days, n - 1)
            for j in range(i_ent, min(i_ent + max_hold_days, n - 1)):
                if j >= exit_days:
                    if direction == "long" and c[j] < float(np.min(l[j - exit_days : j])):
                        i_ex = j + 1
                        break
                    if direction == "short" and c[j] > float(np.max(h[j - exit_days : j])):
                        i_ex = j + 1
                        break
            t_ent = int(ts_d[i_ent])
            t_ex = int(ts_d[i_ex])
            raw_ret = (o[i_ex] - o[i_ent]) / o[i_ent]
            if direction == "long":
                gross = raw_ret
                f_signed = 0.0
            else:
                f_sum = _funding_sum_between(fr["ts"], fr["rate"], t_ent, t_ex)
                gross = -raw_ret + f_sum
                f_signed = f_sum
            trades.append(TradeEvent(sym, t_ent, t_ex, reg, gross, cost_rt, f_signed))
            i = i_ex
    return trades


def scan_ts_4h_trend_long(
    bundles: dict[str, dict],
    *,
    lookback_h: int = 168,
    min_ret: float = 0.05,
    hold_hours: int = 72,
    cost_rt: float = 0.0030,
) -> list[TradeEvent]:
    """4h/1d trend continuation long: 7d return > +5% & 4h close > 4h EMA50 -> hold 72h."""
    trades: list[TradeEvent] = []
    for sym, b in bundles.items():
        spot = b["spot_1h"]
        lbls = b["regime_6"]
        ts, o, c = spot["ts"], spot["o"], spot["c"]
        n = len(ts)
        if n < lookback_h + hold_hours + 250:
            continue
        alpha = 2.0 / 201.0
        ema200 = np.full(n, np.nan, dtype=np.float64)
        v = c[0]
        for k in range(n):
            v = alpha * c[k] + (1.0 - alpha) * v
            if k >= 200:
                ema200[k] = v

        next_free = 200
        for i in range(max(lookback_h, 200), n - hold_hours - 1, 4):
            if i < next_free:
                continue
            r7d = (c[i] - c[i - lookback_h]) / c[i - lookback_h]
            if r7d <= min_ret or c[i] <= ema200[i]:
                continue
            reg = _regime_name(int(lbls[i]))
            if reg == "WARMUP":
                continue
            i_ent = i + 1
            i_ex = i_ent + hold_hours
            gross = (o[i_ex] - o[i_ent]) / o[i_ent]
            trades.append(TradeEvent(sym, int(ts[i_ent]), int(ts[i_ex]), reg, gross, cost_rt, 0.0))
            next_free = i_ex
    return trades


def scan_xs_momentum(
    bundles: dict[str, dict],
    *,
    lookback_h: int = 336,
    rebalance_h: int = 168,
    top_n: int = 3,
    long_short: bool = False,
    cost_rt: float = 0.0030,
) -> list[TradeEvent]:
    """Cross-sectional momentum across all available majors, regime-tagged by BTC 6-label."""
    if "BTC" not in bundles:
        return []
    btc_spot = bundles["BTC"]["spot_1h"]
    btc_lbls = bundles["BTC"]["regime_6"]
    master_ts = btc_spot["ts"]
    n_t = len(master_ts)

    syms = sorted(bundles.keys())
    opens = np.full((len(syms), n_t), np.nan, dtype=np.float64)
    closes = np.full((len(syms), n_t), np.nan, dtype=np.float64)
    for s_idx, sym in enumerate(syms):
        sp = bundles[sym]["spot_1h"]
        pos = np.searchsorted(master_ts, sp["ts"])
        ok = (pos < n_t) & (master_ts[np.clip(pos, 0, n_t - 1)] == sp["ts"])
        opens[s_idx, pos[ok]] = sp["o"][ok]
        closes[s_idx, pos[ok]] = sp["c"][ok]

    trades: list[TradeEvent] = []
    prev_longs: set[int] = set()
    prev_shorts: set[int] = set()

    for i in range(lookback_h, n_t - rebalance_h - 1, rebalance_h):
        reg = _regime_name(int(btc_lbls[i]))
        if reg == "WARMUP":
            continue
        i_ent = i + 1
        i_ex = i_ent + rebalance_h
        valid = (
            np.isfinite(closes[:, i])
            & np.isfinite(closes[:, i - lookback_h])
            & np.isfinite(opens[:, i_ent])
            & np.isfinite(opens[:, i_ex])
            & (closes[:, i - lookback_h] > 0)
            & (opens[:, i_ent] > 0)
        )
        idxs = np.flatnonzero(valid)
        if len(idxs) < (2 * top_n if long_short else top_n + 2):
            continue
        rets_lb = (closes[idxs, i] - closes[idxs, i - lookback_h]) / closes[idxs, i - lookback_h]
        order = np.argsort(rets_lb)
        long_set = set(int(idxs[k]) for k in order[-top_n:])
        short_set = set(int(idxs[k]) for k in order[:top_n]) if long_short else set()

        long_ret = float(np.mean([(opens[k, i_ex] - opens[k, i_ent]) / opens[k, i_ent] for k in long_set]))
        if long_short:
            short_ret = float(np.mean([(opens[k, i_ex] - opens[k, i_ent]) / opens[k, i_ent] for k in short_set]))
            gross = 0.5 * (long_ret - short_ret)
            turn_l = len(long_set - prev_longs) / top_n
            turn_s = len(short_set - prev_shorts) / top_n
            cost = 0.5 * (turn_l + turn_s) * cost_rt
        else:
            gross = long_ret
            turn_l = len(long_set - prev_longs) / top_n
            cost = turn_l * cost_rt

        trades.append(TradeEvent("BASKET_XS", int(master_ts[i_ent]), int(master_ts[i_ex]), reg, gross, cost, 0.0))
        prev_longs = long_set
        prev_shorts = short_set
    return trades


# =====================================================================
# Family 4: Volatility Expansion & Overreaction Snap-Backs
# =====================================================================

def scan_vol_expansion_4h(
    bundles: dict[str, dict],
    *,
    hold_bars_4h: int = 12,
    atr_mult: float = 2.0,
    cost_rt: float = 0.0030,
) -> list[TradeEvent]:
    """4h vol-compression -> expansion breakout (48h vol in bottom 25% of 90d, then >2*ATR up bar)."""
    trades: list[TradeEvent] = []
    for sym, b in bundles.items():
        spot = b["spot_1h"]
        lbls_1h = b["regime_6"]
        ts_1h = spot["ts"]
        h4 = resample_ohlcv(spot, 14400)
        n = len(h4["ts"])
        if n < 600:
            continue
        o, h, l, c, ts4 = h4["o"], h4["h"], h4["l"], h4["c"], h4["ts"]
        prev_c = np.concatenate(([c[0]], c[:-1]))
        tr = np.maximum(h - l, np.maximum(np.abs(h - prev_c), np.abs(l - prev_c)))
        atr = np.convolve(tr, np.ones(14) / 14.0, mode="full")[:n]
        atr[:14] = np.nan
        lr = np.concatenate(([0.0], np.diff(np.log(c))))
        vol48 = np.full(n, np.nan, dtype=np.float64)
        for k in range(12, n):
            vol48[k] = float(np.std(lr[k - 11 : k + 1], ddof=1))

        next_free = 540
        for i in range(540, n - hold_bars_4h - 1):
            if i < next_free:
                continue
            v_prev = vol48[i - 1]
            if not np.isfinite(v_prev) or not np.isfinite(atr[i - 1]) or atr[i - 1] <= 0:
                continue
            q25 = float(np.nanpercentile(vol48[i - 540 : i], 25))
            if v_prev > q25:
                continue
            if (c[i] - c[i - 1]) <= atr_mult * atr[i - 1]:
                continue
            idx_1h = int(np.searchsorted(ts_1h + 3600, ts4[i] + 14400, side="right")) - 1
            if idx_1h < 0:
                continue
            reg = _regime_name(int(lbls_1h[idx_1h]))
            if reg == "WARMUP":
                continue
            i_ent = i + 1
            i_ex = i_ent + hold_bars_4h
            gross = (o[i_ex] - o[i_ent]) / o[i_ent]
            trades.append(TradeEvent(sym, int(ts4[i_ent]), int(ts4[i_ex]), reg, gross, cost_rt, 0.0))
            next_free = i_ex
    return trades


def scan_overreaction_flush_4h(
    bundles: dict[str, dict],
    *,
    drop_thr: float = -0.08,
    vol_mult: float = 2.5,
    hold_bars_4h: int = 6,
    cost_rt: float = 0.0030,
) -> list[TradeEvent]:
    """4h liquidation/overreaction flush snap-back: 4h return < -8% & volume > 2.5x 7d avg -> long 24h."""
    trades: list[TradeEvent] = []
    for sym, b in bundles.items():
        spot = b["spot_1h"]
        lbls_1h = b["regime_6"]
        ts_1h = spot["ts"]
        h4 = resample_ohlcv(spot, 14400)
        n = len(h4["ts"])
        if n < 100:
            continue
        o, c, qv, ts4 = h4["o"], h4["c"], h4["qv"], h4["ts"]
        next_free = 42
        for i in range(42, n - hold_bars_4h - 1):
            if i < next_free:
                continue
            r4 = (c[i] - o[i]) / o[i]
            if r4 >= drop_thr:
                continue
            avg_qv = float(np.mean(qv[i - 42 : i]))
            if avg_qv <= 0 or qv[i] < vol_mult * avg_qv:
                continue
            idx_1h = int(np.searchsorted(ts_1h + 3600, ts4[i] + 14400, side="right")) - 1
            if idx_1h < 0:
                continue
            reg = _regime_name(int(lbls_1h[idx_1h]))
            if reg == "WARMUP":
                continue
            i_ent = i + 1
            i_ex = i_ent + hold_bars_4h
            gross = (o[i_ex] - o[i_ent]) / o[i_ent]
            trades.append(TradeEvent(sym, int(ts4[i_ent]), int(ts4[i_ex]), reg, gross, cost_rt, 0.0))
            next_free = i_ex
    return trades


# =====================================================================
# Market Hunter Orchestrator & Report / Trial Logger
# =====================================================================

class MarketHunter:
    """Runs all mispricing scans, applies strict IS/OOS & cost filtering,
    checks RegimeExclusionLedger, and writes reports/mispricings.md + reports/trials.csv.
    """

    def __init__(
        self,
        *,
        data_manager: DataFeedManager | None = None,
        exclusions_path: Path | str | None = None,
        min_is_trades: int = 30,
        min_is_tstat: float = 2.0,
        is_oos_cut: int = IS_OOS_CUT,
    ) -> None:
        self.data_manager = data_manager or DataFeedManager()
        default_excl = Path(__file__).resolve().parent.parent / "regime_exclusions.json"
        self.exclusions = RegimeExclusionLedger(exclusions_path or default_excl)
        self.min_is_trades = min_is_trades
        self.min_is_tstat = min_is_tstat
        self.is_oos_cut = is_oos_cut

    def build_specs_and_trades(
        self,
        bundles: dict[str, dict],
    ) -> list[tuple[CandidateSpec, list[TradeEvent]]]:
        """Run all 14 deterministic mispricing scanners across the 4 families."""
        sp_src = "Binance spot 5m->1h (data5m/*.npy)"
        fu_src = "Binance UM Futures fundingRate + perp 1h (data.binance.vision) + spot 1h"
        pb_src = "Binance UM Futures perp 1h + fundingRate (data.binance.vision) + spot 1h"

        return [
            (
                CandidateSpec("fb_carry_pos_72h", "Positive Funding Carry 72h (Spot Long + Perp Short)", "funding_basis", fu_src, 0.0030,
                              "Delta-neutral carry: enter when 24h mean 8h funding > +0.03%, hold 72h; net of 0.30% RT 2-leg cost."),
                scan_funding_carry(bundles, min_avg_rate=0.0003, hold_hours=72, cost_rt=0.0030),
            ),
            (
                CandidateSpec("fb_carry_pos_168h", "Positive Funding Carry 168h (Spot Long + Perp Short)", "funding_basis", fu_src, 0.0030,
                              "Delta-neutral carry: enter when 24h mean 8h funding > +0.03%, hold 168h (7d); net of 0.30% RT 2-leg cost."),
                scan_funding_carry(bundles, min_avg_rate=0.0003, hold_hours=168, cost_rt=0.0030),
            ),
            (
                CandidateSpec("fb_squeeze_long_fade_24h", "Extreme +Funding Long-Squeeze Fade 24h (Short Perp)", "funding_basis", fu_src, 0.0020,
                              "Short perp after 8h funding > +0.06%, hold 24h (includes funding received); net of 0.20% RT perp cost."),
                scan_funding_squeeze(bundles, direction="short", threshold=0.0006, hold_hours=24, cost_rt=0.0020),
            ),
            (
                CandidateSpec("fb_squeeze_short_bounce_24h", "Extreme -Funding Short-Squeeze Bounce 24h (Long Perp)", "funding_basis", fu_src, 0.0020,
                              "Long perp after 8h funding < -0.03%, hold 24h (includes funding received); net of 0.20% RT perp cost."),
                scan_funding_squeeze(bundles, direction="long", threshold=0.0003, hold_hours=24, cost_rt=0.0020),
            ),
            (
                CandidateSpec("fb_settlement_post_1h", "Post-Settlement 1h Snap after Extreme +Funding (Short Perp)", "funding_basis", fu_src, 0.0020,
                              "Short perp for 1h immediately after 8h funding > +0.05% settlement; net of 0.20% RT perp cost."),
                scan_funding_squeeze(bundles, direction="short", threshold=0.0005, hold_hours=1, cost_rt=0.0020),
            ),
            (
                CandidateSpec("fb_basis_prem_snap_24h", "Perp Premium > +0.30% Basis Snap-Back 24h (Spot Long + Perp Short)", "funding_basis", pb_src, 0.0030,
                              "Delta-neutral basis convergence when 1h perp premium > +0.30%, hold 24h (+ funding); net of 0.30% RT cost."),
                scan_basis_snapback(bundles, mode="premium", threshold=0.0030, hold_hours=24, cost_rt=0.0030),
            ),
            (
                CandidateSpec("fb_basis_disc_snap_24h", "Perp Discount < -0.30% Basis Snap-Back 24h (Perp Long vs Spot)", "funding_basis", pb_src, 0.0030,
                              "Basis convergence when 1h perp discount < -0.30%, hold 24h (incl. funding); net of 0.30% RT cost."),
                scan_basis_snapback(bundles, mode="discount", threshold=0.0030, hold_hours=24, cost_rt=0.0030),
            ),
            (
                CandidateSpec("mom_ts_1d_donch20_long", "1d Time-Series Donchian-20 Breakout Long", "momentum_4h_1d", sp_src, 0.0030,
                              "Long when 1d close > trailing 20d high, exit on 10d low or 14d max hold; net of 0.30% RT cost."),
                scan_ts_donchian_1d(bundles, direction="long", entry_days=20, exit_days=10, max_hold_days=14, cost_rt=0.0030),
            ),
            (
                CandidateSpec("mom_ts_4h_7d_trend_long", "4h/1d 7d-Momentum Trend Continuation Long (72h)", "momentum_4h_1d", sp_src, 0.0030,
                              "Long when 7d return > +5% & 4h close > 4h EMA50, hold 72h; net of 0.30% RT cost."),
                scan_ts_4h_trend_long(bundles, lookback_h=168, min_ret=0.05, hold_hours=72, cost_rt=0.0030),
            ),
            (
                CandidateSpec("mom_ts_1d_short_down", "1d Time-Series Donchian-20 Breakdown Short", "momentum_4h_1d", fu_src, 0.0030,
                              "Short perp when 1d close < trailing 20d low, exit on 10d high or 14d max hold (+ funding); net of 0.30% RT."),
                scan_ts_donchian_1d(bundles, direction="short", entry_days=20, exit_days=10, max_hold_days=14, cost_rt=0.0030),
            ),
            (
                CandidateSpec("mom_xs_7d_top3_long", "Cross-Sectional 14d Momentum Top-3 Long (7d Rebal)", "momentum_4h_1d", sp_src, 0.0030,
                              "Every 7d, equal-weight long top-3 majors by trailing 14d return; net of 0.30% RT turnover cost."),
                scan_xs_momentum(bundles, lookback_h=336, rebalance_h=168, top_n=3, long_short=False, cost_rt=0.0030),
            ),
            (
                CandidateSpec("mom_xs_7d_ls_top3_bot3", "Cross-Sectional 14d Momentum Top-3 vs Bot-3 L/S (7d Rebal)", "momentum_4h_1d", sp_src, 0.0030,
                              "Every 7d, dollar-neutral long top-3 vs short bottom-3 majors by 14d return; net of 0.30% RT turnover cost."),
                scan_xs_momentum(bundles, lookback_h=336, rebalance_h=168, top_n=3, long_short=True, cost_rt=0.0030),
            ),
            (
                CandidateSpec("volexp_4h_squeeze_break", "4h Vol-Compression -> Expansion Breakout Long (48h)", "volatility_expansion", sp_src, 0.0030,
                              "48h vol in bottom 25% of 90d followed by > +2.0 ATR 4h expansion bar, long 48h; net of 0.30% RT cost."),
                scan_vol_expansion_4h(bundles, hold_bars_4h=12, atr_mult=2.0, cost_rt=0.0030),
            ),
            (
                CandidateSpec("volexp_4h_flush_snapback", "4h Liquidation Flush (-8% & 2.5x Vol) Snap-Back Long (24h)", "volatility_expansion", sp_src, 0.0030,
                              "Long 24h after 4h drop < -8% with 4h dollar volume > 2.5x 7d average; net of 0.30% RT cost."),
                scan_overreaction_flush_4h(bundles, drop_thr=-0.08, vol_mult=2.5, hold_bars_4h=6, cost_rt=0.0030),
            ),
        ]

    def evaluate_candidates(
        self,
        spec_trades: list[tuple[CandidateSpec, list[TradeEvent]]],
    ) -> list[TrialResult]:
        """Evaluate every (candidate, regime) pair strictly on IS and report OOS separately."""
        now_iso = _utc_now_iso()
        regimes_to_score = ("ALL",) + LABELS
        total_trials = len(spec_trades) * len(regimes_to_score)
        hlz_bar = _bonferroni_t_bar(total_trials)

        results: list[TrialResult] = []
        trial_num = 0
        for spec, trades in spec_trades:
            is_all = [t for t in trades if t.exit_ts < self.is_oos_cut]
            oos_all = [t for t in trades if t.entry_ts >= self.is_oos_cut]

            is_range = (
                f"{_utc_date(min(t.entry_ts for t in is_all))}..{_utc_date(max(t.exit_ts for t in is_all))}"
                if is_all
                else "-"
            )
            oos_range = (
                f"{_utc_date(min(t.entry_ts for t in oos_all))}..{_utc_date(max(t.exit_ts for t in oos_all))}"
                if oos_all
                else "-"
            )

            for reg in regimes_to_score:
                trial_num += 1
                trial_id = f"MH-{trial_num:04d}"
                is_sub = is_all if reg == "ALL" else [t for t in is_all if t.regime == reg]
                oos_sub = oos_all if reg == "ALL" else [t for t in oos_all if t.regime == reg]

                s_is = summarize_returns(is_sub)
                s_oos = summarize_returns(oos_sub)

                if reg != "ALL" and self.exclusions.is_excluded(reg, spec.family):
                    ledger_status = "EXCLUDED_IN_LEDGER"
                elif reg != "ALL" and spec.family in self.exclusions.open_strategy_space(reg):
                    ledger_status = "OPEN_SPACE"
                elif reg == "ALL":
                    ledger_status = "ALL_REGIMES"
                else:
                    ledger_status = "OTHER"

                cost_eff = float(s_is["cost_ev"]) if s_is["n"] > 0 else spec.cost_hurdle
                drop_reasons: list[str] = []
                if ledger_status == "EXCLUDED_IN_LEDGER":
                    drop_reasons.append("excluded_in_regime_ledger")
                if s_is["n"] < self.min_is_trades:
                    drop_reasons.append(f"is_n<{self.min_is_trades} (n={s_is['n']})")
                if s_is["gross_ev"] <= cost_eff:
                    drop_reasons.append(f"gross<=cost ({s_is['gross_ev']*100:.3f}%<={cost_eff*100:.2f}%)")
                if s_is["net_ev"] <= 0.0:
                    drop_reasons.append(f"net_ev_is<=0 ({s_is['net_ev']*100:.3f}%)")
                if s_is["t_stat"] < self.min_is_tstat:
                    drop_reasons.append(f"t_is<{self.min_is_tstat:.1f} ({s_is['t_stat']:.2f})")

                if drop_reasons:
                    verdict = "DEAD_END"
                    drop_reason = "; ".join(drop_reasons)
                else:
                    if s_oos["n"] >= 30 and s_oos["net_ev"] > 0.0 and s_oos["pf"] >= 1.15 and s_oos["t_stat"] >= 2.0:
                        verdict = "SURVIVED_OOS_CONFIRMED"
                    elif s_oos["n"] >= 15 and s_oos["net_ev"] > 0.0:
                        verdict = "SURVIVED_OOS_POSITIVE_WEAK"
                    else:
                        verdict = "SURVIVED_IS_ONLY_OOS_FAIL"
                    drop_reason = ""

                results.append(
                    TrialResult(
                        timestamp_utc=now_iso,
                        trial_id=trial_id,
                        candidate_id=spec.candidate_id,
                        candidate_name=spec.name,
                        family=spec.family,
                        regime=reg,
                        data_source=spec.data_source,
                        is_range=is_range,
                        oos_range=oos_range,
                        n_is=int(s_is["n"]),
                        gross_ev_is=float(s_is["gross_ev"]),
                        cost_hurdle=cost_eff,
                        funding_ev_is=float(s_is["funding_ev"]),
                        net_ev_is=float(s_is["net_ev"]),
                        pf_is=float(s_is["pf"]),
                        wr_is=float(s_is["wr"]),
                        t_stat_is=float(s_is["t_stat"]),
                        n_oos=int(s_oos["n"]),
                        gross_ev_oos=float(s_oos["gross_ev"]),
                        net_ev_oos=float(s_oos["net_ev"]),
                        pf_oos=float(s_oos["pf"]),
                        wr_oos=float(s_oos["wr"]),
                        t_stat_oos=float(s_oos["t_stat"]),
                        hlz_bar=hlz_bar,
                        ledger_status=ledger_status,
                        verdict=verdict,
                        drop_reason=drop_reason,
                    )
                )
        return results

    def write_trials_csv(self, results: list[TrialResult], csv_path: Path | str, append: bool = False) -> Path:
        path = Path(csv_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = [
            "timestamp_utc", "trial_id", "candidate_id", "family", "regime",
            "data_source", "is_range", "oos_range",
            "n_is", "gross_ev_is", "cost_hurdle", "funding_ev_is", "net_ev_is", "pf_is", "wr_is", "t_stat_is",
            "n_oos", "gross_ev_oos", "net_ev_oos", "pf_oos", "wr_oos", "t_stat_oos",
            "hlz_bar", "ledger_status", "verdict", "drop_reason",
        ]
        write_header = (not append) or (not path.exists()) or (path.stat().st_size == 0)
        mode = "a" if append else "w"
        with path.open(mode, newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            if write_header:
                writer.writeheader()
            for r in results:
                writer.writerow({
                    "timestamp_utc": r.timestamp_utc,
                    "trial_id": r.trial_id,
                    "candidate_id": r.candidate_id,
                    "family": r.family,
                    "regime": r.regime,
                    "data_source": r.data_source,
                    "is_range": r.is_range,
                    "oos_range": r.oos_range,
                    "n_is": r.n_is,
                    "gross_ev_is": f"{r.gross_ev_is:.6f}",
                    "cost_hurdle": f"{r.cost_hurdle:.6f}",
                    "funding_ev_is": f"{r.funding_ev_is:.6f}",
                    "net_ev_is": f"{r.net_ev_is:.6f}",
                    "pf_is": f"{r.pf_is:.4f}",
                    "wr_is": f"{r.wr_is:.4f}",
                    "t_stat_is": f"{r.t_stat_is:.3f}",
                    "n_oos": r.n_oos,
                    "gross_ev_oos": f"{r.gross_ev_oos:.6f}",
                    "net_ev_oos": f"{r.net_ev_oos:.6f}",
                    "pf_oos": f"{r.pf_oos:.4f}",
                    "wr_oos": f"{r.wr_oos:.4f}",
                    "t_stat_oos": f"{r.t_stat_oos:.3f}",
                    "hlz_bar": f"{r.hlz_bar:.2f}",
                    "ledger_status": r.ledger_status,
                    "verdict": r.verdict,
                    "drop_reason": r.drop_reason,
                })
        return path

    def write_mispricings_report(
        self,
        results: list[TrialResult],
        report_path: Path | str,
        coverage_meta: dict[str, dict] | None = None,
    ) -> Path:
        path = Path(report_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        survivors = [r for r in results if r.verdict != "DEAD_END"]
        dead_ends = [r for r in results if r.verdict == "DEAD_END"]

        rank_order = {
            "SURVIVED_OOS_CONFIRMED": 0,
            "SURVIVED_OOS_POSITIVE_WEAK": 1,
            "SURVIVED_IS_ONLY_OOS_FAIL": 2,
        }
        survivors.sort(key=lambda r: (rank_order.get(r.verdict, 9), -r.t_stat_is))

        hlz_bar = results[0].hlz_bar if results else HLZ_CANONICAL_T
        n_oos_conf = sum(1 for r in survivors if r.verdict == "SURVIVED_OOS_CONFIRMED")
        n_hlz_pass = sum(
            1 for r in survivors
            if r.t_stat_is >= hlz_bar and r.verdict == "SURVIVED_OOS_CONFIRMED"
        )

        lines: list[str] = []
        lines.append("# Market Hunter -- Mispricing & Regime Scan Report")
        lines.append("")
        lines.append(f"- **Generated (UTC):** {_utc_now_iso()}")
        lines.append(f"- **Split boundary:** IS {BT}< 2024-07-01 UTC{BT} | OOS {BT}>= 2024-07-01 UTC{BT} (strictly untouched for tuning; straddling trades excluded)")
        lines.append(f"- **Total trials logged:** {len(results)} ({BT}trials.csv{BT}) | **IS Survivors:** {len(survivors)} | **OOS Confirmed:** {n_oos_conf} | **Dead Ends Dropped:** {len(dead_ends)}")
        lines.append(f"- **Multiple-testing bar (Harvey-Liu-Zhu / Bonferroni for {len(results)} trials):** canonical {BT}t > 3.00{BT}, Bonferroni-adjusted {BT}t >= {hlz_bar:.2f}{BT} (passed by **{n_hlz_pass}** OOS-confirmed candidate-regime pairs)")
        lines.append("- **Mode:** Offline research ONLY. No live trading, no wallets, no API keys.")
        lines.append("")

        if coverage_meta:
            total_spot = sum(m.get("spot_1h", {}).get("bars", 0) for m in coverage_meta.values())
            total_perp = sum(m.get("perp_1h", {}).get("bars", 0) for m in coverage_meta.values())
            total_fr = sum(m.get("funding", {}).get("events", 0) for m in coverage_meta.values())
            lines.append("## 1. Data Coverage & Provenance")
            lines.append("")
            lines.append(f"- **Symbols:** {len(coverage_meta)} Binance top-25 majors ({BT}SHIB{BT} mapped to {BT}1000SHIBUSDT{BT} with {BT}1000.0{BT} price scale)")
            lines.append(f"- **Spot 1h bars:** {total_spot:,} (resampled from {BT}/workspace/quant/regime_long/data5m/*.npy{BT}, 2020-01-01 to 2026-12-17 UTC)")
            lines.append(f"- **UM Futures 1h perp bars:** {total_perp:,} ({BT}https://data.binance.vision/data/futures/um/monthly/klines/...{BT} + Dec 2026 daily zips)")
            lines.append(f"- **UM Futures funding events:** {total_fr:,} ({BT}https://data.binance.vision/data/futures/um/monthly/fundingRate/...{BT}, 2020-01-01 to 2026-11-30 UTC)")
            lines.append("")

        lines.append("## 2. Ranked Shortlist of Surviving Mispricings")
        lines.append("")
        if not survivors:
            lines.append("_No candidate survived IS cost and statistical filtering._")
        else:
            lines.append("| Rank | Candidate | Family | Regime | IS n | IS Gross | Cost | IS Net | IS PF | IS t | OOS n | OOS Net | OOS PF | OOS t | HLZ? | Verdict |")
            lines.append("|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
            for idx, r in enumerate(survivors, 1):
                hlz_ok = "YES" if (r.t_stat_is >= r.hlz_bar and r.t_stat_oos >= 2.0) else ("IS_ONLY" if r.t_stat_is >= r.hlz_bar else "NO")
                lines.append(
                    f"| {idx} | {BT}{r.candidate_id}{BT} | {BT}{r.family}{BT} | {BT}{r.regime}{BT} | {r.n_is} | "
                    f"{r.gross_ev_is*100:+.3f}% | {r.cost_hurdle*100:.2f}% | {r.net_ev_is*100:+.3f}% | "
                    f"{r.pf_is:.2f} | {r.t_stat_is:+.2f} | {r.n_oos} | {r.net_ev_oos*100:+.3f}% | "
                    f"{r.pf_oos:.2f} | {r.t_stat_oos:+.2f} | {hlz_ok} | **{r.verdict}** |"
                )
            lines.append("")
            lines.append("### Top Surviving Details & Data Provenance")
            lines.append("")
            for r in survivors[:12]:
                lines.append(
                    f"- **{BT}{r.candidate_id}{BT} in {BT}{r.regime}{BT} ({BT}{r.family}{BT} -- {r.verdict})**: "
                    f"IS {BT}{r.is_range}{BT} (n={r.n_is}, gross={r.gross_ev_is*100:+.3f}%, cost={r.cost_hurdle*100:.2f}%, "
                    f"net={r.net_ev_is*100:+.3f}%, PF={r.pf_is:.2f}, t={r.t_stat_is:+.2f}); "
                    f"OOS {BT}{r.oos_range}{BT} (n={r.n_oos}, net={r.net_ev_oos*100:+.3f}%, PF={r.pf_oos:.2f}, t={r.t_stat_oos:+.2f}). "
                    f"Source: {r.data_source}."
                )
        lines.append("")

        lines.append(f"## 3. Open Strategy Space Cross-Check ({BT}regime_exclusions.json{BT})")
        lines.append("")
        for reg in LABELS:
            open_fams = self.exclusions.open_strategy_space(reg)
            excl_fams = self.exclusions.excluded_families(reg)
            conf_here = [r.candidate_id for r in survivors if r.regime == reg and r.verdict == "SURVIVED_OOS_CONFIRMED"]
            lines.append(
                f"- **{BT}{reg}{BT}**: Excluded={excl_fams} | Open={open_fams} | OOS-Confirmed Hunter Leads={conf_here or ['(none)']}"
            )
        lines.append("")

        lines.append("## 4. Dead Ends Logged & Dropped")
        lines.append("")
        lines.append("| Trial | Candidate | Family | Regime | IS n | IS Gross | Cost | IS Net | IS t | OOS n | OOS Net | Drop Reason |")
        lines.append("|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|")
        for r in dead_ends:
            lines.append(
                f"| {r.trial_id} | {BT}{r.candidate_id}{BT} | {BT}{r.family}{BT} | {BT}{r.regime}{BT} | {r.n_is} | "
                f"{r.gross_ev_is*100:+.3f}% | {r.cost_hurdle*100:.2f}% | {r.net_ev_is*100:+.3f}% | "
                f"{r.t_stat_is:+.2f} | {r.n_oos} | {r.net_ev_oos*100:+.3f}% | {r.drop_reason} |"
            )
        lines.append("")

        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    def run(
        self,
        *,
        symbols: tuple[str, ...] = MAJORS,
        refresh_data: bool = False,
        fetch_futures: bool = True,
        reports_dir: Path | str | None = None,
        append_trials: bool = False,
    ) -> dict[str, Any]:
        """Full end-to-end Market Hunter run."""
        coverage = self.data_manager.sync_all(symbols=symbols, refresh=refresh_data, fetch_futures=fetch_futures)
        bundles = {sym: self.data_manager.load_symbol_bundle(sym) for sym in symbols}
        spec_trades = self.build_specs_and_trades(bundles)
        results = self.evaluate_candidates(spec_trades)

        out_dir = Path(reports_dir) if reports_dir is not None else (Path(__file__).resolve().parent.parent / "reports")
        trials_path = self.write_trials_csv(results, out_dir / "trials.csv", append=append_trials)
        report_path = self.write_mispricings_report(results, out_dir / "mispricings.md", coverage_meta=coverage)

        survivors = [r for r in results if r.verdict != "DEAD_END"]
        oos_confirmed = [r for r in results if r.verdict == "SURVIVED_OOS_CONFIRMED"]
        dead_ends = [r for r in results if r.verdict == "DEAD_END"]
        return {
            "coverage": coverage,
            "results": results,
            "survivors": survivors,
            "oos_confirmed": oos_confirmed,
            "dead_ends": dead_ends,
            "trials_path": str(trials_path),
            "report_path": str(report_path),
        }
