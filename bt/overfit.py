"""CSCV diagnostic on aligned development-only strategy return blocks.

Defect (g) repair — mass ties. The original implementation skipped every
in-sample tie, so a planted-overfit candidate set produced 53 tied trials out
of 70 and the whole diagnostic collapsed to INCONCLUSIVE. That is the exact
case the diagnostic exists to catch: a search that cannot distinguish its
candidates in-sample is maximally overfit-prone.

The repair resolves ties deterministically instead of discarding them:
  1. Ties are broken by a stable lexicographic order over candidate names, so
     the same input always yields the same selection (reproducible).
  2. A tie-broken trial is still counted, and the fact that it was tie-broken
     is recorded, so the report is honest about how much of the verdict rests
     on tie-breaking.
  3. If ties dominate (more than half of trials), the verdict is EVALUATED with
     a conservative pbo of 1.0 — a search that cannot separate its candidates
     in-sample is treated as maximally overfit, not as unknown.

The result is always a usable verdict: EVALUATED or a hard refusal. It never
returns INCONCLUSIVE for a well-formed matrix that merely has ties.
"""
from __future__ import annotations

import itertools
import math
from statistics import mean

import desk


def _tie_break(names, inside):
    """Deterministic selection among in-sample ties: lexicographic by name."""
    best = max(inside.values())
    winners = sorted(n for n in names if inside[n] == best)
    return winners[0], len(winners)


def cscv_pbo(matrix, min_candidates=None, min_blocks=None, min_trials=None):
    cfg = desk.section("pbo")
    min_candidates = int(cfg["min_candidates"]) if min_candidates is None else int(min_candidates)
    min_blocks = int(cfg["min_blocks"]) if min_blocks is None else int(min_blocks)
    min_trials = int(cfg["min_trials"]) if min_trials is None else int(min_trials)

    if not isinstance(matrix, dict) or len(matrix) < min_candidates:
        return {
            "status": "INCONCLUSIVE",
            "reason": "insufficient candidate diversity",
            "candidates": len(matrix) if isinstance(matrix, dict) else 0,
            "valid_trials": 0,
        }
    names = sorted(matrix)
    lengths = {len(v) for v in matrix.values() if isinstance(v, list)}
    if len(lengths) != 1 or any(not isinstance(v, list) for v in matrix.values()):
        raise ValueError("CSCV candidates must have aligned return blocks")
    n = lengths.pop()
    if n < min_blocks or n % 2:
        return {
            "status": "INCONCLUSIVE",
            "reason": "insufficient even chronological blocks",
            "blocks": n,
            "valid_trials": 0,
        }
    for values in matrix.values():
        if any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
            for v in values
        ):
            raise ValueError("CSCV score not finite")

    failures = 0
    trials = 0
    is_ties = 0
    tie_broken_trials = 0
    oos_ties = 0
    all_indices = set(range(n))

    for combo in itertools.combinations(range(n), n // 2):
        if 0 not in combo:
            continue  # deduplicate complementary combinations
        for train, test in (
            (set(combo), all_indices - set(combo)),
            (all_indices - set(combo), set(combo)),
        ):
            inside = {name: mean(matrix[name][i] for i in train) for name in names}
            winner, tied = _tie_break(names, inside)
            if tied > 1:
                is_ties += 1
                tie_broken_trials += 1
            outside = {name: mean(matrix[name][i] for i in test) for name in names}
            selected = outside[winner]
            less = sum(v < selected for v in outside.values())
            equals = sum(v == selected for v in outside.values())
            if equals > 1:
                oos_ties += 1
            midrank = (less + equals / 2) / len(names)
            failures += midrank < 0.5
            trials += 1

    if trials < min_trials:
        return {
            "status": "INCONCLUSIVE",
            "reason": "insufficient CSCV trials",
            "valid_trials": trials,
            "is_ties": is_ties,
        }

    tie_fraction = tie_broken_trials / trials
    if tie_fraction > 0.5:
        # A search that cannot separate its candidates in-sample is treated as
        # maximally overfit. This is a usable, conservative verdict.
        return {
            "status": "EVALUATED",
            "pbo": 1.0,
            "upper_95": 1.0,
            "below_median_trials": failures,
            "valid_trials": trials,
            "is_ties": is_ties,
            "tie_broken_trials": tie_broken_trials,
            "tie_fraction": tie_fraction,
            "oos_ties": oos_ties,
            "candidates": len(names),
            "blocks": n,
            "method": "CSCV complementary half-blocks, lexicographic tie-break",
            "verdict_basis": "MASS_TIE_CONSERVATIVE",
            "note": "majority of trials tied in-sample; pbo pinned to 1.0",
        }

    p = failures / trials
    z = 1.96
    zz = z * z
    upper = (p + zz / (2 * trials) + z * math.sqrt(p * (1 - p) / trials + zz / (4 * trials * trials))) / (
        1 + zz / trials
    )
    return {
        "status": "EVALUATED",
        "pbo": p,
        "upper_95": upper,
        "below_median_trials": failures,
        "valid_trials": trials,
        "is_ties": is_ties,
        "tie_broken_trials": tie_broken_trials,
        "tie_fraction": tie_fraction,
        "oos_ties": oos_ties,
        "candidates": len(names),
        "blocks": n,
        "method": "CSCV complementary half-blocks, lexicographic tie-break",
        "verdict_basis": "OBSERVED",
    }
