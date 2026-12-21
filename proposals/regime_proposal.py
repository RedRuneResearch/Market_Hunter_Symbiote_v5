"""The proposal layer: detect environment -> propose -> backtest -> approve.

WHY THIS MODULE EXISTS
----------------------
The owner's point 8: "the regime layer and the backtester never meet." In v3
they genuinely did not. This module is the join. It runs the sequence the owner
described, in order, and reports each step:

    1. detect the environment        (regime_identity)
    2. propose a strategy for it     (a genome from the legal space)
    3. backtest it on THAT environment's history only
    4. if it does well, approve it at LOW weight
    5. let real-world matching decide whether it is useful

Step 3 is the important one: the backtest runs on the segment of history where
that environment actually prevailed, not on the whole series. A strategy that
only works in "1h heavy selling" is measured on 1h heavy selling.

WIRING (who calls this)
-----------------------
* `learning/training.py` calls `propose_for_environment()` for every environment
  the book knows about, once per training round.
* `engine_entrypoint.py` exposes it as the `propose` command.

WHAT IT DOES NOT DO
-------------------
It does not promote. Approval here means "added to the approved list at low
weight", which is a research state, not a trading decision. The promotion
packet and the human signature are unchanged.

No network. No eval. No dynamic import.
"""
from __future__ import annotations

import random

from bt.runner import evaluate as engine_evaluate
from evo.fitness import score_genome
from regime_identity import RegimeKey
from strategies import RULES, required_params, validate as validate_strategy


class ProposalError(ValueError):
    """A proposal could not be built or measured."""


# How many bars of history to keep before a segment when backtesting it.
#
# The longest lookback in the genome space is 120 (`signal.lookback`), and the
# simulator needs 50 bars before `start` to be legal. 200 is comfortably above
# both, so the signal warms up identically to a full-history run while the list
# handed to the O(n^2) simulator stays short.
WARMUP_BARS = 200


# Which signal families a given data source can express.
#
# This is not a preference, it is a fact about the data, and it was measured:
# on OHLCV bars only `vol_break` ever fires. `satellite` needs `wallet_buys`
# and `sitting` needs `bid_ask_ratio`/`ask_depletion`, neither of which a kline
# archive contains, so both are 0-fires BY CONSTRUCTION rather than "tested and
# failed". Sampling them wastes the whole proposal budget and makes the veto
# rate look like a finding when it is a data gap.
#
# The proposal layer therefore samples only from families the supplied data can
# express, and reports which families it skipped and why. Nothing is faked: a
# family that cannot be expressed is not silently replaced by a working one.
DATA_CAPABILITIES = {
    "ohlcv": ("vol_break", "bounce"),
    "ohlcv+orderbook": ("vol_break", "bounce", "sitting"),
    "ohlcv+orderbook+walletflow": ("vol_break", "bounce", "sitting", "satellite"),
}


def expressible_signals(data_kind="ohlcv"):
    """The signal families a data source can actually express.

    RETIREMENT (v5 fix 5)
    ---------------------
    A family that is formally retired is removed here, so it is never sampled.
    Retirement is recorded in `evo/retired_families.py` with the missing fields
    and the remedy; this function is where that record becomes a control.
    """
    if data_kind not in DATA_CAPABILITIES:
        raise ProposalError(
            "unknown data kind %r; expected one of %s"
            % (data_kind, ", ".join(sorted(DATA_CAPABILITIES)))
        )
    from evo.retired_families import active_families

    return active_families(DATA_CAPABILITIES[data_kind])


def sample_spec(rng, signal=None, *, data_kind="ohlcv"):
    """One genome from the legal space, with every gene inside its bounds.

    `signal` restricts the sample to one family, which is what the proposal
    layer does when it wants to test a specific hypothesis about an
    environment. When it is not given, the family is drawn from the ones the
    data can express, so the budget is not spent on families that cannot fire.
    """
    allowed = expressible_signals(data_kind)
    if signal is not None and signal not in allowed:
        raise ProposalError(
            "signal %r cannot be expressed from %s data (expressible: %s)"
            % (signal, data_kind, ", ".join(allowed))
        )
    spec = {
        "signal": signal or rng.choice(sorted(allowed)),
        "filter": rng.choice(sorted(RULES["filter"])),
        "sizing": rng.choice(sorted(RULES["sizing"])),
        "exit": rng.choice(sorted(RULES["exit"])),
    }
    params = {}
    for name, (lo, hi) in required_params(spec).items():
        if name in ("signal.lookback", "signal.range_bars", "signal.trend_bars",
                    "signal.bars", "signal.wallets", "signal.minutes", "filter.bars"):
            params[name] = rng.randint(int(round(lo)), int(round(hi)))
        else:
            params[name] = rng.uniform(lo, hi)
    spec["params"] = params
    validate_strategy(spec)
    return spec


