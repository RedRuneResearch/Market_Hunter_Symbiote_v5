"""Genetic Algo — unified genetic trading RESEARCH and SHADOW engine.

One entrypoint; the original GA/PSO/local search is the sole optimizer.
All funded trading and wallet signing are deliberately absent.

Repairs in this file:
  (a) cost floor enforced before any evaluation (bt.costs.check_costs)
  (b) red-team gate executes on EVERY run, unconditionally, and its result is
      a veto; a missing fixture set is NOT_RUN, which vetoes
  (c) survivorship is a member of the veto set (bt.verdict.VETOES)
  (d) composite terms are computed or the run is marked INCOMPLETE
  (e) holdout lock is scoped to (genome, period)
"""
from __future__ import annotations

import argparse
import importlib
import json
import math
from pathlib import Path
from statistics import mean, stdev

import desk
from strategies import required_params, validate as validate_spec, load_bars
from security.loader import package_strategy, validate_market_evidence, digest
from memory import ResearchStore
from hybrid import FitnessContext, run_hybrid
from bt.runner import evaluate as local_evaluate
from bt.overfit import cscv_pbo
from bt.verdict import validate_report, wilson_gate, red_team_gate, gate, VETOES
from bt.gates import survivorship_gate, deflated_sharpe_gate
from bt.costs import check_costs, stressed as stress_costs
from bt.composite import composite, days_without_a_rug, rug_exposure_days, IncompleteRun
from symbiote import SymbioteVault
from shadow import ShadowDesk


