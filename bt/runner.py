"""Local research simulator adapter, with a report contract for Teamily bt/.

This is NOT Teamily's unretrieved bt package. It uses supplied strategies.simulate.
Replace via a trusted evaluator in engine.Engine without changing packet shape.

Defect (a) repair: the cost floor is enforced HERE, at the boundary, before the
simulator is called. A genome cannot reach a score at zero cost.
"""
from __future__ import annotations

from math import isfinite

from strategies import simulate, validate
from security.loader import validate_market_evidence
from bt.verdict import validate_report
from bt.costs import check_costs


def evaluate(spec, bars, start, end, fee_bps, slippage_bps):
    validate(spec)
    validate_market_evidence(bars)
    if start < 50 or not start < end <= len(bars):
        raise ValueError("Invalid backtest window")
    # Floor first: refuse the assumption before spending compute on it.
    fee_bps, slippage_bps = check_costs(fee_bps, slippage_bps)
    r = simulate(
        bars, spec, start=start, end=end, initial=1.0, fee_bps=fee_bps, slippage_bps=slippage_bps
    )
    # One portfolio equity-change observation per calendar day. Use the
    # simulator's marked-to-market equity curve, not compounded trade ROI.
    episodes = []
    start_equity = 1.0
    cur_day = None
    last_equity = start_equity
    for b, equity in zip(bars[start:end], r["equity_curve"]):
        day = int(b["ts"] // 86400)
        if cur_day is not None and cur_day != day:
            episodes.append({"day": cur_day, "net_return": last_equity / start_equity - 1})
            start_equity = last_equity
        if cur_day != day:
            cur_day = day
        last_equity = equity
    if cur_day is not None:
        episodes.append({"day": cur_day, "net_return": last_equity / start_equity - 1})
    out = {
        **r,
        "episodes": episodes,
        "bars_evaluated": end - start,
        "source": "LOCAL_SUPPLIED_SIMULATOR",
        "fee_bps": fee_bps,
        "slippage_bps": slippage_bps,
    }
    return validate_report(out)
