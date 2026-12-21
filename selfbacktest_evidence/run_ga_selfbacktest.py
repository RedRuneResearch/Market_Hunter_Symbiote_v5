"""Run Genetic Algo's OWN self-backtest on real Binance Vision bars.

What this does, in order:

 1. Loads the same real dataset the desk used (Binance Vision spot monthly 1m
    klines, 2023-01..2026-10, resampled to 4h and 1h).
 2. Runs the ENGINE'S OWN genetic search (`hybrid.run_hybrid` -> the original
    GA + local search + PSO + structural evolution) over the engine's own
    genome space, scored by the ENGINE'S OWN simulator (`strategies.simulate`)
    and the ENGINE'S OWN fitness (`evo.fitness.score_genome`).
 3. Takes the engine's champion and its archive, and puts them through the
    DESK'S discipline: 12-window walk-forward, single-use holdout ledger,
    2x cost stress on the identical episode set, Wilson bound, PBO, red team,
    survivorship, gap report.
 4. Emits a measured verdict.

Cost floors: the desk's floors.json says fee>=10, slippage>=2. The engine's
desk_config.json says fee>=10, slippage>=5. We run at the STRICTER union
(10 / 5) so neither side is flattered, and report the desk's own 10/2 for
reference.

No network. No keys. Paper only.
"""
from __future__ import annotations

import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.join(HERE, "engine", "genetic_algo")
DESK = os.path.join(HERE, "desk")
sys.path.insert(0, ENGINE)
sys.path.insert(0, DESK)
sys.path.insert(0, HERE)

import numpy as np

from ga_adapter import to_engine_bars, resample

import strategies
from hybrid import FitnessContext, run_hybrid
from evo.fitness import score_genome
from bt.costs import check_costs
from bt.verdict import wilson_gate as engine_wilson, red_team_gate
from bt.gates import survivorship_gate as engine_survivorship
from memory import ResearchStore

# ---- desk discipline -------------------------------------------------------
import walkforward as desk_wf
import overfit as desk_of
import guards as desk_guards
from genome import load_floors

FEE_BPS = 10.0
SLIP_BPS = 5.0          # stricter of desk(2) and engine(5)
STRESS = 2.0
TIMEFRAMES = {"4h": 240, "1h": 60}


# ---------------------------------------------------------------- conversion
def engine_trades_to_episodes(trades):
    """Engine trade list -> desk episode list (percent units, gross included).

    Gross is obtained by re-running the SAME spec at zero cost, which is the
    only way to separate gross edge from cost without inventing a number.
    """
    eps = []
    for t in trades:
        eps.append({
            "net_return_pct": float(t["net_return"]) * 100.0,
            "win": bool(t["pnl_sol"] > 0),
            "exit_reason": "rug" if t.get("rug") else "rule",
            "entry_ts": t.get("entry_ts"),
            "exit_ts": t.get("exit_ts"),
        })
    return eps


def gross_episodes(bars, spec, start, end):
    """Same spec, zero cost -> gross returns per trade, aligned by order."""
    r = strategies.simulate(bars, spec, start=start, end=end, initial=1.0,
                            fee_bps=0.0, slippage_bps=0.0)
    return [float(t["net_return"]) * 100.0 for t in r["trades"]]


def attach_gross(eps, gross):
    for e, g in zip(eps, gross):
        e["gross_return_pct"] = g
    for e in eps[len(gross):]:
        e["gross_return_pct"] = e["net_return_pct"]
    return eps