class ProposalLayer:
    """Connects the regime layer to the backtester, for real."""

    def __init__(self, book, registry, *, seed=42, fee_bps=10.0, slippage_bps=5.0,
                 external_evidence=None, data_kind="ohlcv"):
        self.book = book
        self.registry = registry
        self.seed = int(seed)
        self.fee_bps = float(fee_bps)
        self.slippage_bps = float(slippage_bps)
        # Evidence the engine does not own (red-team fixtures, as-of universe,
        # the search's candidate distribution). Absent means the corresponding
        # veto fires, which is correct: a missing check is a refusal.
        self.external_evidence = dict(external_evidence or {})
        # What the supplied data can express. Sampling a family the data cannot
        # express wastes the budget and manufactures a fake veto rate.
        self.data_kind = data_kind
        self.expressible = expressible_signals(data_kind)
        self.skipped_families = sorted(set(RULES["signal"]) - set(self.expressible))
        self.rng = random.Random(self.seed)

    def propose_for_pooled_environment(self, key, occurrences, *, samples=8,
                                       min_trades=5, record_outcome=True):
        """Propose and backtest for ONE environment across ALL its occurrences.

        WHY THIS EXISTS (v5 fix 2, applied to the backtest)
        ---------------------------------------------------
        `propose_for_environment` measures a genome on a single contiguous
        segment. Measured on real data, the environment that PASSED the pooled
        gate (`1h:r-86997d69`, 22 pooled days, Wilson 0.601) had its longest
        single occurrence at only 144 bars, and no sampled genome produced the
        5 trades needed to score there. So the gate said "this environment has
        an edge" and the proposal layer said "I cannot measure it" -- the same
        evidence-window tension, one layer down.

        The fix is the same argument the gate already uses: an environment's
        history is the union of its occurrences, across symbols and across
        time. A genome is backtested on each occurrence and the daily episodes
        are POOLED, so the evidence handed to the veto set is the environment's
        real evidence rather than one short slice of it.

        `occurrences` is a list of ``(symbol, bars, start, end)``. Returns the
        same shape as `propose_for_environment`, plus the pooling detail.
        """
        if not isinstance(key, RegimeKey):
            raise ProposalError("key must be a RegimeKey")
        occurrences = [o for o in occurrences if o[3] - o[2] >= 60]
        if not occurrences:
            return {
                "regime": str(key),
                "approved": False,
                "reason": "no occurrence long enough to backtest",
                "proposals": [],
            }

        proposals = []
        for _ in range(samples):
            spec = sample_spec(self.rng, data_kind=self.data_kind)
            pooled_episodes = []
            total_trades = 0
            total_return = 0.0
            worst_dd = 0.0
            wins = 0
            rug_exposure = 0
            bars_evaluated = 0
            measured_on = []
            for symbol, bars, start, end in occurrences:
                try:
                    result = engine_evaluate(
                        spec, bars, start, end, self.fee_bps, self.slippage_bps
                    )
                except (ValueError, KeyError):
                    continue
                total_trades += result["trade_count"]
                total_return += result["net_return"]
                worst_dd = max(worst_dd, result["max_drawdown"])
                wins += result["win_rate"] * result["trade_count"]
                rug_exposure += result.get("rug_exposure", 0)
                bars_evaluated += result.get("bars_evaluated", 0)
                # Pool the daily episodes, tagging each with its symbol so the
                # gate's duplicate check still sees independent observations.
                for episode in result.get("episodes", []) or []:
                    row = dict(episode)
                    row["_symbol"] = symbol
                    pooled_episodes.append(row)
                measured_on.append(symbol)

            if total_trades < min_trades:
                continue

            # The pooled result is what the veto set judges. `net_return` is
            # the SUM across occurrences, which is the honest aggregate for a
            # strategy that would have been traded in each of them.
            #
            # Every field `bt.verdict.validate_report` requires is present, so
            # the pooled report is a real report and not a partial dict that
            # would be rejected downstream.
            pooled_result = {
                "net_return": total_return,
                "trade_count": total_trades,
                "max_drawdown": worst_dd,
                "win_rate": (wins / total_trades) if total_trades else 0.0,
                "rug_exposure": rug_exposure,
                "bars_evaluated": bars_evaluated,
                "episodes": pooled_episodes,
            }
            # Imported here, not at module scope: `learning.training` imports
            # this module, so a top-level import would be circular.
            from learning.training import build_evidence

            packet = build_evidence(
                pooled_result, fee_bps=self.fee_bps,
                slippage_bps=self.slippage_bps, external=self.external_evidence,
            )
            scored = score_genome(
                spec, packet,
                fee_bps=self.fee_bps, slippage_bps=self.slippage_bps,
                red_team=packet.get("red_team"),
                survivorship=packet.get("survivorship"),
                pbo=packet.get("pbo"),
                neighbors=packet.get("neighbors"),
                dsr=packet.get("deflated_sharpe"),
                monte_carlo=packet.get("monte_carlo"),
                retention=packet.get("retention"),
            )
            proposals.append(
                {
                    "spec": spec,
                    "status": scored["status"],
                    "failed_vetoes": scored["failed_vetoes"],
                    "score": (scored.get("composite") or {}).get("score"),
                    "trade_count": total_trades,
                    "net_return": round(total_return, 6),
                    "max_drawdown": round(worst_dd, 6),
                    "win_rate": round(pooled_result["win_rate"], 6),
                    "pooled_days": len(pooled_episodes),
                    "occurrences": len(measured_on),
                    "measured_on": sorted(set(measured_on)),
                }
            )

        if not proposals:
            return {
                "regime": str(key),
                "approved": False,
                "reason": (
                    "no sampled genome produced %d trades across %d pooled "
                    "occurrences" % (min_trades, len(occurrences))
                ),
                "proposals": [],
                "occurrences": len(occurrences),
            }

        scored_only = [p for p in proposals if p["score"] is not None]
        if not scored_only:
            return {
                "regime": str(key),
                "approved": False,
                "reason": "every proposal was vetoed in this environment",
                "proposals": proposals,
                "veto_reasons": _veto_counts(proposals),
                "occurrences": len(occurrences),
            }

        scored_only.sort(key=lambda p: -p["score"])
        best = scored_only[0]
        strategy_id = "prop-%s-%s" % (key.timeframe, _short_hash(best["spec"]))
        if record_outcome:
            self.registry.record_outcome(
                key, strategy_id, best["net_return"], generation=0, spec=best["spec"]
            )
        self.book.set_strategy_summary(
            key,
            "%s: %s, composite %.3f, %d trades over %d occurrences, net %.4f"
            % (strategy_id, best["spec"]["signal"], best["score"],
               best["trade_count"], best["occurrences"], best["net_return"]),
        )
        return {
            "regime": str(key),
            "regime_name": self.book.name_of(key),
            "approved": True,
            "strategy_id": strategy_id,
            "weight": self.registry.weight_of(key, strategy_id),
            "best": best,
            "proposals": proposals,
            "veto_reasons": _veto_counts(proposals),
            "occurrences": len(occurrences),
            "pooled": True,
        }

    def propose_for_environment(self, key, bars, segment, *, samples=8,
                                min_trades=5):
        """Propose and backtest strategies for ONE environment.

        `segment` is ``(start, end)`` — the slice of `bars` where this
        environment prevailed. The backtest runs on that slice only.

        Returns a dict with the proposals, the best one, and whether it was
        approved. An environment where nothing works returns
        ``approved: False`` with the reason, which is a real result.
        """
        if not isinstance(key, RegimeKey):
            raise ProposalError("key must be a RegimeKey")
        start, end = segment
        if end - start < 60:
            return {
                "regime": str(key),
                "approved": False,
                "reason": "segment too short to backtest (%d bars)" % (end - start),
                "proposals": [],
            }

        proposals = []
        for _ in range(samples):
            spec = sample_spec(self.rng, data_kind=self.data_kind)
            try:
                result = engine_evaluate(
                    spec, bars, start, end, self.fee_bps, self.slippage_bps
                )
            except (ValueError, KeyError):
                continue
            if result["trade_count"] < min_trades:
                continue
            # Build the FULL evidence packet. Passing the bare backtest result
            # made every evidence-dependent veto fire, so nothing could ever be
            # approved — the same wiring bug as in the training round.
            from learning.training import build_evidence

            packet = build_evidence(
                result, fee_bps=self.fee_bps, slippage_bps=self.slippage_bps,
                external=self.external_evidence,
            )
            scored = score_genome(
                spec, packet,
                fee_bps=self.fee_bps, slippage_bps=self.slippage_bps,
                red_team=packet.get("red_team"),
                survivorship=packet.get("survivorship"),
                pbo=packet.get("pbo"),
                neighbors=packet.get("neighbors"),
                dsr=packet.get("deflated_sharpe"),
                monte_carlo=packet.get("monte_carlo"),
                retention=packet.get("retention"),
            )
            proposals.append(
                {
                    "spec": spec,
                    "status": scored["status"],
                    "failed_vetoes": scored["failed_vetoes"],
                    "score": (scored.get("composite") or {}).get("score"),
                    "trade_count": result["trade_count"],
                    "net_return": round(result["net_return"], 6),
                    "max_drawdown": round(result["max_drawdown"], 6),
                    "win_rate": round(result["win_rate"], 6),
                }
            )

        if not proposals:
            return {
                "regime": str(key),
                "approved": False,
                "reason": "no sampled genome produced %d trades in this environment"
                % min_trades,
                "proposals": [],
            }

        # Rank by the engine's composite, never by raw return.
        scored_only = [p for p in proposals if p["score"] is not None]
        if not scored_only:
            return {
                "regime": str(key),
                "approved": False,
                "reason": "every proposal was vetoed in this environment",
                "proposals": proposals,
                "veto_reasons": _veto_counts(proposals),
            }

        scored_only.sort(key=lambda p: -p["score"])
        best = scored_only[0]

        # Approve at LOW weight. This is a research state, not a promotion.
        strategy_id = "prop-%s-%s" % (key.timeframe, _short_hash(best["spec"]))
        # The spec is stored with the outcome (v5 fix 3), so the monthly review
        # can re-backtest the real genome instead of reporting that it cannot
        # find it.
        self.registry.record_outcome(
            key, strategy_id, best["net_return"], generation=0, spec=best["spec"]
        )
        self.book.set_strategy_summary(
            key,
            "%s: %s, composite %.3f, %d trades, net %.4f"
            % (strategy_id, best["spec"]["signal"], best["score"],
               best["trade_count"], best["net_return"]),
        )

        return {
            "regime": str(key),
            "regime_name": self.book.name_of(key),
            "approved": True,
            "strategy_id": strategy_id,
            "weight": self.registry.weight_of(key, strategy_id),
            "best": best,
            "proposals": proposals,
            "veto_reasons": _veto_counts(proposals),
        }

    def propose_all(self, bars, segments, *, samples=8):
        """Run the proposal sequence for every environment in `segments`.

        `segments` is the output of `evo.regime_search.regime_segments`.
        Returns one result per environment, plus a summary.
        """
        results = []
        for key, start, end in segments:
            results.append(
                self.propose_for_environment(
                    key, bars, (start, end), samples=samples
                )
            )
        approved = [r for r in results if r.get("approved")]
        return {
            "environments": len(results),
            "approved": len(approved),
            "results": results,
            "data_kind": self.data_kind,
            "expressible_families": list(self.expressible),
            # Reported, not hidden: a family the data cannot express is a data
            # gap, and the reader must be able to see that it was skipped
            # rather than conclude the family was tested and failed.
            "skipped_families": self.skipped_families,
            "summary": {
                "approved_regimes": [r["regime"] for r in approved],
                "rejected_regimes": [r["regime"] for r in results if not r.get("approved")],
            },
        }


def _veto_counts(proposals):
    counts = {}
    for p in proposals:
        for name in p.get("failed_vetoes", []):
            counts[name] = counts.get(name, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def _short_hash(spec):
    import hashlib
    import json

    blob = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:8]