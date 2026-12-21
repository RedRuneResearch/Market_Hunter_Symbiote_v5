"""Fitness: the veto set first, then the weighted composite.

Defect (d) repair. The original engine carried three composite terms as
hardcoded nulls: deflated Sharpe, days without a rug, and rug exposure days.
A null that silently scores as zero is worse than a missing value, because the
run looks complete. This module either COMPUTES each term from evidence or
marks the whole run INCOMPLETE and names the term it could not compute.

Two roles, deliberately not collapsed (B6 decision):
  * `days_without_a_rug` is a PRIMARY GATE. A genome ever exposed to a rug is
    discarded regardless of returns.
  * the weighted composite is the RANKING metric among survivors only.
"""
from __future__ import annotations

import math
from statistics import mean, stdev

import desk
from bt.costs import cost_realism_score

# Terms the composite requires. If any is uncomputable the run is INCOMPLETE.
COMPOSITE_TERMS = (
    "deflated_sharpe",
    "win_rate",
    "cost_realism",
    "robustness",
    "simplicity",
)


class IncompleteRun(ValueError):
    """Raised when a composite term cannot be computed from real evidence."""

    def __init__(self, term, reason):
        self.term = term
        self.reason = reason
        super().__init__("[composite_incomplete] %s: %s" % (term, reason))


def _finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def days_without_a_rug(episodes, rug_exposure):
    """PRIMARY GATE. Returns (ok, days, reason).

    A genome is discarded if it was ever exposed to a rug, or if the episode
    series cannot prove the absence of one. Absence of evidence is not
    evidence of absence: a missing episode list is a refusal, not a pass.
    """
    if isinstance(rug_exposure, bool) or not isinstance(rug_exposure, (int, float)):
        return False, 0, "rug_exposure not measured"
    if not _finite(rug_exposure) or rug_exposure < 0:
        return False, 0, "rug_exposure invalid"
    if rug_exposure > 0:
        return False, 0, "genome was exposed to %d rug(s)" % int(rug_exposure)
    if not isinstance(episodes, list) or not episodes:
        return False, 0, "no daily episodes to prove rug-free operation"
    days = set()
    for item in episodes:
        if not isinstance(item, dict) or "day" not in item:
            return False, 0, "malformed episode"
        if item.get("rug") is True:
            return False, 0, "episode records a rug"
        days.add(item["day"])
    if not days:
        return False, 0, "empty episode series"
    return True, len(days), "rug-free across %d days" % len(days)


def rug_exposure_days(episodes):
    """Count of distinct days on which the genome held a rug-exposed position."""
    if not isinstance(episodes, list):
        raise IncompleteRun("rug_exposure_days", "episode series unavailable")
    days = set()
    for item in episodes:
        if not isinstance(item, dict) or "day" not in item:
            raise IncompleteRun("rug_exposure_days", "malformed episode")
        if item.get("rug") is True:
            days.add(item["day"])
    return len(days)


def deflated_sharpe_term(dsr):
    """Map the deflated-Sharpe gate result to a 0..1 ranking term.

    Requires an EVALUATED result with a probability. NOT_RUN is not zero, it is
    INCOMPLETE: we refuse to rank on a number we did not compute.
    """
    if not isinstance(dsr, dict):
        raise IncompleteRun("deflated_sharpe", "gate result missing")
    status = dsr.get("status")
    if status == "NOT_RUN":
        raise IncompleteRun("deflated_sharpe", dsr.get("reason", "gate did not run"))
    prob = dsr.get("dsr_probability")
    if not _finite(prob):
        raise IncompleteRun("deflated_sharpe", "no dsr_probability in gate result")
    return max(0.0, min(1.0, float(prob)))


def win_rate_term(report):
    wr = report.get("win_rate") if isinstance(report, dict) else None
    if not _finite(wr) or not 0 <= wr <= 1:
        raise IncompleteRun("win_rate", "win_rate missing or out of range")
    return float(wr)


def robustness_term(neighbors, retention):
    """Blend neighbourhood survival with IS/OOS retention, both required."""
    if not _finite(neighbors) or not 0 <= neighbors <= 1:
        raise IncompleteRun("robustness", "neighbourhood survival unavailable")
    if not _finite(retention):
        raise IncompleteRun("robustness", "retention unavailable")
    # Retention above 1 is not rewarded beyond 1; below 0 is floored.
    ret = max(0.0, min(1.0, float(retention)))
    return 0.5 * float(neighbors) + 0.5 * ret


def simplicity_term(spec):
    """Fewer active genes and tighter parameter spread score higher."""
    if not isinstance(spec, dict) or not isinstance(spec.get("params"), dict):
        raise IncompleteRun("simplicity", "genome parameters unavailable")
    params = spec["params"]
    if not params:
        raise IncompleteRun("simplicity", "genome has no parameters")
    # Count non-default structural choices: a genome that uses a filter and a
    # non-fixed sizing/exit is more complex than one that does not.
    structural = 0
    if spec.get("filter") not in (None, "none"):
        structural += 1
    if spec.get("sizing") not in (None, "fixed"):
        structural += 1
    if spec.get("exit") not in (None, "fixed"):
        structural += 1
    gene_penalty = min(1.0, len(params) / 12.0)
    struct_penalty = structural / 3.0
    return max(0.0, 1.0 - 0.6 * gene_penalty - 0.4 * struct_penalty)


def composite(report, spec, *, dsr, neighbors, retention, fee_bps, slippage_bps,
              observed_spread_bps=None, weights=None):
    """Weighted composite over survivors. Raises IncompleteRun, never returns nulls."""
    w = desk.composite_weights() if weights is None else dict(weights)
    missing = [t for t in COMPOSITE_TERMS if t not in w]
    if missing:
        raise IncompleteRun("weights", "missing weights for " + ", ".join(missing))
    total_w = sum(float(w[t]) for t in COMPOSITE_TERMS)
    if total_w <= 0:
        raise IncompleteRun("weights", "weights sum to zero")

    terms = {
        "deflated_sharpe": deflated_sharpe_term(dsr),
        "win_rate": win_rate_term(report),
        "cost_realism": cost_realism_score(fee_bps, slippage_bps, observed_spread_bps),
        "robustness": robustness_term(neighbors, retention),
        "simplicity": simplicity_term(spec),
    }
    for name, value in terms.items():
        if not _finite(value):
            raise IncompleteRun(name, "term is not a finite number")
    score = sum(float(w[t]) * terms[t] for t in COMPOSITE_TERMS) / total_w
    return {
        "status": "COMPUTED",
        "score": score,
        "terms": terms,
        "weights": {t: float(w[t]) for t in COMPOSITE_TERMS},
        "note": "ranking metric among veto survivors; not a promotion decision",
    }
