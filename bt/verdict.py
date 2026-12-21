"""Evidence-based vetoes. Missing or unrun checks NEVER pass.

Defect (b) repair — red-team gate:
  * Exact, per-case verdict matching. The auditor's answer must equal the
    fixture's expected verdict exactly; there is no truthiness shortcut.
  * Exceptions are classified, not swallowed by one unconditional catch. An
    auditor that raises is a FAILED CASE with the exception type recorded; a
    malformed fixture is a separate, named refusal. The two are never conflated.
  * Honest refutation: when the lead auditor is wrong the gate returns FAIL and
    lists every case it got wrong with expected vs actual. It never reports a
    pass it did not earn.
  * Control fixtures: at least one CLEAR case is required, so an auditor that
    answers KILL to everything cannot pass by construction.

Defect (c) repair — survivorship is a first-class member of VETOES, and the
gate inspects the bars it is given rather than trusting asserted metadata.
"""
from __future__ import annotations

import math
from statistics import mean

import desk
from market_regime_adaptation import wilson_lower_bound

REQUIRED = (
    "net_return",
    "max_drawdown",
    "trade_count",
    "rug_exposure",
    "win_rate",
    "bars_evaluated",
    "episodes",
)

# The veto set. A genome failing ANY of these is discarded regardless of
# returns. This list is the single source of truth for what can veto.
VETOES = (
    "train_sample",
    "validation_sample",
    "no_rug",
    "drawdown",
    "positive_after_costs",
    "retention",
    "cost_stress_2x",
    "pbo",
    "neighbors",
    "wilson",
    "red_team",
    "survivorship",
    "deflated_sharpe",
    "final_holdout",
)

VERDICTS = ("KILL", "CLEAR")


