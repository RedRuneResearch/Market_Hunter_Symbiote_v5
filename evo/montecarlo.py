"""Monte Carlo resampler: the engine source for the desk's robustness term.

ARCHITECT GAP: `monte_carlo.share_of_draws_negative` had no engine source, so
the desk's `robustness` term was uncomputable and the desk correctly refused
with `DERIVE_INPUT_MISSING` rather than scoring it zero. This module supplies
it.

The resampler is a deterministic bootstrap over the episode return series. It
is seeded, so the same episodes and the same seed give the same draws — a
robustness number that changes between runs would be a bug, not a measurement.

No network. No eval. No dynamic import.
"""
from __future__ import annotations

import math
import random
from statistics import mean


class MonteCarloIncomplete(ValueError):
    """Raised when the resampler cannot produce a number from real evidence."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__("[monte_carlo_incomplete] " + reason)


def share_of_draws_negative(episodes, draws=1000, seed=42, min_episodes=20):
    """Bootstrap the episode series; return the share of resampled paths < 0.

    `episodes` is the same list the Wilson and deflated-Sharpe gates use, so the
    desk never has to re-derive it from a summary that has lost the distribution.

    Returns a dict with the share, the draw count, and the seed, so the number
    is reproducible from the record.
    """
    if not isinstance(episodes, list) or not episodes:
        raise MonteCarloIncomplete("no episode series to resample")
    values = []
    for item in episodes:
        if not isinstance(item, dict) or "net_return" not in item:
            raise MonteCarloIncomplete("malformed episode")
        v = item["net_return"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise MonteCarloIncomplete("non-finite episode return")
        values.append(float(v))
    n = len(values)
    if n < min_episodes:
        raise MonteCarloIncomplete(
            "insufficient episodes: %d of %d required" % (n, min_episodes)
        )
    if draws < 1:
        raise MonteCarloIncomplete("draws must be positive")

    rng = random.Random(seed)
    negative = 0
    totals = []
    for _ in range(draws):
        total = 0.0
        for _ in range(n):
            total += values[rng.randrange(n)]
        totals.append(total)
        if total < 0:
            negative += 1
    share = negative / draws
    return {
        "share_of_draws_negative": share,
        "draws": draws,
        "episodes": n,
        "seed": seed,
        "mean_path_return": mean(totals),
        "method": "deterministic bootstrap over episode returns",
        "status": "EVALUATED",
    }


def robustness_from_monte_carlo(mc):
    """Map the Monte Carlo result to a 0..1 ranking term.

    A path that is negative in most resamples is not robust. NOT_RUN is not
    zero: it is INCOMPLETE, and the caller must refuse to rank on it.
    """
    if not isinstance(mc, dict):
        raise MonteCarloIncomplete("monte carlo result missing")
    if mc.get("status") == "NOT_RUN":
        raise MonteCarloIncomplete(mc.get("reason", "resampler did not run"))
    share = mc.get("share_of_draws_negative")
    if isinstance(share, bool) or not isinstance(share, (int, float)) or not math.isfinite(share):
        raise MonteCarloIncomplete("no share_of_draws_negative in result")
    return max(0.0, min(1.0, 1.0 - float(share)))
