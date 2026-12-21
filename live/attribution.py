"""Outcome attribution: trace a trade's result to a cause, not an average.

Every outcome is attributed to the strategy version, the regime, and the cost
assumption that produced it. A loss is then traceable: was it the strategy, the
regime, or the cost model? Averaging hides that; attribution does not.

The attribution feeds the next generation in two concrete ways:

  * a strategy version whose live outcomes are worse than its backtest is
    flagged, and its parameters become a candidate for adjustment;
  * a regime in which a strategy loses is recorded in the environment memory,
    so the next generation does not propose that strategy for that regime.
"""
from __future__ import annotations

import math
from statistics import mean, stdev

from market_regime_adaptation import wilson_lower_bound


def attribute(trades):
    """Attribute a list of trades. Returns per-strategy and per-regime views."""
    by_strategy = {}
    by_regime = {}
    for t in trades:
        by_strategy.setdefault(t["strategy_id"], []).append(t)
        by_regime.setdefault(t["regime_id"], []).append(t)

    def _stats(rows):
        returns = [float(r["net_return"]) for r in rows]
        wins = sum(1 for r in returns if r > 0)
        n = len(returns)
        return {
            "episodes": n,
            "wins": wins,
            "win_rate": (wins / n) if n else 0.0,
            "mean_net_return": mean(returns) if returns else 0.0,
            "worst_net_return": min(returns) if returns else 0.0,
            "total_net_return": sum(returns),
            "wilson_lower_95": wilson_lower_bound(wins, n) if n else 0.0,
            "stdev": stdev(returns) if n > 1 else 0.0,
        }

    return {
        "by_strategy": {k: _stats(v) for k, v in by_strategy.items()},
        "by_regime": {k: _stats(v) for k, v in by_regime.items()},
        "by_strategy_regime": {
            "%s@%s" % (sid, rid): _stats(
                [t for t in trades if t["strategy_id"] == sid and t["regime_id"] == rid]
            )
            for sid in by_strategy
            for rid in by_regime
            if any(t["strategy_id"] == sid and t["regime_id"] == rid for t in trades)
        },
        "total_trades": len(trades),
    }


def compare_to_backtest(attribution, backtest_by_strategy):
    """Flag strategies whose live outcomes diverge from their backtest.

    A strategy that backtested well and is losing live is the most valuable
    signal the engine gets: it is the case where the measurement was wrong.
    """
    out = []
    for sid, live in attribution["by_strategy"].items():
        bt = backtest_by_strategy.get(sid)
        if not bt:
            continue
        live_mean = live["mean_net_return"]
        bt_mean = float(bt.get("mean_net_return", 0.0))
        divergence = live_mean - bt_mean
        out.append(
            {
                "strategy_id": sid,
                "live_mean_net_return": live_mean,
                "backtest_mean_net_return": bt_mean,
                "divergence": divergence,
                "live_episodes": live["episodes"],
                "verdict": (
                    "LIVE_WORSE_THAN_BACKTEST"
                    if divergence < -0.005
                    else "LIVE_BETTER_THAN_BACKTEST"
                    if divergence > 0.005
                    else "CONSISTENT"
                ),
            }
        )
    return sorted(out, key=lambda x: x["divergence"])


def losing_regimes(attribution, min_episodes=5):
    """Regimes where a strategy is losing, with enough episodes to say so."""
    out = []
    for key, stats in attribution["by_strategy_regime"].items():
        if stats["episodes"] < min_episodes:
            continue
        if stats["mean_net_return"] < 0 or stats["wilson_lower_95"] < 0.5:
            sid, rid = key.split("@", 1)
            out.append(
                {
                    "strategy_id": sid,
                    "regime_id": rid,
                    "episodes": stats["episodes"],
                    "mean_net_return": stats["mean_net_return"],
                    "wilson_lower_95": stats["wilson_lower_95"],
                }
            )
    return sorted(out, key=lambda x: x["mean_net_return"])