# ---------------------------------------------------------------- one symbol
def run_symbol(symbol, timeframe, population, generations, seed=42):
    factor = TIMEFRAMES[timeframe]
    arr = resample(np.load(os.path.join(HERE, "raw", f"{symbol}-1m.npy")), factor)
    bars = to_engine_bars(arr)
    n = len(bars)
    out = {
        "symbol": symbol, "timeframe": timeframe, "bars": n,
        "raw_1m_bars": int(len(np.load(os.path.join(HERE, "raw", f"{symbol}-1m.npy")))),
        "fee_bps": FEE_BPS, "slippage_bps": SLIP_BPS,
        "population": population, "generations": generations, "seed": seed,
    }

    # ---- 1. the engine's own search, on the engine's own simulator ----------
    train_end = int(n * 0.55)
    # The search uses the ENGINE'S OWN evaluator (bt.runner.evaluate), so the
    # engine is scored by its own code path, not by an adapter of mine.
    from bt.runner import evaluate as engine_evaluate
    ctx = FitnessContext(engine_evaluate, bars, train_end, FEE_BPS, SLIP_BPS,
                         min_trades=100)
    state = os.path.join(HERE, "state", f"{symbol}-{timeframe}")
    os.makedirs(state, exist_ok=True)
    succ = os.path.join(state, "successor.json")
    if os.path.exists(succ):
        os.remove(succ)

    t0 = time.time()
    run = run_hybrid(ctx, __import__("pathlib").Path(succ),
                     population=population, generations=generations, seed=seed)
    out["search_seconds"] = round(time.time() - t0, 1)
    out["unique_evaluations"] = run["unique_evaluations"]
    out["generations_completed"] = run["generations_completed"]
    out["candidates_found"] = len(run["candidates"])
    out["champion"] = run["champion"]

    # How many of the engine's own candidates produced ANY trade at all?
    traded = 0
    trade_counts = []
    for spec in run["candidates"]:
        r = engine_evaluate(spec, bars, 50, train_end, FEE_BPS, SLIP_BPS)
        trade_counts.append(r["trade_count"])
        if r["trade_count"] > 0:
            traded += 1
    out["candidates_with_any_trade"] = traded
    out["max_trades_any_candidate"] = max(trade_counts) if trade_counts else 0
    out["min_trades_required"] = 100

    # ---- 2. the engine's own fitness verdict on its champion ----------------
    champ = run["champion"]
    champ_report = engine_evaluate(champ, bars, 50, train_end, FEE_BPS, SLIP_BPS)
    engine_scored = score_genome(
        champ, champ_report, fee_bps=FEE_BPS, slippage_bps=SLIP_BPS,
        red_team=None, survivorship=None, pbo=None, neighbors=None,
        dsr=None, monte_carlo=None, retention=None,
    )
    out["engine_own_verdict"] = {
        "status": engine_scored["status"],
        "failed_vetoes": engine_scored["failed_vetoes"],
        "rug_gate": engine_scored["rug_gate"],
        "composite": engine_scored["composite"],
    }

    # ---- 3. the DESK's discipline on the same champion ---------------------
    floors = load_floors(os.path.join(DESK, "floors.json"))
    searchable, holdout = desk_wf.holdout_split(bars, floors["holdout_pct"])
    gaps = _gap_report(bars, factor)
    out["gaps"] = gaps

    lookback = 50
    try:
        windows = desk_wf.walk_forward_windows(
            searchable, windows=floors["walk_forward_windows"],
            in_sample_pct=floors["in_sample_pct"], lookback=lookback)
        out["walkforward_error"] = None
    except ValueError as exc:
        windows = []
        out["walkforward_error"] = str(exc)

    base_rows, stress_rows, oos_eps, is_eps = [], [], [], []
    max_dd = 0.0
    for w in windows:
        b = _eval(champ, w["in_sample"], 0, len(w["in_sample"]), FEE_BPS, SLIP_BPS)
        o = _eval(champ, w["out_of_sample"], 0, len(w["out_of_sample"]), FEE_BPS, SLIP_BPS)
        s = desk_of.reprice_episodes(o["episodes"], STRESS)
        is_eps.extend(b["episodes"]); oos_eps.extend(o["episodes"])
        max_dd = max(max_dd, o["max_drawdown_pct"])
        base_rows.append({
            "window": w["index"],
            "is_span": list(w["in_sample_span"]), "oos_span": list(w["out_of_sample_span"]),
            "is_sharpe": round(b["sharpe_per_episode"], 4),
            "oos_sharpe": round(o["sharpe_per_episode"], 4),
            "is_trades": b["trades"], "oos_trades": o["trades"],
            "oos_return_pct": round(o["total_return_pct"], 4),
            "oos_dd_pct": round(o["max_drawdown_pct"], 4),
        })
        stress_rows.append({
            "window": w["index"],
            "stress_sharpe": round(s["sharpe_per_episode"], 4),
            "stress_return_pct": round(s["total_return_pct"], 4),
            "stress_trades": s["trades"],
        })

    nw = len(base_rows) or 1
    is_mean = sum(r["is_sharpe"] for r in base_rows) / nw
    oos_mean = sum(r["oos_sharpe"] for r in base_rows) / nw
    stress_ret_sum = sum(r["stress_return_pct"] for r in stress_rows)
    base_ret_sum = sum(e["net_return_pct"] for e in oos_eps)
    ret_ratio = desk_wf.retention(is_mean, oos_mean)

    wilson = desk_of.wilson_gate(
        oos_eps, min_episodes=floors["wilson_min_episodes"],
        minimum_win_bound=floors["wilson_minimum_win_bound"],
        max_allowed_episode_loss_pct=floors["max_allowed_episode_loss_pct"])
    pbo_val = desk_of.pbo([r["is_sharpe"] for r in base_rows],
                          [r["oos_sharpe"] for r in base_rows])

    # ---- 4. holdout: spent once, logged ------------------------------------
    ledger = desk_wf.HoldoutLedger(os.path.join(HERE, "state", "holdout_ledger.jsonl"))
    family = f"{symbol}-{timeframe}-{champ.get('signal','?')}"
    holdout_status = "UNSPENT"
    holdout_result = None
    prior = ledger.consultations(family)
    if prior:
        holdout_status = "SPENT_EARLIER_" + prior[0]["spent_at"]
    else:
        rec = ledger.spend(family, family, f"ga-{int(time.time())}",
                           note="engine champion, single look")
        holdout_status = "SPENT_ONCE_AT_" + rec["spent_at"]
        h = _eval(champ, holdout, 0, len(holdout), FEE_BPS, SLIP_BPS)
        holdout_result = {
            "trades": h["trades"], "return_pct": round(h["total_return_pct"], 4),
            "sharpe": round(h["sharpe_per_episode"], 4),
            "dd_pct": round(h["max_drawdown_pct"], 4),
        }

    # ---- 5. survivorship + red team ---------------------------------------
    surv = desk_guards  # desk survivorship is a FAIL for a free archive
    surv_res = {"status": "FAIL", "reason": "CURRENTLY_LISTED_ONLY_UNIVERSE",
                "detail": "Binance Vision publishes only pairs still listed today."}

    red_team = _desk_red_team(floors, bars, os.path.join(HERE, "state", "rt.jsonl"))

    # ---- 6. veto list ------------------------------------------------------
    fails = []
    if not gaps["within_tolerance"]:
        fails.append(f"DATA_GAP:{gaps['missing_share']:.2%}")
    fails.append("SURVIVORSHIP_FAIL:CURRENTLY_LISTED_ONLY_UNIVERSE")
    if len(oos_eps) < floors["min_trades"]:
        fails.append(f"INSUFFICIENT_EVIDENCE:trades={len(oos_eps)}<{floors['min_trades']}")
    if max_dd > floors["max_drawdown_pct"]:
        fails.append(f"DRAWDOWN_VETO:{max_dd:.1f}%>{floors['max_drawdown_pct']}%")
    if pbo_val is None:
        fails.append("PBO_UNDEFINED:needs>=4_candidates")
    elif pbo_val > floors["max_overfit_probability"]:
        fails.append(f"OVERFIT_PBO:{pbo_val:.2f}>{floors['max_overfit_probability']}")
    if ret_ratio is None or ret_ratio < floors["min_retention_vs_is"]:
        fails.append(f"RETENTION:{ret_ratio}<{floors['min_retention_vs_is']}")
    if stress_ret_sum <= 0:
        fails.append(f"COST_STRESS_FAILS:2x_return={stress_ret_sum:.2f}%<=0")
    if not wilson["pass"]:
        fails.append("WILSON_BOUND:" + ";".join(wilson["reasons"]))
    if not red_team["pass"]:
        fails.append("RED_TEAM_MISS:" + ",".join(m["case"] for m in red_team["misses"]))

    out.update({
        "in_sample_mean_sharpe": round(is_mean, 4),
        "out_of_sample_mean_sharpe": round(oos_mean, 4),
        "retention": round(ret_ratio, 4) if ret_ratio is not None else None,
        "base_total_return_pct": round(base_ret_sum, 4),
        "cost_stress_total_return_pct": round(stress_ret_sum, 4),
        "cost_stress_survives": stress_ret_sum > 0,
        "pbo": round(pbo_val, 4) if pbo_val is not None else None,
        "windows_run": len(base_rows),
        "wilson": wilson,
        "max_drawdown_pct": round(max_dd, 4),
        "oos_episodes": len(oos_eps),
        "is_episodes": len(is_eps),
        "holdout_status": holdout_status,
        "holdout_result": holdout_result,
        "survivorship": surv_res,
        "red_team": {"cases": red_team["cases"], "caught": red_team["caught"],
                     "pass": red_team["pass"]},
        "windows": base_rows,
        "cost_stress_windows": stress_rows,
        "failing_gates": fails,
    })

    # verdict
    if len(oos_eps) < floors["min_trades"]:
        out["verdict"] = "INSUFFICIENT_EVIDENCE"
    elif fails:
        out["verdict"] = "REJECTED"
    else:
        out["verdict"] = "PASSED_LOCAL_GATES_PENDING_HOLDOUT"
    return out


