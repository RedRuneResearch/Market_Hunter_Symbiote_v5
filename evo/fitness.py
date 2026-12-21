"""Fitness: the veto set first, then the weighted composite.

Two roles, deliberately NOT collapsed into one number (B6 decision):

  * `days_without_a_rug` is the PRIMARY GATE. Pass/fail. A genome ever exposed
    to a rug is discarded regardless of returns. Absence of evidence is not
    evidence of absence: a missing episode list is a refusal, not a pass.
  * the risk-adjusted composite (deflated Sharpe, win rate, cost realism,
    robustness, simplicity) is the RANKING metric among survivors only.

Weights are read from the signed config on every call, so a caller cannot cache
a permissive set. A genome that fails any veto is discarded regardless of how
good its returns look.

The veto rate is reported. A run where 95% of children are vetoed is a run
searching in the wrong space, not a run that is working well.
"""
from __future__ import annotations

import math
from statistics import mean, stdev

import desk
from bt.costs import cost_realism_score, check_costs
from bt.verdict import VETOES, validate_report, wilson_gate, red_team_gate
from bt.gates import survivorship_gate, deflated_sharpe_gate
from bt.overfit import cscv_pbo
from evo.montecarlo import share_of_draws_negative, robustness_from_monte_carlo

COMPOSITE_TERMS = (
    "deflated_sharpe",
    "win_rate",
    "cost_realism",
    "robustness",
    "simplicity",
)


class IncompleteRun(ValueError):
    """A composite term could not be computed from real evidence."""

    def __init__(self, term, reason):
        self.term = term
        self.reason = reason
        super().__init__("[composite_incomplete] %s: %s" % (term, reason))


def _finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


# ---------------------------------------------------------------------------
# The primary gate
# ---------------------------------------------------------------------------

def days_without_a_rug(episodes, rug_exposure):
    """PRIMARY GATE. Returns (ok, days, reason).

    A genome is discarded if it was ever exposed to a rug, or if the episode
    series cannot prove the absence of one.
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


# ---------------------------------------------------------------------------
# The composite terms
# ---------------------------------------------------------------------------

def deflated_sharpe_term(dsr):
    if not isinstance(dsr, dict):
        raise IncompleteRun("deflated_sharpe", "gate result missing")
    if dsr.get("status") == "NOT_RUN":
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


def robustness_term(neighbors, retention, monte_carlo=None):
    """Blend neighbourhood survival, IS/OOS retention and Monte Carlo survival.

    All three are required. The Monte Carlo term is the engine source the desk
    was missing (ARCHITECT GAP); without it the term is INCOMPLETE, not zero.
    """
    if not _finite(neighbors) or not 0 <= neighbors <= 1:
        raise IncompleteRun("robustness", "neighbourhood survival unavailable")
    if not _finite(retention):
        raise IncompleteRun("robustness", "retention unavailable")
    ret = max(0.0, min(1.0, float(retention)))
    mc = robustness_from_monte_carlo(monte_carlo)
    return (0.4 * float(neighbors)) + (0.3 * ret) + (0.3 * mc)


def simplicity_term(spec):
    if not isinstance(spec, dict) or not isinstance(spec.get("params"), dict):
        raise IncompleteRun("simplicity", "genome parameters unavailable")
    params = spec["params"]
    if not params:
        raise IncompleteRun("simplicity", "genome has no parameters")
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
              monte_carlo=None, observed_spread_bps=None, weights=None):
    """Weighted composite over survivors. Raises IncompleteRun, never nulls."""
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
        "robustness": robustness_term(neighbors, retention, monte_carlo),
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


# ---------------------------------------------------------------------------
# The full fitness evaluation
# ---------------------------------------------------------------------------

def score_genome(spec, evidence, *, fee_bps, slippage_bps, red_team=None,
                 survivorship=None, pbo=None, neighbors=None, dsr=None,
                 monte_carlo=None, retention=None, weights=None):
    """Score one genome: vetoes first, then the composite.

    `evidence` is the validation-window report (the same shape the desk's
    backtest emits). Returns a dict with the veto verdict, the failed vetoes,
    the primary-gate result and — only for survivors — the composite.

    A genome that fails any veto is discarded regardless of returns, and the
    composite is NOT computed for it: ranking a vetoed genome would invite
    exactly the "great returns, terrible risk" mistake the veto set exists to
    prevent.
    """
    report = validate_report(evidence)
    fee_bps, slippage_bps = check_costs(fee_bps, slippage_bps)

    rug_ok, rug_days, rug_reason = days_without_a_rug(
        report["episodes"], report["rug_exposure"]
    )

    rules = {
        "no_rug": rug_ok,
        "drawdown": report["max_drawdown"] <= 0.25,
        "positive_after_costs": report["net_return"] > 0,
        "validation_sample": report["trade_count"] >= 20,
        "wilson": isinstance(evidence.get("wilson"), dict)
        and evidence["wilson"].get("status") == "PASS",
        "red_team": isinstance(red_team, dict) and red_team.get("status") == "PASS",
        "survivorship": isinstance(survivorship, dict)
        and survivorship.get("status") == "PASS",
        "pbo": isinstance(pbo, dict)
        and pbo.get("status") == "EVALUATED"
        and pbo.get("pbo", 1) <= float(desk.section("pbo")["max_pbo"]),
        "neighbors": _finite(neighbors) and neighbors >= 0.6,
        "deflated_sharpe": isinstance(dsr, dict) and dsr.get("status") == "PASS",
    }

    failed = [name for name in VETOES if name in rules and not rules[name]]
    # Vetoes we were not given evidence for are failures, not passes.
    for name in VETOES:
        if name not in rules and name not in ("train_sample", "retention",
                                              "cost_stress_2x", "final_holdout"):
            failed.append(name)

    result = {
        "status": "REJECT" if failed else "SURVIVOR",
        "vetoes": list(VETOES),
        "failed_vetoes": sorted(set(failed)),
        "gates": rules,
        "rug_gate": {
            "status": "PASS" if rug_ok else "FAIL",
            "days_without_a_rug": rug_days,
            "reason": rug_reason,
        },
        "composite": None,
    }

    if failed:
        return result

    try:
        result["composite"] = composite(
            report, spec, dsr=dsr, neighbors=neighbors, retention=retention,
            fee_bps=fee_bps, slippage_bps=slippage_bps, monte_carlo=monte_carlo,
            weights=weights,
        )
    except IncompleteRun as exc:
        result["status"] = "INCOMPLETE"
        result["incomplete"] = {"term": exc.term, "reason": exc.reason}
    return result


def veto_rate(results):
    """The share of scored genomes that were vetoed. Reported every generation."""
    if not results:
        return 0.0
    vetoed = sum(1 for r in results if r.get("status") != "SURVIVOR")
    return vetoed / len(results)


def rank_survivors(results):
    """Rank survivors by composite score, descending. Vetoed genomes excluded."""
    scored = [
        r for r in results
        if r.get("status") == "SURVIVOR" and isinstance(r.get("composite"), dict)
    ]
    return sorted(scored, key=lambda r: r["composite"]["score"], reverse=True)
