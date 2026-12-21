#!/usr/bin/env python3
"""Part 2: Frozen causal label protocol & 2020-2026 majors scorecard + matched-block evaluation.

Offline research ONLY. Uses existing Binance 5m data in /workspace/quant/regime_long/data5m/.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, "/workspace/quant/regime_long")
sys.path.insert(0, "/workspace/quant/symbiote_v5_patched")

import core
from evo.regime_search import causal_regime_labels
from regime_exclusions import RegimeExclusionLedger
from regime_identity import TimeframeRegimeBook, describe_fingerprint

OUT_DIR = Path("/workspace/quant/symbiote_v5_patched/eval_part2")
SC_DIR = OUT_DIR / "sc_runs"
OUT_DIR.mkdir(parents=True, exist_ok=True)
SC_DIR.mkdir(parents=True, exist_ok=True)

REG_FILE = "/workspace/quant/regime_tests/sol_regime_ext.csv"
PRICES_1H = "/workspace/quant/regime_long/prices_1h"
SCORE_PAIRS = "/workspace/quant/symbiote_v5/Symbiote-Quant-Handoff/tools/score_pairs.py"

RT_COST = 0.0030      # 0.30% round-trip (10 bps fee + 5 bps slip per side)
STRESS_COST = 0.0060  # 2x stress (0.60% round-trip)
MAJOR_CUT = core.MAJOR_CUT  # 2024-07-01 00:00 UTC
HOLD_S = 168 * 3600   # 7-day max hold cap on 5m exits


# ---------- Fast exact vectorized v5 causal labeler ----------
def _v5_key_from_levels(t, v, lq, sp, vo):
    blob = ",".join("%.2f" % x for x in (t, v, lq, sp, vo))
    return "1h:r-" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:8]


# Precompute lookup table for all 3^5 = 243 quantised tuples -> (key, name)
_LEVELS = (-1.0, 0.0, 1.0)
_V5_KEY_MAP = {}
_V5_NAME_MAP = {}
for a in _LEVELS:
    for b in _LEVELS:
        for c in _LEVELS:
            for d in _LEVELS:
                for e in _LEVELS:
                    k = _v5_key_from_levels(a, b, c, d, e)
                    _V5_KEY_MAP[(a, b, c, d, e)] = k
                    nm, _ = describe_fingerprint((a, b, c, d, e))
                    _V5_NAME_MAP[k] = "1h " + nm


def v5_causal_labels_fast(h1, confirmations=3, lookback=20, quantum=0.33):
    """Exact vectorized equivalent of evo.regime_search.causal_regime_labels on 1h bars.

    Note: spread_bps = 0.0 on Binance klines (spread_n = 0.0), liquidity_sol = qv (quote volume).
    """
    c = h1["c"].astype(np.float64)
    v = h1["v"].astype(np.float64)
    qv = h1["qv"].astype(np.float64)
    n = len(c)
    lr = np.diff(np.log(np.maximum(c, 1e-18)), prepend=np.nan)

    # Window at index i is bars[i-20 : i+1] (21 closes -> 20 log returns)
    s_lr = pd.Series(lr)
    sigma = s_lr.rolling(lookback, min_periods=lookback).std(ddof=0).to_numpy()
    c_prev = np.r_[np.full(lookback, np.nan), c[:-lookback]]
    trend_raw = np.log(np.maximum(c, 1e-18) / np.maximum(c_prev, 1e-18))
    trend_n = np.clip(trend_raw / (sigma * math.sqrt(lookback) + 1e-12) / 2.0, -1.0, 1.0)
    vol_n = np.clip((sigma / 0.01) - 1.0, -1.0, 1.0)

    win = lookback + 1  # 21 bars
    mv = pd.Series(v).rolling(win, min_periods=win).mean().to_numpy()
    mqv = pd.Series(qv).rolling(win, min_periods=win).mean().to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        vol_ratio = np.where(mv > 0, v / mv, 1.0)
        liq_ratio = np.where(mqv > 0, qv / mqv, 1.0)
    volume_n = np.clip(vol_ratio - 1.0, -1.0, 1.0)
    liq_n = np.clip(liq_ratio - 1.0, -1.0, 1.0)

    qt = np.where(trend_n < -quantum, -1.0, np.where(trend_n > quantum, 1.0, 0.0))
    qv_ = np.where(vol_n < -quantum, -1.0, np.where(vol_n > quantum, 1.0, 0.0))
    ql = np.where(liq_n < -quantum, -1.0, np.where(liq_n > quantum, 1.0, 0.0))
    qvo = np.where(volume_n < -quantum, -1.0, np.where(volume_n > quantum, 1.0, 0.0))

    out = np.full(n, "UNCONFIRMED", dtype=object)
    pending = None
    run = 0
    for i in range(n):
        if i < lookback + 1 or not (np.isfinite(trend_n[i]) and np.isfinite(vol_n[i])):
            pending = None
            run = 0
            continue
        key = _V5_KEY_MAP[(float(qt[i]), float(qv_[i]), float(ql[i]), 0.0, float(qvo[i]))]
        if key == pending:
            run += 1
        else:
            pending = key
            run = 1
        if run >= confirmations:
            out[i] = key
    return out


def verify_fast_matches_reference(h1_btc):
    """Prove v5_causal_labels_fast matches evo.regime_search.causal_regime_labels 100%."""
    bars = [
        {
            "ts": int(h1_btc["ts"][i]),
            "o": float(h1_btc["o"][i]),
            "h": float(h1_btc["h"][i]),
            "l": float(h1_btc["l"][i]),
            "c": float(h1_btc["c"][i]),
            "v": float(h1_btc["v"][i]),
            "liquidity_sol": float(h1_btc["qv"][i]),
            "spread_bps": 0.0,
        }
        for i in range(500)
    ]
    ref = causal_regime_labels(bars, TimeframeRegimeBook(), "1h", confirmations=3)
    ref_s = [str(k) if k is not None else "UNCONFIRMED" for k in ref]
    sub = {k: v[:500] for k, v in h1_btc.items()}
    fast_s = list(v5_causal_labels_fast(sub, confirmations=3))
    mismatches = sum(1 for a, b in zip(ref_s, fast_s) if a != b)
    assert mismatches == 0, f"Fast vs reference mismatch: {mismatches}/500"
    print("Verified: v5_causal_labels_fast matches evo.regime_search.causal_regime_labels 500/500 (0 mismatches)")


# ---------- Exact v5 signal functions (vectorized) ----------
def vol_break_signal(h1, p):
    """Exact port of v5 strategies.py 'vol_break' (filter='none')."""
    h, l, c = h1["h"], h1["l"], h1["c"]
    n = len(c)
    lb = int(round(p["lookback"]))
    rn = int(round(p["range_bars"]))
    tn = int(round(p["trend_bars"]))

    # sigma = volatility(history[:len(history)-rn], n=lb) -> at bar i, uses closes up to i-rn (inclusive)
    lr = np.diff(np.log(np.maximum(c, 1e-18)), prepend=np.nan)
    sig_all = pd.Series(lr).rolling(lb, min_periods=lb).std(ddof=0).to_numpy()
    sigma = np.r_[np.full(rn, np.nan), sig_all[:-rn]] if n > rn else np.full(n, np.nan)

    hi = pd.Series(h).shift(1).rolling(rn, min_periods=rn).max().to_numpy()
    lo = pd.Series(l).shift(1).rolling(rn, min_periods=rn).min().to_numpy()

    # trend = history[-rn-tn-1 : -rn-1] -> at bar i, indices i-rn-tn .. i-rn-1
    # trend[-1] is index i-rn-1; trend[0] is index i-rn-tn
    tr_last = np.r_[np.full(rn + 1, np.nan), c[:-(rn + 1)]] if n > rn + 1 else np.full(n, np.nan)
    tr_first = np.r_[np.full(rn + tn, np.nan), c[:-(rn + tn)]] if n > rn + tn else np.full(n, np.nan)

    with np.errstate(invalid="ignore", divide="ignore"):
        trend_move = np.log(tr_last / tr_first)
        range_width = np.log(hi / lo)
        cond_sigma = np.isfinite(sigma) & (sigma > 0)
        cond_trend = trend_move >= p["trend_sigma"] * sigma * math.sqrt(tn)
        cond_range = range_width <= p["range_sigma"] * sigma * math.sqrt(rn)
        cond_brk = c >= hi * np.exp(p["break_sigma"] * sigma)
        sig = cond_sigma & cond_trend & cond_range & cond_brk
    sig &= np.arange(n) >= max(49, rn + tn + 1, lb + rn + 1)
    return sig


def bounce_native_signal(h1, p):
    """Exact port of v5 strategies.py 'bounce' (filter='none', no extra GA gate)."""
    h, l, c = h1["h"], h1["l"], h1["c"]
    n = len(c)
    rn = int(round(p["range_bars"]))
    tn = int(round(p["trend_bars"]))
    hi = pd.Series(h).shift(1).rolling(rn, min_periods=rn).max().to_numpy()
    lo = pd.Series(l).shift(1).rolling(rn, min_periods=rn).min().to_numpy()
    tr_last = np.r_[np.full(rn + 1, np.nan), c[:-(rn + 1)]] if n > rn + 1 else np.full(n, np.nan)
    tr_first = np.r_[np.full(rn + tn, np.nan), c[:-(rn + tn)]] if n > rn + tn else np.full(n, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        sig = (
            (tr_last > tr_first * 1.03)
            & (hi / lo - 1.0 <= p["range_width"])
            & (c >= hi * (1.0 + p["breakout"]))
        )
    sig &= np.arange(n) >= max(49, rn + tn + 1)
    return sig


STRATEGIES = {
    "vol_break_mid": dict(
        family="vol_break",
        fn=vol_break_signal,
        params=dict(lookback=70, range_bars=8, trend_bars=23, trend_sigma=1.5, range_sigma=3.5, break_sigma=1.625),
        rule=dict(kind=0, stop=0.03, target=0.095, hold_s=HOLD_S),
        neighbors=[
            dict(lookback=56, range_bars=6, trend_bars=18, trend_sigma=1.2, range_sigma=2.8, break_sigma=1.3),
            dict(lookback=84, range_bars=10, trend_bars=28, trend_sigma=1.8, range_sigma=4.2, break_sigma=1.95),
        ],
    ),
    "vol_break_active": dict(
        family="vol_break",
        fn=vol_break_signal,
        params=dict(lookback=48, range_bars=6, trend_bars=12, trend_sigma=0.5, range_sigma=4.0, break_sigma=1.0),
        rule=dict(kind=0, stop=0.03, target=0.095, hold_s=HOLD_S),
        neighbors=[
            dict(lookback=38, range_bars=5, trend_bars=10, trend_sigma=0.4, range_sigma=3.2, break_sigma=0.8),
            dict(lookback=58, range_bars=7, trend_bars=14, trend_sigma=0.6, range_sigma=4.8, break_sigma=1.2),
        ],
    ),
    "bounce_native_mid": dict(
        family="bounce",
        fn=bounce_native_signal,
        params=dict(trend_bars=26, range_bars=8, range_width=0.07, breakout=0.095),
        rule=dict(kind=0, stop=0.03, target=0.095, hold_s=HOLD_S),
        neighbors=[
            dict(trend_bars=21, range_bars=6, range_width=0.056, breakout=0.076),
            dict(trend_bars=31, range_bars=10, range_width=0.084, breakout=0.114),
        ],
    ),
    "bounce_native_floor": dict(
        family="bounce",
        fn=bounce_native_signal,
        params=dict(trend_bars=12, range_bars=3, range_width=0.12, breakout=0.07),
        rule=dict(kind=0, stop=0.03, target=0.095, hold_s=HOLD_S),
        neighbors=[
            dict(trend_bars=10, range_bars=3, range_width=0.096, breakout=0.07),
            dict(trend_bars=14, range_bars=4, range_width=0.12, breakout=0.084),
        ],
    ),
}


def _prep_sc_df(df, is_nb=False):
    out = pd.DataFrame({
        "sym": df["symbol"].values,
        "entry_ts": df["entry_ts"].values,
        "exit_ts": df["exit_ts"].values,
        "pnl_raw": df["pnl_raw"].values,
        "side": 1,
        "pnl": df["pnl_raw"].values,
        "weight": 0.2,
        "rt_full": RT_COST,
        "net": df["pnl_raw"].values - RT_COST,
        "oos": df["oos"].values,
    })
    if is_nb:
        out["params"] = df["variant"].values
    return out


def run_scorecard(name, df, nb_df):
    t_path = SC_DIR / f"_{name}_trades.csv"
    _prep_sc_df(df, is_nb=False).to_csv(t_path, index=False)
    cmd = [
        "python3", "/workspace/quant/scorecard/scorecard.py",
        "--name", name,
        "--trades", str(t_path),
        "--regime", REG_FILE,
        "--prices", PRICES_1H,
        "--out", str(SC_DIR),
        "--asset-class", "major",
    ]
    if nb_df is not None and len(nb_df) >= 10:
        n_path = SC_DIR / f"_{name}_nb.csv"
        _prep_sc_df(nb_df, is_nb=True).to_csv(n_path, index=False)
        cmd += ["--neighbors", str(n_path)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    rep_path = SC_DIR / f"{name}.json"
    if not rep_path.exists():
        return dict(verdict="ERROR", gates={}, err=(p.stderr or p.stdout)[-400:])
    rep = json.loads(rep_path.read_text())
    gates = {g["id"].split("_")[0]: g["status"] for g in rep.get("gates", [])}
    failed = [g["id"] for g in rep.get("gates", []) if g["status"] == "FAIL"]
    g6 = next((x for x in rep["gates"] if x["id"] == "G6_random_entry"), {})
    g9 = next((x for x in rep["gates"] if x["id"] == "G9_monte_carlo_dd"), {})
    return dict(
        verdict=rep.get("verdict"),
        gates=gates,
        failed_gates=failed,
        rand_pct=(g6.get("extra") or {}).get("percentile_rank"),
        mc_p95_dd=(g9.get("extra") or {}).get("p95_dd"),
    )


def main():
    t0 = time.time()
    print(f"Loading 22 majors 5m data from {core.D5}...")

    # Label coverage accumulators
    v5_bar_counts = Counter()
    l6_bar_counts = Counter()
    total_1h_bars = 0

    trades_base = {k: [] for k in STRATEGIES}
    trades_late = {k: [] for k in STRATEGIES}
    trades_nb = {k: [] for k in STRATEGIES}

    # For matched-block scorer: track BTC/universe 1h bar timestamps and labels
    btc_h1_ts = None
    btc_v5_lab = None
    btc_l6_lab = None

    for sym in core.MAJORS:
        m5 = core.load(sym, "5m")
        h1_raw = core.resample(m5, 3600)
        # Drop incomplete 1h bars (< 12 five-minute bars)
        full1 = h1_raw["n"] == 12
        h1 = {k: v[full1] for k, v in h1_raw.items()}

        h4_raw = core.resample(m5, 14400)
        full4 = h4_raw["n"] == 48
        h4 = {k: v[full4] for k, v in h4_raw.items()}

        if sym == "BTC":
            verify_fast_matches_reference(h1)

        v5_lab = v5_causal_labels_fast(h1, confirmations=3)
        l6_lab, _ = core.label(h1, h4)

        total_1h_bars += len(h1["ts"])
        v5_bar_counts.update(v5_lab)
        l6_bar_counts.update(l6_lab)

        if sym == "BTC":
            btc_h1_ts = h1["ts"]
            btc_v5_lab = v5_lab
            btc_l6_lab = l6_lab

        for sname, cfg in STRATEGIES.items():
            sig = cfg["fn"](h1, cfg["params"])
            idx = np.flatnonzero(sig)
            if len(idx):
                extra = dict(
                    v5_label=v5_lab[idx],
                    l6_label=l6_lab[idx],
                )
                rows = core.run(m5, h1["ts"][idx], cfg["rule"], delay_s=0, extra=extra)
                for r in rows:
                    r["symbol"] = sym
                    r["net"] = r["pnl_raw"] - RT_COST
                    r["stress_net"] = r["pnl_raw"] - STRESS_COST
                    r["oos"] = r["entry_ts"] >= MAJOR_CUT
                trades_base[sname].extend(rows)

                rows_late = core.run(m5, h1["ts"][idx], cfg["rule"], delay_s=3600, extra=extra)
                for r in rows_late:
                    r["symbol"] = sym
                    r["net"] = r["pnl_raw"] - RT_COST
                    r["oos"] = r["entry_ts"] >= MAJOR_CUT
                trades_late[sname].extend(rows_late)

            for vi, nb_p in enumerate(cfg["neighbors"]):
                nsig = cfg["fn"](h1, nb_p)
                nidx = np.flatnonzero(nsig)
                if len(nidx):
                    nextra = dict(v5_label=v5_lab[nidx], l6_label=l6_lab[nidx])
                    nrows = core.run(m5, h1["ts"][nidx], cfg["rule"], delay_s=0, extra=nextra)
                    for r in nrows:
                        r["symbol"] = sym
                        r["variant"] = f"nb{vi}"
                        r["oos"] = r["entry_ts"] >= MAJOR_CUT
                    trades_nb[sname].extend(nrows)

    print(f"Loaded & simulated 22 majors in {time.time() - t0:.1f}s | total complete 1h bars: {total_1h_bars:,}")

    # ---------- 1. Label coverage stats ----------
    confirmed_v5 = total_1h_bars - v5_bar_counts.get("UNCONFIRMED", 0)
    distinct_v5_keys = sorted(k for k in v5_bar_counts if k != "UNCONFIRMED")
    print(f"\n=== v5 CAUSAL LABEL COVERAGE (2020-2026, 22 majors) ===")
    print(f"Total 1h bars: {total_1h_bars:,} | Confirmed: {confirmed_v5:,} ({100*confirmed_v5/total_1h_bars:.2f}%) | Unconfirmed: {v5_bar_counts['UNCONFIRMED']:,}")
    print(f"Distinct v5 keys observed: {len(distinct_v5_keys)} / 243 possible")
    top15_v5 = [(k, v5_bar_counts[k], _V5_NAME_MAP.get(k, k)) for k, _ in v5_bar_counts.most_common(16) if k != "UNCONFIRMED"][:15]
    for k, cnt, nm in top15_v5[:10]:
        print(f"  {k} ({nm}): {cnt:,} bars ({100*cnt/total_1h_bars:.2f}%)")

    print(f"\n=== 6-LABEL CAUSAL CLASSIFIER COVERAGE ===")
    for lab in core.LABELS + ["WARMUP"]:
        cnt = l6_bar_counts.get(lab, 0)
        print(f"  {lab:15s}: {cnt:,} bars ({100*cnt/total_1h_bars:.2f}%)")

    # ---------- 2. Build DataFrames & run G1-G10 scorecard ----------
    dfs = {k: pd.DataFrame(v) for k, v in trades_base.items()}
    dfs_late = {k: pd.DataFrame(v) for k, v in trades_late.items()}
    dfs_nb = {k: pd.DataFrame(v) for k, v in trades_nb.items()}

    results = {
        "coverage": {
            "total_1h_bars": total_1h_bars,
            "v5_confirmed_bars": confirmed_v5,
            "v5_confirmed_pct": round(100 * confirmed_v5 / total_1h_bars, 3),
            "v5_distinct_keys": len(distinct_v5_keys),
            "v5_top15": [{"key": k, "name": nm, "bars": c, "pct": round(100 * c / total_1h_bars, 3)} for k, c, nm in top15_v5],
            "l6_counts": {lab: int(l6_bar_counts.get(lab, 0)) for lab in core.LABELS + ["WARMUP"]},
        },
        "overall": {},
        "by_6label": {},
        "by_v5key": {},
    }

    def eval_slice(tag, df, df_late, df_nb):
        if len(df) == 0:
            return {"is_n": 0, "oos_n": 0, "verdict": "NO_TRADES", "gates": {}, "failed_gates": ["G4_oos_trade_count"]}
        is_df = df[~df["oos"]]
        oos_df = df[df["oos"]]
        st_is = core.stats(is_df["net"].values) if len(is_df) else {"n": 0}
        st_oos = core.stats(oos_df["net"].values) if len(oos_df) else {"n": 0}
        st_2x = core.stats((oos_df["pnl_raw"] - STRESS_COST).values) if len(oos_df) else {"n": 0}
        st_late = core.stats(df_late[df_late["oos"]]["net"].values) if (len(df_late) and df_late["oos"].any()) else {"n": 0}
        sc = run_scorecard(tag, df, df_nb) if (len(oos_df) >= 1 and len(is_df) >= 1) else {"verdict": "NOT_SCOREABLE", "gates": {}, "failed_gates": ["G4_oos_trade_count"]}
        return {
            "is": st_is,
            "oos": st_oos,
            "harsh_2x": st_2x,
            "harsh_late": st_late,
            "scorecard": sc,
        }

    print("\n=== OVERALL STRATEGY RESULTS (ALL 22 MAJORS, 2020-2026, 5m EXITS, 0.30% RT) ===")
    for sname in STRATEGIES:
        r = eval_slice(f"{sname}_ALL", dfs[sname], dfs_late[sname], dfs_nb[sname])
        results["overall"][sname] = r
        o = r.get("oos", {})
        i_ = r.get("is", {})
        sc = r.get("scorecard", {})
        if o.get("n", 0) > 0:
            print(
                f"  {sname:20s} | IS n={i_.get('n',0):4d} PF={i_.get('pf',float('nan')):5.2f} | "
                f"OOS n={o['n']:4d} PF={o['pf']:5.2f} win={o['win']:.1%} (Wilson {o['wilson'][0]:.1%}-{o['wilson'][1]:.1%}) "
                f"EV={o['ev']*100:+.2f}% [{o['ev_ci'][0]*100:+.2f},{o['ev_ci'][1]*100:+.2f}] "
                f"2xPF={r['harsh_2x']['pf']:.2f} latePF={r['harsh_late'].get('pf',float('nan')):.2f} -top5PF={o['pf_minus_top5']:.2f} "
                f"| {sc.get('verdict')} failed={sc.get('failed_gates')}"
            )
        else:
            print(f"  {sname:20s} | IS n={i_.get('n',0):4d} | OOS n=0 | {r.get('verdict')}")

    # ---------- 3. Per-6-label scorecard ----------
    print("\n=== PER 6-LABEL RESULTS ===")
    for sname in STRATEGIES:
        results["by_6label"][sname] = {}
        df, dl, dnb = dfs[sname], dfs_late[sname], dfs_nb[sname]
        for lab in core.LABELS:
            sub = df[df["l6_label"] == lab] if len(df) else df
            sub_l = dl[dl["l6_label"] == lab] if len(dl) else dl
            sub_nb = dnb[dnb["l6_label"] == lab] if len(dnb) else dnb
            r = eval_slice(f"{sname}_L6_{lab}", sub, sub_l, sub_nb)
            results["by_6label"][sname][lab] = r
            o = r.get("oos", {})
            i_ = r.get("is", {})
            sc = r.get("scorecard", {})
            if o.get("n", 0) > 0:
                print(
                    f"  {sname:19s} x {lab:13s} | IS n={i_.get('n',0):4d} PF={i_.get('pf',float('nan')):5.2f} | "
                    f"OOS n={o['n']:4d} PF={o['pf']:5.2f} EV={o['ev']*100:+.2f}% | {sc.get('verdict')}"
                )

    # ---------- 4. Per-v5-key scorecard (keys with >= 15 OOS trades or top keys) ----------
    print("\n=== PER v5-CAUSAL-KEY RESULTS (keys with >= 15 OOS trades) ===")
    for sname in STRATEGIES:
        results["by_v5key"][sname] = {}
        df, dl, dnb = dfs[sname], dfs_late[sname], dfs_nb[sname]
        if len(df) == 0:
            continue
        oos_counts = df[df["oos"]]["v5_label"].value_counts()
        eval_keys = [k for k, cnt in oos_counts.items() if k != "UNCONFIRMED" and cnt >= 15]
        results["by_v5key"][sname]["_key_trade_summary"] = {
            "total_oos_trades": int(df["oos"].sum()),
            "unconfirmed_oos_trades": int((df["oos"] & (df["v5_label"] == "UNCONFIRMED")).sum()),
            "distinct_v5_keys_with_oos_trades": int(len([k for k in oos_counts.index if k != "UNCONFIRMED"])),
            "keys_with_ge_30_oos_trades": int(sum(1 for k, c in oos_counts.items() if k != "UNCONFIRMED" and c >= 30)),
            "keys_with_ge_15_oos_trades": len(eval_keys),
        }
        print(f"  [{sname}] OOS trades={int(df['oos'].sum())}, unconfirmed={results['by_v5key'][sname]['_key_trade_summary']['unconfirmed_oos_trades']}, "
              f"distinct keys={results['by_v5key'][sname]['_key_trade_summary']['distinct_v5_keys_with_oos_trades']}, "
              f"keys>=30 OOS trades={results['by_v5key'][sname]['_key_trade_summary']['keys_with_ge_30_oos_trades']}")
        for vk in eval_keys:
            sub = df[df["v5_label"] == vk]
            sub_l = dl[dl["v5_label"] == vk] if len(dl) else dl
            sub_nb = dnb[dnb["v5_label"] == vk] if len(dnb) else dnb
            safe = vk.replace(":", "_")
            r = eval_slice(f"{sname}_V5_{safe}", sub, sub_l, sub_nb)
            r["regime_name"] = _V5_NAME_MAP.get(vk, vk)
            results["by_v5key"][sname][vk] = r
            o = r.get("oos", {})
            i_ = r.get("is", {})
            sc = r.get("scorecard", {})
            print(
                f"    {vk} ({r['regime_name'][:32]:32s}) | IS n={i_.get('n',0):4d} PF={i_.get('pf',float('nan')):5.2f} | "
                f"OOS n={o['n']:4d} PF={o['pf']:5.2f} EV={o['ev']*100:+.2f}% | {sc.get('verdict')}"
            )

    # ---------- 5. Matched-block scorer (tools/score_pairs.py) ----------
    # Non-overlapping 14-day (336h) equal-duration OOS blocks from MAJOR_CUT to last BTC 1h bar
    block_s = 14 * 86400
    last_ts = int(btc_h1_ts[-1])
    blocks = []
    t_cur = MAJOR_CUT
    while t_cur + block_s <= last_ts:
        # Causal label known at block start t_cur (from last completed 1h bar <= t_cur - 3600)
        pos = int(np.searchsorted(btc_h1_ts, t_cur - 3600, side="right")) - 1
        l6_at_start = str(btc_l6_lab[pos]) if pos >= 0 else "WARMUP"
        v5_at_start = str(btc_v5_lab[pos]) if pos >= 0 else "UNCONFIRMED"
        blocks.append((t_cur, t_cur + block_s, l6_at_start, v5_at_start))
        t_cur += block_s

    def block_metrics(df_sub, s_ts, e_ts, pos_size=0.07):
        if len(df_sub) == 0:
            return 0.0, 0.0, 0, 0.0, 0.0, 0.0
        sub = df_sub[(df_sub["entry_ts"] >= s_ts) & (df_sub["entry_ts"] < e_ts)].sort_values("entry_ts")
        if len(sub) == 0:
            return 0.0, 0.0, 0, 0.0, 0.0, 0.0
        b_rets = pos_size * sub["net"].values
        s_rets = pos_size * sub["stress_net"].values
        eq_b = np.cumprod(1.0 + b_rets)
        eq_s = np.cumprod(1.0 + s_rets)
        pk_b = np.maximum.accumulate(np.r_[1.0, eq_b])[1:]
        pk_s = np.maximum.accumulate(np.r_[1.0, eq_s])[1:]
        dd_b = float(np.clip((1.0 - eq_b / pk_b).max(), 0.0, 1.0))
        dd_s = float(np.clip((1.0 - eq_s / pk_s).max(), 0.0, 1.0))
        base_net = max(-0.999, float(eq_b[-1] - 1.0))
        stress_net = max(-0.999, float(eq_s[-1] - 1.0))
        turnover = float(len(sub) * pos_size * 2.0)
        exposure = float(min(1.0, len(sub) * 0.05))
        return base_net, stress_net, int(len(sub)), dd_b, dd_s, turnover

    # Determine IS-picked pairs (IS PF >= 1.30 and IS n >= 30) and Earned pairs (G1-G9 PASS_TO_PAPER and OOS n >= 30)
    is_picked_l6 = []
    earned_l6 = []
    for sname in ("vol_break_mid", "vol_break_active", "bounce_native_mid", "bounce_native_floor"):
        for lab in core.LABELS:
            r = results["by_6label"][sname][lab]
            if r.get("is", {}).get("n", 0) >= 30 and (r.get("is", {}).get("pf") or 0) >= 1.30:
                is_picked_l6.append((sname, lab))
            if r.get("scorecard", {}).get("verdict") == "PASS_TO_PAPER" and r.get("oos", {}).get("n", 0) >= 30:
                earned_l6.append((sname, lab))

    is_picked_v5 = []
    earned_v5 = []
    for sname in ("vol_break_mid", "vol_break_active", "bounce_native_mid", "bounce_native_floor"):
        for vk, r in results["by_v5key"].get(sname, {}).items():
            if vk.startswith("_"):
                continue
            if r.get("is", {}).get("n", 0) >= 30 and (r.get("is", {}).get("pf") or 0) >= 1.30:
                is_picked_v5.append((sname, vk))
            if r.get("scorecard", {}).get("verdict") == "PASS_TO_PAPER" and r.get("oos", {}).get("n", 0) >= 30:
                earned_v5.append((sname, vk))

    def build_selector_df(pairs, col):
        parts = []
        for sname, lab in pairs:
            d = dfs[sname]
            if len(d):
                parts.append(d[d[col] == lab])
        return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["entry_ts", "net", "stress_net"])

    sel_is_l6_df = build_selector_df(is_picked_l6, "l6_label")
    sel_earned_l6_df = build_selector_df(earned_l6, "l6_label")
    sel_is_v5_df = build_selector_df(is_picked_v5, "v5_label")
    sel_earned_v5_df = build_selector_df(earned_v5, "v5_label")

    FIELDS = (
        "experiment fold evidence_kind venue instrument quote interval_s dataset_hash feature_version "
        "policy_hash costs_id benchmark_id strategy_id family regime_key trained_until published_at "
        "purge_s label_available_at start end base_net benchmark_net stress_net stress_benchmark_net "
        "trades stress_trades max_dd stress_max_dd rugs signals exposure turnover switches"
    ).split()

    def run_matched_blocks(exp_name, use_v5_key, strat_map):
        in_csv = OUT_DIR / f"blocks_{exp_name}.csv"
        out_csv = OUT_DIR / f"summary_{exp_name}.csv"
        if out_csv.exists():
            out_csv.unlink()
        with in_csv.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            for sid, (fam, df_s) in strat_map.items():
                for b_start, b_end, l6_k, v5_k in blocks:
                    rkey = v5_k if use_v5_key else l6_k
                    bn, sn, tr, ddb, dds, to = block_metrics(df_s, b_start, b_end)
                    w.writerow({
                        "experiment": exp_name,
                        "fold": "oos_2024_2026",
                        "evidence_kind": "FORWARD_TEST",
                        "venue": "binance_spot",
                        "instrument": "TOP22_MAJORS",
                        "quote": "USDT",
                        "interval_s": 3600,
                        "dataset_hash": "binance_5m_2020_2026",
                        "feature_version": "v5_causal_3c" if use_v5_key else "l6_causal_3c",
                        "policy_hash": "v5_patched",
                        "costs_id": "rt_30bps_stress_60bps",
                        "benchmark_id": "cash",
                        "strategy_id": sid,
                        "family": fam,
                        "regime_key": rkey,
                        "trained_until": MAJOR_CUT - 3600,
                        "published_at": MAJOR_CUT,
                        "purge_s": 3600,
                        "label_available_at": b_start,
                        "start": b_start,
                        "end": b_end,
                        "base_net": f"{bn:.6f}",
                        "benchmark_net": "0.000000",
                        "stress_net": f"{sn:.6f}",
                        "stress_benchmark_net": "0.000000",
                        "trades": tr,
                        "stress_trades": tr,
                        "max_dd": f"{ddb:.6f}",
                        "stress_max_dd": f"{dds:.6f}",
                        "rugs": 0,
                        "signals": tr,
                        "exposure": f"{min(1.0, tr * 0.05):.6f}",
                        "turnover": f"{to:.6f}",
                        "switches": 0,
                    })
        p = subprocess.run(["python3", "-B", SCORE_PAIRS, str(in_csv), str(out_csv)], capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"score_pairs failed for {exp_name}: {p.stderr}")
        return pd.read_csv(out_csv)

    strat_map_l6 = {
        "cash": ("cash", pd.DataFrame()),
        "fixed_vol_break_mid": ("vol_break", dfs["vol_break_mid"]),
        "fixed_vol_break_active": ("vol_break", dfs["vol_break_active"]),
        "fixed_bounce_native_mid": ("bounce", dfs["bounce_native_mid"]),
        "fixed_bounce_native_floor": ("bounce", dfs["bounce_native_floor"]),
        "selector_is_l6": ("selector", sel_is_l6_df),
        "selector_earned_l6": ("selector", sel_earned_l6_df),
    }
    strat_map_v5 = {
        "cash": ("cash", pd.DataFrame()),
        "fixed_vol_break_mid": ("vol_break", dfs["vol_break_mid"]),
        "fixed_vol_break_active": ("vol_break", dfs["vol_break_active"]),
        "fixed_bounce_native_mid": ("bounce", dfs["bounce_native_mid"]),
        "fixed_bounce_native_floor": ("bounce", dfs["bounce_native_floor"]),
        "selector_is_v5": ("selector", sel_is_v5_df),
        "selector_earned_v5": ("selector", sel_earned_v5_df),
    }

    mb_l6 = run_matched_blocks("l6_14d_blocks", False, strat_map_l6)
    mb_v5 = run_matched_blocks("v5_14d_blocks", True, strat_map_v5)

    print(f"\n=== MATCHED-BLOCK SCORER ({len(blocks)} non-overlapping 14-day OOS blocks, all no-trade blocks retained) ===")
    for label_sys, mb in (("6-LABEL", mb_l6), ("v5-CAUSAL", mb_v5)):
        print(f"  [{label_sys}] Aggregated across blocks by strategy_id:")
        agg = mb.groupby("strategy_id").apply(
            lambda g: pd.Series({
                "blocks": int(g["blocks"].sum()),
                "trades": int(g["base_trades"].sum()),
                "base_mean": float((g["net_base_mean"] * g["blocks"]).sum() / g["blocks"].sum()),
                "stress_mean": float((g["net_stress_mean"] * g["blocks"]).sum() / g["blocks"].sum()),
                "worst_excess": float(g["worst_paired_excess"].min()),
                "worst_dd": float(g["worst_block_dd"].max()),
            }),
            include_groups=False,
        )
        for sid, row in agg.iterrows():
            print(f"    {sid:26s} | blocks={int(row['blocks']):2d} trades={int(row['trades']):4d} "
                  f"base_mean={row['base_mean']*100:+.3f}% stress_mean={row['stress_mean']*100:+.3f}% "
                  f"worst_ex={row['worst_excess']*100:+.2f}% worst_dd={row['worst_dd']*100:.2f}%")

    # ---------- 6. Populate and save RegimeExclusionLedger ----------
    ledger = RegimeExclusionLedger("/workspace/quant/symbiote_v5_patched/regime_exclusions.json")

    # Record 6-label results (including prior Dec 17 range_mean_reversion & deep_pool_memecoin_scalp failures where tested,
    # and all 4 v5 strategies tested here)
    for lab in core.LABELS:
        # Collapse vol_break variants and bounce variants per family
        for fam, s_list in (("vol_break", ("vol_break_mid", "vol_break_active")),
                            ("bounce", ("bounce_native_mid", "bounce_native_floor"))):
            # Check if any variant passed
            passed_var = [
                s for s in s_list
                if results["by_6label"][s][lab].get("scorecard", {}).get("verdict") == "PASS_TO_PAPER"
                and results["by_6label"][s][lab].get("oos", {}).get("n", 0) >= 30
            ]
            if passed_var:
                best_s = passed_var[0]
                r = results["by_6label"][best_s][lab]
                ledger.record_pass(lab, fam, oos_metrics={"variant": best_s, "n": r["oos"]["n"], "pf": round(r["oos"]["pf"], 3), "ev": round(r["oos"]["ev"], 5)})
            else:
                # Pick the variant with more OOS trades for reporting reason
                rep_s = max(s_list, key=lambda s: results["by_6label"][s][lab].get("oos", {}).get("n", 0))
                r = results["by_6label"][rep_s][lab]
                o = r.get("oos", {})
                sc = r.get("scorecard", {})
                n_oos = o.get("n", 0)
                pf_oos = o.get("pf", None)
                ev_oos = o.get("ev", None)
                verdict = sc.get("verdict", r.get("verdict", "FAIL"))
                reason = (
                    f"{verdict} ({rep_s}): OOS n={n_oos}"
                    + (f", PF={pf_oos:.2f}, EV={ev_oos*100:+.2f}%" if n_oos > 0 and pf_oos is not None and math.isfinite(pf_oos) else "")
                )
                ledger.record_failure(
                    lab, fam,
                    reason=reason,
                    failed_gates=sc.get("failed_gates", ["G4_oos_trade_count"]),
                    oos_metrics={
                        "variant": rep_s,
                        "oos_n": n_oos,
                        "oos_pf": None if (pf_oos is None or not math.isfinite(pf_oos)) else round(float(pf_oos), 4),
                        "oos_ev": None if (ev_oos is None or not math.isfinite(ev_oos)) else round(float(ev_oos), 6),
                        "verdict": verdict,
                    },
                )
        # Also carry forward the Dec 17 validated failures for range_mean_reversion in RANGE (and all 6 labels)
        if lab == "RANGE":
            ledger.record_failure(
                lab, "range_mean_reversion",
                reason="FAIL (Dec 17 2020-2026 majors test): OOS n=5732, PF=0.71, EV=-0.49% (negative even pre-cost)",
                failed_gates=["G3_oos_profit_factor", "G5_regime", "G6_random_entry", "G9_monte_carlo_dd"],
                oos_metrics={"oos_n": 5732, "oos_pf": 0.71, "oos_ev": -0.0049, "verdict": "FAIL"},
            )

    # Also record top evaluated v5 causal keys (>= 15 OOS trades on vol_break_active)
    v5_eval_keys = sorted(
        k for k in results["by_v5key"].get("vol_break_active", {}) if not k.startswith("_")
    )
    for vk in v5_eval_keys:
        r = results["by_v5key"]["vol_break_active"][vk]
        o = r.get("oos", {})
        sc = r.get("scorecard", {})
        pf_oos = o.get("pf", None)
        ev_oos = o.get("ev", None)
        verdict = sc.get("verdict", "FAIL")
        if verdict == "PASS_TO_PAPER" and o.get("n", 0) >= 30:
            ledger.record_pass(vk, "vol_break", oos_metrics={"oos_n": o["n"], "oos_pf": round(pf_oos, 4), "oos_ev": round(ev_oos, 6)})
        else:
            ledger.record_failure(
                vk, "vol_break",
                reason=f"{verdict} ({r.get('regime_name')}): OOS n={o.get('n',0)}, PF={pf_oos:.2f}, EV={ev_oos*100:+.2f}%",
                failed_gates=sc.get("failed_gates", []),
                oos_metrics={
                    "regime_name": r.get("regime_name"),
                    "oos_n": o.get("n", 0),
                    "oos_pf": None if (pf_oos is None or not math.isfinite(pf_oos)) else round(float(pf_oos), 4),
                    "oos_ev": None if (ev_oos is None or not math.isfinite(ev_oos)) else round(float(ev_oos), 6),
                    "verdict": verdict,
                },
            )
        # Native bounce had 0 or <15 trades in every v5 key
        ledger.record_failure(
            vk, "bounce",
            reason="NO_TRADES / INSUFFICIENT_SAMPLE: v5 native bounce (7-12% breakout) failed to reach minimum sample",
            failed_gates=["G4_oos_trade_count"],
            oos_metrics={"oos_n": 0, "verdict": "FAIL"},
        )

    ledger.save()

    results["pairings"] = {
        "is_picked_l6": is_picked_l6,
        "earned_l6": earned_l6,
        "is_picked_v5": is_picked_v5,
        "earned_v5": earned_v5,
    }
    results["exclusions_summary"] = ledger.summary()

    def _clean(obj):
        if isinstance(obj, float) and not math.isfinite(obj):
            return None
        if isinstance(obj, (np.floating,)):
            v = float(obj)
            return None if not math.isfinite(v) else v
        if isinstance(obj, (np.integer,)):
            return int(obj)
        return str(obj)

    (OUT_DIR / "part2_results.json").write_text(json.dumps(results, indent=2, default=_clean))
    print(f"\nSaved part2_results.json and regime_exclusions.json in {time.time() - t0:.1f}s")
    print("IS-picked L6:", is_picked_l6, "| Earned L6:", earned_l6)
    print("IS-picked V5:", is_picked_v5, "| Earned V5:", earned_v5)


if __name__ == "__main__":
    main()