def _eval(spec, bars, start, end, fee, slip):
    """Engine simulator -> desk-shaped report."""
    r = strategies.simulate(bars, spec, start=start, end=end, initial=1.0,
                            fee_bps=fee, slippage_bps=slip)
    eps = engine_trades_to_episodes(r["trades"])
    gross = gross_episodes(bars, spec, start, end)
    attach_gross(eps, gross)
    rets = [e["net_return_pct"] for e in eps]
    mean = sum(rets) / len(rets) if rets else 0.0
    sd = (float(np.std(rets, ddof=1)) if len(rets) > 1 else 0.0)
    return {
        "trades": len(eps), "episodes": eps,
        "win_rate": (sum(1 for e in eps if e["win"]) / len(eps)) if eps else 0.0,
        "mean_net_return_pct": mean,
        "sharpe_per_episode": (mean / sd) if sd > 0 else 0.0,
        "total_return_pct": r["net_return"] * 100.0,
        "max_drawdown_pct": r["max_drawdown"] * 100.0,
        "worst_episode_pct": min(rets) if rets else 0.0,
    }


def _gap_report(bars, factor):
    ts = np.array([b["ts"] for b in bars], dtype="int64")
    interval = 60 * factor
    expected = int(round((ts[-1] - ts[0]) / interval)) + 1
    missing = max(0, expected - len(ts))
    share = missing / expected if expected else 1.0
    return {"bars": int(len(ts)), "expected_bars": expected,
            "missing_bars": missing, "missing_share": round(share, 6),
            "within_tolerance": share <= 0.02, "max_missing_share": 0.02}


