"""Self-backtest v2: the engine's own search, on real bars, with the new family.

What changed from v1
--------------------
1. **Survivorship is measured, not asserted.** v1 hard-coded
   ``SURVIVORSHIP_FAIL: CURRENTLY_LISTED_ONLY_UNIVERSE``. That was wrong: the
   archive does contain delisted pairs. v2 builds a point-in-time universe from
   the archive's own listing intervals and runs the real gate on it.
2. **The genome space can enter the market.** v1's only OHLCV-expressible
   family (`bounce`) demanded a fixed 3% trend and 7% breakout, which on
   BTCUSDT 1h (median 3-bar range ~1.3%) is unreachable. v2 adds `vol_break`,
   whose thresholds are multiples of realised sigma.

What did NOT change
-------------------
The engine's own code path. The search is `hybrid.run_hybrid` (GA + local
search + PSO + structural evolution), scored by `bt.runner.evaluate` ->
`strategies.simulate` -> `evo.fitness.score_genome`. No private simulator.

Costs: fee 10 bps, slippage 5 bps (the stricter union of desk 10/2 and engine
10/5), 2x stress. Paper only. No network at run time.

Usage:
    python scripts/selfbacktest_v2.py --symbols BTCUSDT,ETHUSDT \
        --population 24 --generations 6 --seed 42
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import strategies  # noqa: E402
from bt.runner import evaluate as engine_evaluate  # noqa: E402
from bt.costs import check_costs  # noqa: E402
from bt.verdict import wilson_gate, survivorship_gate  # noqa: E402
from evo.fitness import score_genome  # noqa: E402
from evo.universe import (  # noqa: E402
    build_intervals,
    load_table,
    month_start_ts,
    restrict_snapshot,
    snapshot_asof,
    survivorship_meta,
)
from hybrid import FitnessContext, run_hybrid  # noqa: E402

FEE_BPS = 10.0
SLIP_BPS = 5.0
STRESS = 2.0
ASOF_MONTH = "2026-10"


def load_bars(path):
    rows = []
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def episodes_from_trades(trades):
    return [
        {
            "day": int(t["exit_ts"] // 86400),
            "net_return": float(t["net_return"]),
            "win": bool(t["pnl_sol"] > 0),
        }
        for t in trades
    ]


def daily_episodes(bars, start, end, equity_curve):
    """One portfolio observation per calendar day, from the equity curve."""
    out, cur, last = [], None, 1.0
    for b, eq in zip(bars[start:end], equity_curve):
        day = int(b["ts"] // 86400)
        if cur is not None and cur != day:
            out.append({"day": cur, "net_return": last - 1.0})
            last = eq
        if cur != day:
            cur = day
        last = eq
    if cur is not None:
        out.append({"day": cur, "net_return": last - 1.0})
    return out


def run_symbol(symbol, bars, population, generations, seed, universe_meta):
    n = len(bars)
    train_end = int(n * 0.55)
    out = {
        "symbol": symbol,
        "bars": n,
        "fee_bps": FEE_BPS,
        "slippage_bps": SLIP_BPS,
        "population": population,
        "generations": generations,
        "seed": seed,
    }

    # ---- 1. the engine's own search, on the engine's own evaluator ----------
    ctx = FitnessContext(engine_evaluate, bars, train_end, FEE_BPS, SLIP_BPS, min_trades=100)
    state = ROOT / "state" / "selfbacktest_v2" / symbol
    state.mkdir(parents=True, exist_ok=True)
    succ = state / "successor.json"
    if succ.exists():
        succ.unlink()

    t0 = time.time()
    run = run_hybrid(ctx, succ, population=population, generations=generations, seed=seed)
    out["search_seconds"] = round(time.time() - t0, 1)
    out["unique_evaluations"] = run["unique_evaluations"]
    out["generations_completed"] = run["generations_completed"]
    out["candidates_found"] = len(run["candidates"])
    out["champion"] = run["champion"]

    # ---- 2. did the search actually enter the market? ----------------------
    counts, by_family = [], {}
    for spec in run["candidates"]:
        r = engine_evaluate(spec, bars, 50, train_end, FEE_BPS, SLIP_BPS)
        counts.append(r["trade_count"])
        fam = spec["signal"]
        by_family.setdefault(fam, []).append(r["trade_count"])
    out["candidates_with_any_trade"] = sum(1 for c in counts if c > 0)
    out["max_trades_any_candidate"] = max(counts) if counts else 0
    out["trades_by_family"] = {
        k: {"n": len(v), "max": max(v), "median": statistics.median(v)}
        for k, v in sorted(by_family.items())
    }

    # ---- 3. the engine's own fitness verdict on its champion ---------------
    champ = run["champion"]
    champ_report = engine_evaluate(champ, bars, 50, train_end, FEE_BPS, SLIP_BPS)
    scored = score_genome(
        champ, champ_report, fee_bps=FEE_BPS, slippage_bps=SLIP_BPS,
        red_team=None, survivorship=None, pbo=None, neighbors=None,
        dsr=None, monte_carlo=None, retention=None,
    )
    out["engine_own_verdict"] = {
        "status": scored["status"],
        "failed_vetoes": scored["failed_vetoes"],
        "rug_gate": scored["rug_gate"],
        "composite": scored["composite"],
    }

    # ---- 4. walk-forward on the champion -----------------------------------
    windows = 12
    oos_eps, is_eps = [], []
    max_dd = 0.0
    base_rows, stress_rows = [], []
    span = train_end - 50
    wlen = span // windows
    for w in range(windows):
        s = 50 + w * wlen
        e = s + wlen if w < windows - 1 else train_end
        if e - s < 200:
            continue
        b = engine_evaluate(champ, bars, s, e, FEE_BPS, SLIP_BPS)
        is_eps.extend(daily_episodes(bars, s, e, b["equity_curve"]))
        # Out-of-sample: the next window, if there is one.
        os_, oe = e, min(e + wlen, n)
        if oe - os_ < 200:
            continue
        o = engine_evaluate(champ, bars, os_, oe, FEE_BPS, SLIP_BPS)
        oos_eps.extend(daily_episodes(bars, os_, oe, o["equity_curve"]))
        max_dd = max(max_dd, o["max_drawdown"])
        base_rows.append({
            "window": w,
            "is_trades": b["trade_count"],
            "oos_trades": o["trade_count"],
            "is_return": round(b["net_return"], 6),
            "oos_return": round(o["net_return"], 6),
            "oos_dd": round(o["max_drawdown"], 6),
        })
        # 2x cost stress on the identical window.
        s_fee, s_slip = check_costs(FEE_BPS * STRESS, SLIP_BPS * STRESS)
        st = engine_evaluate(champ, bars, os_, oe, s_fee, s_slip)
        stress_rows.append({
            "window": w,
            "stress_trades": st["trade_count"],
            "stress_return": round(st["net_return"], 6),
        })

    out["windows_run"] = len(base_rows)
    out["is_days"] = len(is_eps)
    out["oos_days"] = len(oos_eps)
    out["oos_trades"] = sum(r["oos_trades"] for r in base_rows)
    out["is_trades"] = sum(r["is_trades"] for r in base_rows)
    out["max_drawdown"] = round(max_dd, 6)
    out["base_total_return"] = round(sum(r["oos_return"] for r in base_rows), 6)
    out["stress_total_return"] = round(sum(r["stress_return"] for r in stress_rows), 6)
    out["cost_stress_survives"] = out["stress_total_return"] > 0
    out["windows"] = base_rows
    out["cost_stress_windows"] = stress_rows

    # ---- 5. the veto set ---------------------------------------------------
    wilson = wilson_gate(oos_eps, min_days=20, min_bound=0.5, max_loss=0.04)
    out["wilson"] = wilson

    surv = survivorship_gate(universe_meta, [{"token": symbol, "ts": 0, "c": 1.0}])
    out["survivorship"] = surv

    fails = []
    if out["oos_trades"] < 100:
        fails.append("INSUFFICIENT_EVIDENCE:trades=%d<100" % out["oos_trades"])
    if max_dd > 0.25:
        fails.append("DRAWDOWN_VETO:%.2f%%>25%%" % (max_dd * 100))
    if out["base_total_return"] <= 0:
        fails.append("NON_POSITIVE_RETURN:%.4f" % out["base_total_return"])
    if not out["cost_stress_survives"]:
        fails.append("COST_STRESS_FAILS:2x=%.4f" % out["stress_total_return"])
    if wilson["status"] != "PASS":
        fails.append("WILSON:" + wilson.get("reason", "bound not met"))
    if surv["status"] != "PASS":
        fails.append("SURVIVORSHIP:" + surv.get("reason", "not proven"))
    out["failing_gates"] = fails

    if out["oos_trades"] < 100:
        out["verdict"] = "INSUFFICIENT_EVIDENCE"
    elif fails:
        out["verdict"] = "REJECTED"
    else:
        out["verdict"] = "PASSED_LOCAL_GATES_PENDING_HOLDOUT"
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT")
    ap.add_argument("--population", type=int, default=24)
    ap.add_argument("--generations", type=int, default=6)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default=str(ROOT / "selfbacktest_evidence" / "v2_result.json"))
    ap.add_argument("--max-bars", type=int, default=15000,
                    help="use the most recent N bars (the simulator is O(n^2) "
                         "because it slices history per bar; 15k keeps a run "
                         "inside the sandbox budget)")
    args = ap.parse_args(argv)

    # Build the point-in-time universe once, and prove it before using it.
    table = load_table(ROOT / "data/universe/listing_table.json")
    intervals = build_intervals(table, ASOF_MONTH)
    ts = month_start_ts("2024-01")
    snap = snapshot_asof(intervals, ts, "binance_vision_monthly_klines_1h")
    covered = {s for s in snap.members if (ROOT / "data/bars" / ("%s.jsonl" % s)).exists()}
    snap = restrict_snapshot(snap, covered)
    meta = survivorship_meta(snap, inception_rule="first_monthly_archive_file")
    evidence = [{"token": s, "ts": ts, "c": 1.0} for s in snap.members]
    gate = survivorship_gate(meta, evidence)
    print("universe as-of 2024-01: %d members, %d delisted -> gate %s"
          % (len(snap.members), len(snap.delisted_members), gate["status"]), flush=True)
    if gate["status"] != "PASS":
        print("REFUSING TO RUN: survivorship not proven", gate, flush=True)
        return 2

    results = {"universe": {"asof": "2024-01", "members": len(snap.members),
                            "delisted": len(snap.delisted_members), "gate": gate},
               "symbols": {}}
    for sym in [s.strip() for s in args.symbols.split(",") if s.strip()]:
        p = ROOT / "data/bars" / ("%s.jsonl" % sym)
        if not p.exists():
            print("SKIP %s: no bars" % sym, flush=True)
            continue
        bars = load_bars(p)
        if args.max_bars and len(bars) > args.max_bars:
            bars = bars[-args.max_bars:]
        print("=== %s (%d bars) ===" % (sym, len(bars)), flush=True)
        r = run_symbol(sym, bars, args.population, args.generations, args.seed, meta)
        results["symbols"][sym] = r
        print(json.dumps({k: v for k, v in r.items()
                          if k not in ("windows", "cost_stress_windows", "champion")},
                         indent=1, default=str), flush=True)

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(results, indent=1, default=str))
    print("WROTE %s" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
