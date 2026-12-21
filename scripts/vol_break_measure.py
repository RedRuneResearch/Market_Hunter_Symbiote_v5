"""Decisive measurement: does `vol_break` actually trade, and does it survive?

The full GA search (`hybrid.run_hybrid`) is too slow for a bounded run: it
evaluates a population x generations x (GA + PSO + local search) grid, and each
evaluation is an O(n^2) Python simulation. That is a real limitation and it is
reported as such.

This script answers the question the owner actually asked — "does the new
family produce trades on the same Binance Vision data?" — without pretending
the search ran. It:

  1. samples the `vol_break` genome space directly (a census, not a search),
  2. scores every sample through the ENGINE'S OWN evaluator
     (`bt.runner.evaluate` -> `strategies.simulate` -> `evo.fitness.score_genome`),
  3. runs the walk-forward + cost-stress + Wilson + survivorship gate stack on
     the best sample,
  4. reports the number honestly, including if it is bad.

A census is weaker evidence than a search: it shows the space CAN enter the
market, not that the optimiser finds the best point in it. That distinction is
stated in the output and in the report.

Usage:
    python scripts/vol_break_measure.py --symbols BTCUSDT,ETHUSDT --samples 40
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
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
from strategies import required_params  # noqa: E402

FEE_BPS = 10.0
SLIP_BPS = 5.0
STRESS = 2.0
ASOF_MONTH = "2026-10"
INT_FIELDS = {"signal.lookback", "signal.range_bars", "signal.trend_bars", "filter.bars"}


def load_bars(path):
    rows = []
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def sample_vol_break(rng):
    """One genome from the vol_break space, with every gene inside its bounds."""
    spec = {"signal": "vol_break", "filter": "none", "sizing": "fixed", "exit": "fixed"}
    params = {}
    for name, (lo, hi) in required_params(spec).items():
        if name in INT_FIELDS:
            params[name] = rng.randint(int(round(lo)), int(round(hi)))
        else:
            params[name] = rng.uniform(lo, hi)
    spec["params"] = params
    strategies.validate(spec)
    return spec


def daily_episodes(bars, start, end, curve):
    out, cur, last = [], None, 1.0
    for b, eq in zip(bars[start:end], curve):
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


def measure_symbol(symbol, bars, samples, seed, universe_meta, universe_evidence):
    n = len(bars)
    train_end = int(n * 0.55)
    rng = random.Random(seed)

    census = []
    for _ in range(samples):
        spec = sample_vol_break(rng)
        r = engine_evaluate(spec, bars, 50, train_end, FEE_BPS, SLIP_BPS)
        census.append({
            "spec": spec,
            "trades": r["trade_count"],
            "net_return": r["net_return"],
            "max_drawdown": r["max_drawdown"],
            "win_rate": r["win_rate"],
        })

    traded = [c for c in census if c["trades"] > 0]
    out = {
        "symbol": symbol,
        "bars": n,
        "train_bars": train_end - 50,
        "samples": samples,
        "seed": seed,
        "fee_bps": FEE_BPS,
        "slippage_bps": SLIP_BPS,
        "census": {
            "with_any_trade": len(traded),
            "of": samples,
            "max_trades": max(c["trades"] for c in census),
            "median_trades": statistics.median(c["trades"] for c in census),
            "median_return": round(statistics.median(c["net_return"] for c in census), 6),
            "best_return": round(max(c["net_return"] for c in census), 6),
            "worst_return": round(min(c["net_return"] for c in census), 6),
        },
    }

    if not traded:
        out["verdict"] = "NO_TRADES"
        out["note"] = "vol_break produced no entry on this symbol"
        return out

    # Pick the best by the engine's own composite, not by raw return.
    best = None
    for c in traded:
        r = engine_evaluate(c["spec"], bars, 50, train_end, FEE_BPS, SLIP_BPS)
        s = score_genome(
            c["spec"], r, fee_bps=FEE_BPS, slippage_bps=SLIP_BPS,
            red_team=None, survivorship=None, pbo=None, neighbors=None,
            dsr=None, monte_carlo=None, retention=None,
        )
        c["engine_status"] = s["status"]
        c["engine_failed"] = s["failed_vetoes"]
        c["composite"] = s["composite"]
        if best is None or (s["composite"] or 0) > (best["composite"] or 0):
            best = c

    out["champion"] = {
        "spec": best["spec"],
        "trades": best["trades"],
        "net_return": round(best["net_return"], 6),
        "max_drawdown": round(best["max_drawdown"], 6),
        "win_rate": round(best["win_rate"], 6),
        "engine_status": best["engine_status"],
        "engine_failed_vetoes": best["engine_failed"],
        "composite": best["composite"],
    }

    # ---- walk-forward on the champion -------------------------------------
    spec = best["spec"]
    windows, oos_eps, max_dd = 12, [], 0.0
    rows, stress_rows = [], []
    span = train_end - 50
    wlen = span // windows
    for w in range(windows):
        s = 50 + w * wlen
        e = s + wlen if w < windows - 1 else train_end
        if e - s < 100:
            continue
        b = engine_evaluate(spec, bars, s, e, FEE_BPS, SLIP_BPS)
        os_, oe = e, min(e + wlen, n)
        if oe - os_ < 100:
            continue
        o = engine_evaluate(spec, bars, os_, oe, FEE_BPS, SLIP_BPS)
        oos_eps.extend(daily_episodes(bars, os_, oe, o["equity_curve"]))
        max_dd = max(max_dd, o["max_drawdown"])
        rows.append({
            "window": w,
            "is_trades": b["trade_count"],
            "oos_trades": o["trade_count"],
            "is_return": round(b["net_return"], 6),
            "oos_return": round(o["net_return"], 6),
            "oos_dd": round(o["max_drawdown"], 6),
        })
        sf, ss = check_costs(FEE_BPS * STRESS, SLIP_BPS * STRESS)
        st = engine_evaluate(spec, bars, os_, oe, sf, ss)
        stress_rows.append({
            "window": w,
            "stress_trades": st["trade_count"],
            "stress_return": round(st["net_return"], 6),
        })

    oos_trades = sum(r["oos_trades"] for r in rows)
    base_ret = sum(r["oos_return"] for r in rows)
    stress_ret = sum(r["stress_return"] for r in stress_rows)
    wilson = wilson_gate(oos_eps, min_days=20, min_bound=0.5, max_loss=0.04)
    surv = survivorship_gate(universe_meta, universe_evidence)

    fails = []
    if oos_trades < 100:
        fails.append("INSUFFICIENT_EVIDENCE:trades=%d<100" % oos_trades)
    if max_dd > 0.25:
        fails.append("DRAWDOWN_VETO:%.2f%%>25%%" % (max_dd * 100))
    if base_ret <= 0:
        fails.append("NON_POSITIVE_RETURN:%.6f" % base_ret)
    if stress_ret <= 0:
        fails.append("COST_STRESS_FAILS:2x=%.6f" % stress_ret)
    if wilson["status"] != "PASS":
        fails.append("WILSON:" + wilson.get("reason", "bound not met"))
    if surv["status"] != "PASS":
        fails.append("SURVIVORSHIP:" + surv.get("reason", "not proven"))

    out.update({
        "windows_run": len(rows),
        "oos_trades": oos_trades,
        "is_trades": sum(r["is_trades"] for r in rows),
        "oos_days": len(oos_eps),
        "max_drawdown": round(max_dd, 6),
        "base_total_return": round(base_ret, 6),
        "stress_total_return": round(stress_ret, 6),
        "cost_stress_survives": stress_ret > 0,
        "wilson": wilson,
        "survivorship": surv,
        "failing_gates": fails,
        "windows": rows,
        "cost_stress_windows": stress_rows,
    })
    if oos_trades < 100:
        out["verdict"] = "INSUFFICIENT_EVIDENCE"
    elif fails:
        out["verdict"] = "REJECTED"
    else:
        out["verdict"] = "PASSED_LOCAL_GATES_PENDING_HOLDOUT"
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT")
    ap.add_argument("--samples", type=int, default=40)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--max-bars", type=int, default=20000)
    ap.add_argument("--out", default=str(ROOT / "selfbacktest_evidence" / "vol_break_result.json"))
    args = ap.parse_args(argv)

    table = load_table(ROOT / "data/universe/listing_table.json")
    intervals = build_intervals(table, ASOF_MONTH)
    ts = month_start_ts("2024-01")
    snap = snapshot_asof(intervals, ts, "binance_vision_monthly_klines_1h")
    covered = {s for s in snap.members if (ROOT / "data/bars" / ("%s.jsonl" % s)).exists()}
    snap = restrict_snapshot(snap, covered)
    meta = survivorship_meta(snap, inception_rule="first_monthly_archive_file")
    gate = survivorship_gate(meta, [{"token": s, "ts": ts, "c": 1.0} for s in snap.members])
    universe_evidence = [{"token": s, "ts": ts, "c": 1.0} for s in snap.members]
    print("universe as-of 2024-01: %d members, %d delisted -> gate %s"
          % (len(snap.members), len(snap.delisted_members), gate["status"]), flush=True)
    if gate["status"] != "PASS":
        print("REFUSING: survivorship not proven", gate, flush=True)
        return 2

    results = {
        "method": "census of the vol_break genome space, scored by the engine's own evaluator",
        "caveat": "a census shows the space CAN trade; it is not a GA search and does not "
                  "claim the optimiser finds the best point in it",
        "universe": {"asof": "2024-01", "members": len(snap.members),
                     "delisted": len(snap.delisted_members), "gate": gate},
        "symbols": {},
    }
    for sym in [s.strip() for s in args.symbols.split(",") if s.strip()]:
        p = ROOT / "data/bars" / ("%s.jsonl" % sym)
        if not p.exists():
            print("SKIP %s: no bars" % sym, flush=True)
            continue
        bars = load_bars(p)
        if args.max_bars and len(bars) > args.max_bars:
            bars = bars[-args.max_bars:]
        print("=== %s (%d bars) ===" % (sym, len(bars)), flush=True)
        r = measure_symbol(sym, bars, args.samples, args.seed, meta, universe_evidence)
        results["symbols"][sym] = r
        print(json.dumps({k: v for k, v in r.items()
                          if k not in ("windows", "cost_stress_windows", "census")},
                         indent=1, default=str), flush=True)
        print("census:", json.dumps(r["census"]), flush=True)

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(results, indent=1, default=str))
    print("WROTE %s" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