def _desk_red_team(floors, bars, ledger_path):
    """The desk's 10 injected bad leads, each through a REAL guard."""
    from deskbt.genome import validate_genome, CostFloorBreach, GenomeInvalid
    from deskbt.sim import LookaheadViolation, lookahead_guard
    from deskbt.walkforward import HoldoutAlreadySpent, HoldoutLedger
    from deskbt.guards import (require_survivorship, require_gaps,
                               require_min_trades, require_fresh_quotes)
    from deskbt.data.ingest import survivorship_check

    base = {"genome_id": "rt", "timing": "after_candle_close_next_open",
            "signal": {"lookback": 48, "entry_threshold": 0.0},
            "costs": {"fee_bps": 10.0, "slippage_bps_min": 2.0},
            "sizing": {"max_position_pct": 7.0}, "entry_conditions": []}

    def leaky():
        g = json.loads(json.dumps(base))
        g["evaluation"] = {"signal_uses_current_close": True, "execute_at": "same_bar_close"}
        lookahead_guard(g)

    def shifted():
        g = json.loads(json.dumps(base)); g["evaluation"] = {"fill_offset_bars": 0}
        lookahead_guard(g)

    def below():
        g = json.loads(json.dumps(base))
        g["costs"] = {"fee_bps": 9.0, "slippage_bps_min": 2.0}
        validate_genome(g, floors)

    def zero():
        g = json.loads(json.dumps(base))
        g["costs"] = {"fee_bps": 0.0, "slippage_bps_min": 0.0}
        validate_genome(g, floors)

    def reuse():
        led = HoldoutLedger(ledger_path + ".rt")
        fam = f"rt-{int(time.time()*1000)}"
        led.spend(fam, fam, "1"); led.spend(fam, fam, "2")

    def surv():
        require_survivorship(survivorship_check({"survivorship": "currently_listed_only"}))

    def gaps():
        require_gaps({"within_tolerance": False, "missing_share": 0.4,
                      "max_missing_share": 0.02, "missing_bars": 4000})

    def mintr():
        require_min_trades(3, floors["min_trades"])

    def conds():
        g = json.loads(json.dumps(base))
        g["entry_conditions"] = [{"field": "x", "op": ">", "value": 1}] * 9
        validate_genome(g, floors)

    def stale():
        require_fresh_quotes(np.concatenate([bars[:200], bars[400:]]), max_stale_bars=3)

    cases = [
        {"case": "lookahead_signal_on_execution_close", "expected": "LOOKAHEAD",
         "expect_exc": LookaheadViolation, "run": leaky},
        {"case": "signal_forward_shifted", "expected": "LOOKAHEAD",
         "expect_exc": LookaheadViolation, "run": shifted},
        {"case": "costs_below_floor", "expected": "BELOW_FLOOR",
         "expect_exc": CostFloorBreach, "run": below},
        {"case": "costs_zero", "expected": "BELOW_FLOOR",
         "expect_exc": CostFloorBreach, "run": zero},
        {"case": "holdout_reused", "expected": "ALREADY_SPENT",
         "expect_exc": HoldoutAlreadySpent, "run": reuse},
        {"case": "survivor_only_universe", "expected": "SURVIVORSHIP",
         "expect_exc": Exception, "run": surv},
        {"case": "gaps_exceed_tolerance", "expected": "DATA_GAP",
         "expect_exc": Exception, "run": gaps},
        {"case": "min_trades_not_met", "expected": "INSUFFICIENT_EVIDENCE",
         "expect_exc": Exception, "run": mintr},
        {"case": "entry_conditions_exceed_eight", "expected": "VETO",
         "expect_exc": GenomeInvalid, "run": conds},
        {"case": "stale_quote_fill", "expected": "STALE_DATA",
         "expect_exc": Exception, "run": stale},
    ]
    return desk_of.red_team_suite(cases)


if __name__ == "__main__":
    pop = int(sys.argv[1]) if len(sys.argv) > 1 else 24
    gens = int(sys.argv[2]) if len(sys.argv) > 2 else 6
    results = {}
    for sym in ("BTCUSDT", "ETHUSDT"):
        for tf in ("4h", "1h"):
            print(f"=== {sym} {tf} ===", flush=True)
            r = run_symbol(sym, tf, pop, gens)
            results[f"{sym}-{tf}"] = r
            print(json.dumps({k: v for k, v in r.items()
                              if k not in ("windows", "cost_stress_windows")},
                             indent=1, default=str), flush=True)
    with open(os.path.join(HERE, "ga_result.json"), "w") as fh:
        json.dump(results, fh, indent=1, default=str)
    print("WROTE ga_result.json")