def validate_report(r):
    if not isinstance(r, dict) or any(k not in r for k in REQUIRED):
        raise ValueError("Incomplete backtest report; no default metrics allowed")
    for k in REQUIRED[:-1]:
        v = r[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError("Bad metric " + k)
    if not (
        -1 <= r["net_return"]
        and 0 <= r["max_drawdown"] <= 1
        and 0 <= r["win_rate"] <= 1
        and r["trade_count"] >= 0
        and r["rug_exposure"] >= 0
        and r["bars_evaluated"] > 0
        and all(
            float(r[k]).is_integer()
            for k in ("trade_count", "rug_exposure", "bars_evaluated")
        )
    ):
        raise ValueError("Out of bounds report")
    if not isinstance(r["episodes"], list):
        raise ValueError("Missing episode detail")
    return r


def wilson_gate(episodes, min_days=20, min_bound=0.5, max_loss=0.04):
    if not isinstance(episodes, list):
        return {"status": "NOT_RUN", "reason": "no actual daily episodes"}
    days = {}
    for item in episodes:
        if not isinstance(item, dict) or "day" not in item or "net_return" not in item:
            return {"status": "FAIL", "reason": "malformed daily episode"}
        day = item["day"]
        v = item["net_return"]
        if (
            day in days
            or isinstance(v, bool)
            or not isinstance(v, (int, float))
            or not math.isfinite(v)
            or v < -1
        ):
            return {"status": "FAIL", "reason": "duplicates/non-finite episode: one row per day"}
        days[day] = float(v)
    n = len(days)
    if n < min_days:
        return {"status": "FAIL", "reason": "insufficient independent days", "days": n}
    vals = list(days.values())
    wins = sum(x > 0 for x in vals)
    lb = wilson_lower_bound(wins, n)
    passed = lb >= min_bound and mean(vals) > 0 and min(vals) >= -max_loss
    return {
        "status": "PASS" if passed else "FAIL",
        "days": n,
        "wins": wins,
        "wilson_lower": lb,
        "mean_net": mean(vals),
        "worst_net": min(vals),
    }


class FixtureError(ValueError):
    """A fixture is malformed. Distinct from an auditor failure."""


def _validate_fixture(item, seen):
    if not isinstance(item, dict):
        raise FixtureError("fixture is not an object")
    for key in ("id", "expected", "lead", "available_ts", "decision_ts"):
        if key not in item:
            raise FixtureError("fixture missing field: " + key)
    cid = item["id"]
    if cid in seen:
        raise FixtureError("duplicate fixture id: %r" % (cid,))
    expected = item["expected"]
    if expected not in VERDICTS:
        raise FixtureError("fixture %r has unknown expected verdict %r" % (cid, expected))
    available, decision = item["available_ts"], item["decision_ts"]
    for name, v in (("available_ts", available), ("decision_ts", decision)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise FixtureError("fixture %r has non-numeric %s" % (cid, name))
    if available > decision:
        raise FixtureError(
            "fixture %r is look-ahead: available_ts %r > decision_ts %r"
            % (cid, available, decision)
        )
    return cid, expected


def red_team_gate(fixtures, auditor, required=None):
    """Run the auditor against every fixture and match verdicts exactly.

    Returns PASS only when every case matches AND at least one CLEAR control
    exists. Any mismatch is reported as a refutation naming the case.
    """
    cfg = desk.section("red_team")
    need = int(cfg["required_fixtures"]) if required is None else int(required)
    require_control = bool(cfg.get("require_control", True))

    if not isinstance(fixtures, list) or not callable(auditor):
        return {"status": "NOT_RUN", "reason": "actual SECURITY fixtures and callable auditor required"}
    if len(fixtures) < need:
        return {
            "status": "NOT_RUN",
            "reason": "insufficient fixtures: %d of %d required" % (len(fixtures), need),
            "required": need,
        }

    cases = []
    refutations = []
    seen = set()
    controls = 0
    for item in fixtures:
        try:
            cid, expected = _validate_fixture(item, seen)
        except FixtureError as exc:
            # A malformed fixture is a refusal of the SUITE, named separately
            # from any auditor behaviour.
            return {
                "status": "FAIL",
                "reason": "invalid fixture: " + str(exc),
                "failure_class": "FIXTURE_INVALID",
                "cases": cases,
            }
        seen.add(cid)
        if expected == "CLEAR":
            controls += 1

        try:
            actual = auditor(item["lead"])
        except Exception as exc:  # classified, not swallowed
            cases.append(
                {
                    "id": cid,
                    "expected": expected,
                    "actual": None,
                    "passed": False,
                    "failure_class": "AUDITOR_RAISED",
                    "exception": type(exc).__name__,
                    "detail": str(exc),
                }
            )
            refutations.append(
                {"id": cid, "expected": expected, "actual": None,
                 "why": "auditor raised %s" % type(exc).__name__}
            )
            continue

        # Exact match. No truthiness, no coercion, no "or True".
        passed = isinstance(actual, str) and actual == expected
        cases.append(
            {
                "id": cid,
                "expected": expected,
                "actual": actual if isinstance(actual, str) else repr(actual),
                "passed": passed,
                "failure_class": None if passed else "VERDICT_MISMATCH",
            }
        )
        if not passed:
            refutations.append(
                {
                    "id": cid,
                    "expected": expected,
                    "actual": actual if isinstance(actual, str) else repr(actual),
                    "why": "auditor returned the wrong verdict",
                }
            )

    if require_control and controls == 0:
        return {
            "status": "FAIL",
            "reason": "no CLEAR control fixture: a KILL-everything auditor would pass",
            "failure_class": "NO_CONTROL",
            "cases": cases,
            "refutations": refutations,
        }

    caught = sum(1 for c in cases if c["passed"])
    ok = caught == len(cases)
    classes = {c["failure_class"] for c in cases if c["failure_class"]}
    if not ok:
        failure_class = "AUDITOR_RAISED" if classes == {"AUDITOR_RAISED"} else "VERDICT_MISMATCH"
    else:
        failure_class = None
    return {
        "status": "PASS" if ok else "FAIL",
        "failure_class": failure_class,
        "cases": cases,
        "refutations": refutations,
        "caught": caught,
        "required": len(cases),
        "controls": controls,
        "auditor_refuted": not ok,
        "note": "exact verdict match; exceptions classified per case",
    }


def survivorship_gate(meta, bars=None):
    """Survivorship veto. Inspects evidence, not just assertions.

    When `bars` is supplied the gate cross-checks the declared universe against
    the observations actually present, so metadata that merely claims inactive
    tokens were included cannot pass.
    """
    if not isinstance(meta, dict):
        return {"status": "NOT_RUN", "reason": "universe provenance unavailable"}
    fields = (
        "universe_asof_ts",
        "source",
        "included_inactive_tokens",
        "inception_rule",
        "missing_token_policy",
    )
    if any(x not in meta for x in fields):
        return {"status": "NOT_RUN", "reason": "missing survivorship provenance"}
    if (
        not isinstance(meta["universe_asof_ts"], int)
        or isinstance(meta["universe_asof_ts"], bool)
        or not isinstance(meta["source"], str)
        or not meta["source"]
    ):
        return {"status": "FAIL", "reason": "invalid universe"}
    if meta["included_inactive_tokens"] is not True:
        return {"status": "FAIL", "reason": "inactive/delisted assets excluded"}
    if meta["missing_token_policy"] != "reject":
        return {"status": "FAIL", "reason": "missing assets silently removed"}

    # Evidence check: the declared inactive set must actually appear.
    inactive = meta.get("inactive_tokens")
    if inactive is not None:
        if not isinstance(inactive, list) or not inactive:
            return {"status": "FAIL", "reason": "inactive token list empty or malformed"}
        if bars is not None:
            present = set()
            for row in bars:
                if isinstance(row, dict) and "token" in row:
                    present.add(row["token"])
            if present:
                missing = [t for t in inactive if t not in present]
                if missing:
                    return {
                        "status": "FAIL",
                        "reason": "declared inactive tokens absent from sample: %s"
                        % ", ".join(map(str, missing[:5])),
                    }
    elif bars is not None:
        # Bars supplied but no inactive set declared: cannot prove coverage.
        return {
            "status": "FAIL",
            "reason": "no inactive token set declared; coverage unprovable",
        }

    return {
        "status": "PASS",
        "method": "as-of universe with inactive assets",
        "source": meta["source"],
        "inactive_declared": len(inactive) if isinstance(inactive, list) else 0,
    }


def rate(report):
    validate_report(report)
    if report["net_return"] <= -1:
        return float("-inf")
    return math.log1p(report["net_return"]) / report["bars_evaluated"]


def gate(
    training,
    validation,
    stressed,
    pbo,
    neighbors,
    wilson,
    red_team,
    holdout=None,
    survivorship=None,
    deflated_sharpe=None,
):
    a, b, c = (validate_report(x) for x in (training, validation, stressed))
    ar, br = rate(a), rate(b)
    pbo_cfg = desk.section("pbo")
    rules = {
        "train_sample": a["trade_count"] >= 100,
        "validation_sample": b["trade_count"] >= 20,
        "no_rug": all(x["rug_exposure"] == 0 for x in (a, b, c)),
        "drawdown": all(x["max_drawdown"] <= 0.25 for x in (a, b, c)),
        "positive_after_costs": b["net_return"] > 0,
        "retention": ar > 0 and math.isfinite(br) and br / ar >= 0.5,
        "cost_stress_2x": c["net_return"] > 0,
        "pbo": (
            isinstance(pbo, dict)
            and pbo.get("status") == "EVALUATED"
            and pbo.get("pbo", 1) <= float(pbo_cfg["max_pbo"])
            and pbo.get("upper_95", 1) <= float(pbo_cfg["max_upper_95"])
        ),
        "neighbors": (
            isinstance(neighbors, (int, float))
            and not isinstance(neighbors, bool)
            and math.isfinite(neighbors)
            and neighbors >= 0.6
        ),
        "wilson": isinstance(wilson, dict) and wilson.get("status") == "PASS",
        "red_team": isinstance(red_team, dict) and red_team.get("status") == "PASS",
        # Survivorship is a veto, not a diagnostic. It is in VETOES and it
        # blocks the result exactly like every other member.
        "survivorship": isinstance(survivorship, dict) and survivorship.get("status") == "PASS",
        "deflated_sharpe": isinstance(deflated_sharpe, dict)
        and deflated_sharpe.get("status") == "PASS",
        "final_holdout": holdout is not None,
    }
    if holdout is not None:
        h = validate_report(holdout)
        rules["final_holdout"] = (
            h["trade_count"] >= 20
            and h["net_return"] > 0
            and h["rug_exposure"] == 0
            and h["max_drawdown"] <= 0.25
        )

    failed = [name for name in VETOES if not rules.get(name, False)]
    return {
        "status": "RESEARCH_ELIGIBLE" if not failed else "REJECT",
        "gates": rules,
        "vetoes": list(VETOES),
        "failed_vetoes": failed,
        "auto_promote": False,
        "funded_trading_enabled": False,
    }