class TradingEngine:
    def __init__(self, state="state", evaluator=None):
        self.store = ResearchStore(state)
        self.vault = SymbioteVault(self.store.root / "symbiote")
        self.shadow = ShadowDesk(self.vault, self.store.root / "shadow")
        self.evaluator = evaluator or local_evaluate
        if not callable(self.evaluator):
            raise TypeError("An evaluator function is required")

    def evaluate(self, spec, bars, start, end, fee_bps, slippage_bps, stress=1):
        """Evaluate one genome. The cost floor is checked before anything else."""
        fee_bps, slippage_bps = check_costs(fee_bps, slippage_bps)
        if stress != 1:
            fee_bps, slippage_bps = stress_costs(fee_bps, slippage_bps, stress)
        return validate_report(self.evaluator(spec, bars, start, end, fee_bps, slippage_bps))

    def pbo_matrix(self, specs, bars, development_end, fee, slippage, blocks=8):
        # Same chronological development windows for every candidate; no
        # final holdout observations enter the PBO matrix.
        start = 50
        length = (development_end - start) // blocks
        if length < 10:
            return {}
        result = {}
        for spec in specs:
            vals = []
            for i in range(blocks):
                left = start + i * length
                right = development_end if i == blocks - 1 else start + (i + 1) * length
                r = self.evaluate(spec, bars, left, right, fee, slippage)
                vals.append(math.log1p(r["net_return"]) if r["net_return"] > -1 else -100.0)
            result[digest(spec)] = vals
        return result

    def neighborhood(self, spec, bars, start, end, fee, slippage):
        import copy

        tested = 0
        passed = 0
        for name, (lo, hi) in required_params(spec).items():
            for direction in (-1, 1):
                other = copy.deepcopy(spec)
                new = min(hi, max(lo, other["params"][name] + direction * 0.05 * (hi - lo)))
                if new == other["params"][name]:
                    continue
                if name in (
                    "signal.wallets",
                    "signal.minutes",
                    "signal.trend_bars",
                    "signal.range_bars",
                    "signal.bars",
                    "filter.bars",
                ):
                    new = int(round(new))
                other["params"][name] = new
                try:
                    r = self.evaluate(other, bars, start, end, fee, slippage)
                except (ValueError, KeyError):
                    continue
                tested += 1
                passed += (
                    r["trade_count"] >= 20
                    and r["net_return"] > 0
                    and r["rug_exposure"] == 0
                    and r["max_drawdown"] <= 0.25
                )
        return (passed / tested) if tested else None

    def research(
        self,
        bars,
        *,
        source,
        fee_bps,
        slippage_bps,
        universe=None,
        red_team_fixtures=None,
        risk_auditor=None,
        campaign=None,
        population=60,
        generations=40,
        seed=42,
        minimum_training_trades=100,
    ):
        validate_market_evidence(bars)
        if len(bars) < 300:
            raise ValueError("At least 300 chronological bars needed")
        if not source or fee_bps is None or slippage_bps is None:
            raise ValueError("Explicit source and minimum fee/slippage required")
        # (a) refuse a sub-floor cost assumption before any search happens.
        fee_bps, slippage_bps = check_costs(fee_bps, slippage_bps)

        train_end = int(len(bars) * 0.55)
        dev_end = int(len(bars) * 0.75)
        context = FitnessContext(
            self.evaluate, bars, train_end, fee_bps, slippage_bps, minimum_training_trades
        )
        run = run_hybrid(context, self.store.root / "successor.json", population, generations, seed)

        selections = []
        for spec in run["candidates"]:
            if context.loss(spec) >= 1e6:
                continue
            r = self.evaluate(spec, bars, train_end, dev_end, fee_bps, slippage_bps)
            if (
                r["trade_count"] >= 20
                and r["rug_exposure"] == 0
                and r["max_drawdown"] <= 0.25
                and r["net_return"] > 0
            ):
                selections.append((r["net_return"] - 1.5 * r["max_drawdown"], spec, r))
        selections.sort(key=lambda x: x[0], reverse=True)

        # (b) red-team executes on EVERY run, before any early return. Missing
        # fixtures are NOT_RUN, which is a veto — never a silent skip.
        red = red_team_gate(red_team_fixtures, risk_auditor)
        # (c) survivorship is a veto member, and it inspects the bars.
        survivors = survivorship_gate(universe, bars=bars)

        basic = {
            "source": source,
            "source_class": "SYNTHETIC_DIAGNOSTIC"
            if "synthetic" in source.lower()
            else "EXTERNAL_RESEARCH_DATA",
            "is_measurement": False,
            "optimizer": {
                "generations": run["generations_completed"],
                "evaluations": run["unique_evaluations"],
                "next_version": run["successor_version"],
                "candidate_count": len(run["candidates"]),
            },
            "holdout": "UNSPENT",
            "promoted": False,
            "costs": {"fee_bps": fee_bps, "slippage_bps": slippage_bps},
            "red_team": red,
            "survivorship": survivors,
            "vetoes": list(VETOES),
        }
        if not selections:
            result = {
                **basic,
                "status": "NO_VALIDATED_CANDIDATE",
                "reason": "No candidate passed training and development evidence gates",
                "failed_vetoes": [
                    name
                    for name, ok in (
                        ("red_team", red.get("status") == "PASS"),
                        ("survivorship", survivors.get("status") == "PASS"),
                    )
                    if not ok
                ],
            }
            self.store.append(result)
            return result

        _, spec, val = selections[0]
        train = self.evaluate(spec, bars, 50, train_end, fee_bps, slippage_bps)
        stress = self.evaluate(spec, bars, train_end, dev_end, fee_bps, slippage_bps, stress=2)
        variants = run["candidates"][:24]
        pbo = cscv_pbo(self.pbo_matrix(variants, bars, dev_end, fee_bps, slippage_bps))
        near = self.neighborhood(spec, bars, train_end, dev_end, fee_bps, slippage_bps)
        wilson = wilson_gate(val["episodes"])

        candidate_srs = []
        for s in variants:
            er = self.evaluate(s, bars, train_end, dev_end, fee_bps, slippage_bps)
            daily = [x["net_return"] for x in er["episodes"]]
            if len(daily) >= 30 and stdev(daily) > 0:
                candidate_srs.append(mean(daily) / stdev(daily))
        selected_daily = [x["net_return"] for x in val["episodes"]]
        dsr = deflated_sharpe_gate(selected_daily, candidate_srs, run["unique_evaluations"])

        # The desk's largest ranking weight (0.35) reads a per-episode
        # risk-adjusted return. It is computed here, from the same episode
        # series the Wilson and DSR gates already use, so the desk never has to
        # re-derive it from a summary that has lost the distribution.
        risk_adjusted = None
        if len(selected_daily) >= 2:
            _m = mean(selected_daily)
            _sd = stdev(selected_daily)
            if _sd > 0:
                risk_adjusted = {
                    "value": _m / _sd,
                    "unit": "ratio_per_episode_stdev",
                    "annualised": False,
                    "episode_count": len(selected_daily),
                    "episode_count_scope": "out_of_sample_only",
                }

        # (d) composite: computed, or the run is INCOMPLETE. No nulls.
        composite_result = None
        incomplete = None
        try:
            retention = (
                math.log1p(val["net_return"]) / math.log1p(train["net_return"])
                if train["net_return"] > 0
                else float("nan")
            )
            composite_result = composite(
                val,
                spec,
                dsr=dsr,
                neighbors=near,
                retention=retention,
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
            )
        except IncompleteRun as exc:
            incomplete = {"term": exc.term, "reason": exc.reason}

        # (d) primary gate: days without a rug, computed from episodes.
        rug_ok, rug_days, rug_reason = days_without_a_rug(val["episodes"], val["rug_exposure"])
        try:
            rug_days_exposed = rug_exposure_days(val["episodes"])
        except IncompleteRun as exc:
            rug_days_exposed = None
            if incomplete is None:
                incomplete = {"term": exc.term, "reason": exc.reason}

        preliminary = gate(
            train,
            val,
            stress,
            pbo,
            near,
            wilson,
            red,
            survivorship=survivors,
            deflated_sharpe=dsr,
        )
        provisional = {k: v for k, v in preliminary["gates"].items() if k != "final_holdout"}

        result = {
            **basic,
            "status": "REJECT",
            "genome": package_strategy(spec),
            "training": summarize(train),
            "validation": summarize(val),
            "stress": summarize(stress),
            "pbo": pbo,
            "neighbors": near,
            "wilson": wilson,
            "red_team": red,
            "survivorship": survivors,
            "deflated_sharpe": dsr,
            "risk_adjusted_return": risk_adjusted,
            "composite": composite_result,
            "rug_gate": {
                "status": "PASS" if rug_ok else "FAIL",
                "days_without_a_rug": rug_days,
                "rug_exposure_days": rug_days_exposed,
                "reason": rug_reason,
            },
            "preflight_gates": provisional,
            "vetoes": list(VETOES),
            "failed_vetoes": preliminary["failed_vetoes"],
        }

        if incomplete is not None:
            result["status"] = "INCOMPLETE"
            result["incomplete"] = incomplete
            result["reason"] = (
                "composite term %r could not be computed: %s" % (incomplete["term"], incomplete["reason"])
            )
            self.store.append(result)
            return result

        if not rug_ok:
            result["status"] = "REJECT"
            result["reason"] = "rug gate: " + rug_reason
            self.store.append(result)
            return result

        # Every missing check blocks the final holdout, by design.
        if not all(provisional.values()) or basic["source_class"] == "SYNTHETIC_DIAGNOSTIC":
            result["reason"] = "Required preflight evidence missing/failed; final holdout untouched"
            self.store.append(result)
            return result

        if not campaign:
            raise ValueError("Campaign ID required for irreversible holdout use")

        # (e) holdout lock scoped to (genome, period).
        receipt = self.store.reserve_holdout(
            bars, dev_end, campaign, source, genome=result["genome"]
        )
        final = self.evaluate(spec, bars, dev_end, len(bars), fee_bps, slippage_bps)
        adjudication = gate(
            train,
            val,
            stress,
            pbo,
            near,
            wilson,
            red,
            holdout=final,
            survivorship=survivors,
            deflated_sharpe=dsr,
        )
        result.update(
            {
                "holdout": "SPENT",
                "holdout_receipt": receipt,
                "final": summarize(final),
                "gates": adjudication["gates"],
                "failed_vetoes": adjudication["failed_vetoes"],
                "status": adjudication["status"],
            }
        )
        if adjudication["status"] == "RESEARCH_ELIGIBLE":
            revision = self.vault.checkpoint(result)
            self.vault.enroll(revision)
            result["shadow_revision"] = revision
            result["status"] = "SHADOW_ENROLLED"
        self.store.append(result)
        return result

    def status(self):
        return {
            "mode": "PAPER_ONLY",
            "funded_trading": False,
            "research_runs": len(self.store.history),
            "holdouts_spent": len(self.store.ledger),
            "vault": {
                "enrolled": len(self.vault.index["enrolled"]),
                "quarantined": len(self.vault.index["quarantined"]),
                "active_paper": self.vault.index["active"],
            },
        }


