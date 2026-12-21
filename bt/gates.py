"""Non-negotiable data provenance and multiple-testing checks.

Survivorship lives in bt.verdict so it is a member of the veto set; it is
re-exported here for callers that import it from the gates module.
"""
from __future__ import annotations

import math
from statistics import mean, stdev, NormalDist

from bt.verdict import survivorship_gate  # re-export: one implementation, one veto

__all__ = ["survivorship_gate", "deflated_sharpe_gate"]


def deflated_sharpe_gate(daily_returns, candidate_sharpes, trials, confidence=0.95):
    """Bailey & Lopez de Prado style PSR/DSR approximation.

    Not an independent guarantee. Uses a conservative raw-trial count, not
    N_eff. Returns NOT_RUN when the evidence is insufficient — never a silent
    zero, because the composite treats NOT_RUN as INCOMPLETE.
    """
    if (
        not isinstance(daily_returns, list)
        or not isinstance(candidate_sharpes, list)
        or not isinstance(trials, int)
        or isinstance(trials, bool)
    ):
        return {"status": "NOT_RUN", "reason": "daily returns and search distribution required"}
    n = len(daily_returns)
    if n < 30 or len(candidate_sharpes) < 8 or trials < 8:
        return {"status": "NOT_RUN", "reason": "insufficient sample or search history"}
    if any(
        not isinstance(x, (int, float)) or isinstance(x, bool) or not math.isfinite(x)
        for x in daily_returns + candidate_sharpes
    ):
        return {"status": "FAIL", "reason": "invalid returns"}
    sigma = stdev(daily_returns)
    sigma_s = stdev(candidate_sharpes)
    if sigma <= 0 or sigma_s <= 0:
        return {"status": "NOT_RUN", "reason": "zero sample variance"}
    sr = mean(daily_returns) / sigma
    m = mean(daily_returns)
    moments = [(r - m) / sigma for r in daily_returns]
    skew = sum(x**3 for x in moments) / n
    kurt = sum(x**4 for x in moments) / n
    nd = NormalDist()
    euler = 0.5772156649015329
    top = nd.inv_cdf(1 - 1 / trials)
    other = nd.inv_cdf(1 - 1 / (trials * math.e))
    sr_star = mean(candidate_sharpes) + sigma_s * ((1 - euler) * top + euler * other)
    variance = (1 - skew * sr + ((kurt - 1) / 4) * sr * sr) / (n - 1)
    if variance <= 0:
        return {"status": "NOT_RUN", "reason": "non-positive PSR variance"}
    probability = nd.cdf((sr - sr_star) / math.sqrt(variance))
    return {
        "status": "PASS" if probability >= confidence else "FAIL",
        "dsr_probability": probability,
        "sample_sharpe": sr,
        "deflated_threshold": sr_star,
        "trials": trials,
        "days": n,
        "confidence_required": confidence,
    }