def summarize(r):
    return {k: v for k, v in r.items() if k not in ("trades", "equity_curve", "episodes")}


def trusted_callable(path):
    if not path or ":" not in path:
        raise ValueError("Trusted module:function path required")
    mod, name = path.rsplit(":", 1)
    fn = getattr(importlib.import_module(mod), name)
    if not callable(fn):
        raise TypeError("Not a callable")
    return fn


def main(argv=None):
    p = argparse.ArgumentParser(description="Genetic Algo RESEARCH/SHADOW engine: no signing or live trading")
    p.add_argument("command", choices=("research", "shadow", "status", "jupiter", "historical"))
    p.add_argument("--state", default="state")
    p.add_argument("--bars")
    p.add_argument("--source")
    p.add_argument("--fee-bps", type=float)
    p.add_argument("--slippage-bps", type=float)
    p.add_argument("--universe")
    p.add_argument("--fixtures")
    p.add_argument("--auditor")
    p.add_argument("--evaluator")
    p.add_argument("--campaign")
    p.add_argument("--population", type=int, default=60)
    p.add_argument("--generations", type=int, default=40)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--mint")
    p.add_argument("--start", type=int)
    p.add_argument("--end", type=int)
    p.add_argument("--features")
    p.add_argument("--timestamp", type=int)
    a = p.parse_args(argv)
    if a.command == "jupiter":
        from data.jupiter import JupiterReader

        if not a.mint:
            p.error("--mint required")
        output = JupiterReader().snapshot(a.mint)
    elif a.command == "historical":
        from data.birdeye import BirdeyeHistory

        if not a.mint or a.start is None or a.end is None:
            p.error("--mint --start --end required")
        output = BirdeyeHistory().get(a.mint, a.start, a.end)
    else:
        app = TradingEngine(a.state, evaluator=trusted_callable(a.evaluator) if a.evaluator else None)
        if a.command == "status":
            output = app.status()
        elif a.command == "shadow":
            if not a.features or a.timestamp is None:
                p.error("--features and --timestamp required")
            features = json.loads(Path(a.features).read_text())
            output = app.shadow.step(a.timestamp, features)
        else:
            if not a.bars or a.fee_bps is None or a.slippage_bps is None or not a.source:
                p.error("research needs --bars --source --fee-bps --slippage-bps")
            bars = load_bars(a.bars)
            universe = json.loads(Path(a.universe).read_text()) if a.universe else None
            fixtures = json.loads(Path(a.fixtures).read_text()) if a.fixtures else None
            output = app.research(
                bars,
                source=a.source,
                fee_bps=a.fee_bps,
                slippage_bps=a.slippage_bps,
                universe=universe,
                red_team_fixtures=fixtures,
                risk_auditor=trusted_callable(a.auditor) if a.auditor else None,
                campaign=a.campaign,
                population=a.population,
                generations=a.generations,
                seed=a.seed,
            )
    print(json.dumps(output, indent=2, default=str))
    return output


if __name__ == "__main__":
    main()
