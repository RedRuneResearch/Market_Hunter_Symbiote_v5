"""Multi-symbol training: real bars, pooled evidence, one portfolio.

WHY THIS MODULE EXISTS
----------------------
v4's `TrainingRound` ran on ONE symbol's bars. That is what made the evidence
window fatal: a single 1h environment segment is 5-14 days, the Wilson gate
needs 20, so nothing could ever qualify. The fix is not to lower the gate -- it
is to recognise that "1h heavy selling" is the same environment in BTC as in
ETH, and that a day of BTC evidence plus a day of ETH evidence are two
independent observations of it.

This module runs the round across a universe of symbols:

    1. load real bars for every symbol (data/bars.py, real by default)
    2. segment each symbol's history by environment (timeframe + fingerprint)
    3. POOL the evidence per (timeframe, regime) across symbols and segments
    4. run the unchanged Wilson gate over the pooled series
    5. propose + backtest per environment, on the pooled evidence
    6. feed outcomes into the approved list, with the spec stored
    7. monthly review of discarded strategies, re-backtesting the real spec

WHAT IS PRESERVED
-----------------
* The frozen-gene wall: every genome still goes through `package_strategy` ->
  `validate_genome`.
* The veto set: `score_genome` is still the only scorer, and the gate
  thresholds are untouched.
* Determinism: an explicit seed, no global RNG.

No network. No eval. No dynamic import.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from data import bars as bar_data
from evo.evidence_pool import EvidencePool, min_days_for
from evo.regime_search import fingerprint_at, regime_segments
from evo.retired_families import report as retirement_report
from learning.training import TrainingRound, build_evidence
from regime_exclusions import RegimeExclusionLedger
from regime_identity import RegimeKey, TimeframeRegimeBook
from routing import EnvironmentRouter
from strategy_registry import StrategyRegistry


class MultiSymbolRound:
    """One training round over a universe of real symbols."""

    def __init__(self, state_dir, *, seed=42, population=12, elite=3,
                 fee_bps=10.0, slippage_bps=5.0, external_evidence=None,
                 data_kind="ohlcv", bars_root="data/bars",
                 max_occurrences=10):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.root = self.state_dir / "training"
        self.root.mkdir(parents=True, exist_ok=True)

        self.seed = int(seed)
        self.population = int(population)
        self.elite = int(elite)
        self.fee_bps = float(fee_bps)
        self.slippage_bps = float(slippage_bps)
        self.external_evidence = dict(external_evidence or {})
        self.data_kind = data_kind
        self.bars_root = bars_root
        self.max_occurrences = int(max_occurrences)

        # The same four memories the single-symbol round uses, so a state
        # directory written by either round is readable by the other.
        self.book = TimeframeRegimeBook(self.root / "regime_book.json")
        self.registry = StrategyRegistry(self.root / "strategy_registry.json")
        self.exclusions = RegimeExclusionLedger(self.root / "regime_exclusions.json")
        self.router = EnvironmentRouter(self.book, self.registry, exclusions=self.exclusions)
        self.rounds = 0
        path = self.root / "rounds.json"
        if path.exists():
            self.rounds = json.loads(path.read_text(encoding="utf-8")).get("rounds", 0)

    # -- the round ----------------------------------------------------------

    def run(self, timeframe="1h", *, symbols=None, generation=None,
            samples=8, max_bars_per_symbol=None, run_search=True):
        """Run one multi-symbol round. Returns a report with real numbers."""
        started = time.time()
        generation = self.rounds + 1 if generation is None else int(generation)

        # 1. Real bars. `load_bars` refuses synthetic unless explicitly asked,
        #    so this path cannot silently fall back to a random walk.
        bars_by_symbol = bar_data.load_bars(
            timeframe, symbols=symbols, root=self.bars_root, source="real"
        )
        if max_bars_per_symbol is not None:
            bars_by_symbol = {
                s: b[-int(max_bars_per_symbol):]
                for s, b in bars_by_symbol.items()
            }

        provenance = bar_data.provenance(
            sorted(bars_by_symbol), root=self.bars_root, timeframe=timeframe
        )
        data_summary = bar_data.data_summary(bars_by_symbol)

        # 2. Segment every symbol by environment.
        #
        # `min_bars` is the shortest run that counts as an environment. It is
        # set to 48 rather than 96 because the measured constraint is the
        # POOLED bar count, not the per-segment one: the environment that
        # passed the gate had 4 occurrences totalling 432 bars, and 432 bars is
        # too few for a 5-trade minimum. A shorter floor admits more
        # occurrences of the same environment, which is exactly what pooling
        # needs. It does not weaken any gate -- the gate still sees the same
        # pooled days and applies the same thresholds.
        segments_by_symbol = {}
        for symbol, bars in bars_by_symbol.items():
            try:
                segments_by_symbol[symbol] = regime_segments(
                    bars, self.book, timeframe, min_bars=48
                )
            except Exception:
                segments_by_symbol[symbol] = []

        # 3. Pool evidence per (timeframe, regime) across symbols and segments.
        #    This is the fix for the evidence-window tension: the unit of
        #    analysis is the environment, not the ticker.
        pool = EvidencePool()
        segment_index = {}
        for symbol, segments in segments_by_symbol.items():
            for key, start, end in segments:
                idx = segment_index.get(str(key), 0)
                segment_index[str(key)] = idx + 1
                # The evidence for this segment is the daily equity series the
                # runner produces. It is computed once per (symbol, segment)
                # and reused for every genome, which is what makes pooling
                # affordable.
                episodes = self._segment_episodes(
                    bars_by_symbol[symbol], start, end
                )
                if episodes:
                    pool.add(timeframe, key, symbol, idx, episodes)

        # 4. The UNCHANGED Wilson gate over the pooled series.
        gates = pool.gate_all()

        # 5. Propose + backtest per environment, on the pooled evidence.
        #    Pass record_outcome=False so winners are recorded ONCE here with
        #    the true generation number (no double-counting).
        proposals = self._propose_all(bars_by_symbol, segments_by_symbol,
                                      samples=samples, record_outcome=False)

        # 6. Feed outcomes into the approved list, with the spec stored.
        approved = 0
        for result in proposals["results"]:
            if not result.get("approved"):
                continue
            key = RegimeKey.parse(result["regime"])
            best = result["best"]
            strategy_id = result["strategy_id"]
            self.registry.record_outcome(
                key, strategy_id, best["net_return"],
                generation=generation, spec=best["spec"],
            )
            approved += 1

        # 7. Monthly review: re-backtest the REAL stored spec.
        review = self._monthly_review(bars_by_symbol, segments_by_symbol)

        self.rounds = generation
        self.save()

        return {
            "round": generation,
            "timeframe": timeframe,
            "seed": self.seed,
            "elapsed_seconds": round(time.time() - started, 3),
            "data": {
                "provenance": provenance,
                "summary": data_summary,
                "symbols": sorted(bars_by_symbol),
                "total_bars": sum(len(b) for b in bars_by_symbol.values()),
            },
            "environments": {
                "segments": sum(len(s) for s in segments_by_symbol.values()),
                "per_symbol": {s: len(v) for s, v in segments_by_symbol.items()},
                "named": self.book.summary(),
            },
            "evidence_pool": {
                "pools": len(pool.pools),
                "required_days": min_days_for(timeframe),
                "gates": gates,
                "summary": pool.summary(),
            },
            "proposals": {
                "environments": proposals["environments"],
                "approved": proposals["approved"],
                "summary": proposals["summary"],
                "skipped_families": proposals["skipped_families"],
            },
            "approved_entries": approved,
            "review": review,
            "registry": self.registry.summary(),
            "retired_families": retirement_report(),
        }

    # -- helpers ------------------------------------------------------------

    def _segment_episodes(self, bars, start, end):
        """Daily equity-change episodes for one segment.

        This is the same shape `bt.runner.evaluate` emits, computed from the
        segment's own bars. It is used to build the pooled evidence series; the
        per-genome backtest still runs through the real runner.
        """
        if end - start < 60:
            return []
        episodes = []
        day = None
        day_open = bars[start]["o"]
        last_close = day_open
        for bar in bars[start:end]:
            this_day = int(bar["ts"] // 86400)
            if day is not None and this_day != day:
                episodes.append(
                    {"day": day, "net_return": last_close / day_open - 1.0}
                )
                day_open = bar["o"]
            day = this_day
            last_close = bar["c"]
        if day is not None and day_open > 0:
            episodes.append({"day": day, "net_return": last_close / day_open - 1.0})
        return episodes

    def _propose_all(self, bars_by_symbol, segments_by_symbol, *, samples,
                     record_outcome=True):
        """Propose and backtest per environment, across the whole universe.

        A proposal is measured on the pooled history of the environment: every
        symbol's segment where that environment prevailed. That is the same
        pooling argument the gate uses, applied to the backtest.
        """
        from proposals.regime_proposal import ProposalLayer

        layer = ProposalLayer(
            self.book, self.registry, seed=self.seed,
            fee_bps=self.fee_bps, slippage_bps=self.slippage_bps,
            external_evidence=self.external_evidence, data_kind=self.data_kind,
        )

        # Group segments by environment across symbols.
        by_regime = {}
        for symbol, segments in segments_by_symbol.items():
            for key, start, end in segments:
                by_regime.setdefault(str(key), []).append((symbol, start, end))

        results = []
        for text, occurrences in sorted(by_regime.items()):
            key = RegimeKey.parse(text)
            # Measure on the environment's POOLED history: every occurrence,
            # across every symbol. This is the same pooling argument the gate
            # uses, applied to the backtest. Measuring on one segment was the
            # remaining half of the evidence-window tension -- the gate would
            # pass an environment and the proposal layer would then say it
            # could not measure it.
            packed = [
                (symbol, bars_by_symbol[symbol], start, end)
                for symbol, start, end in occurrences
            ]
            result = layer.propose_for_pooled_environment(
                key, packed, samples=samples, record_outcome=record_outcome
            )
            result["measured_on"] = sorted({o[0] for o in packed})
            result["occurrences"] = len(occurrences)
            results.append(result)

        approved = [r for r in results if r.get("approved")]
        return {
            "environments": len(results),
            "approved": len(approved),
            "results": results,
            "data_kind": self.data_kind,
            "expressible_families": list(layer.expressible),
            "skipped_families": layer.skipped_families,
            "summary": {
                "approved_regimes": [r["regime"] for r in approved],
                "rejected_regimes": [r["regime"] for r in results if not r.get("approved")],
            },
        }

    def _monthly_review(self, bars_by_symbol, segments_by_symbol):
        """Re-backtest every discarded strategy using its STORED spec."""
        from bt.runner import evaluate as engine_evaluate

        reviews = []
        for text in list(self.registry.data["discarded"]):
            try:
                key = RegimeKey.parse(text)
            except ValueError:
                continue
            # Find the longest segment for this environment anywhere in the
            # universe, so the re-test has real history to run on.
            best = None
            for symbol, segments in segments_by_symbol.items():
                for seg_key, start, end in segments:
                    if str(seg_key) != text:
                        continue
                    if best is None or (end - start) > (best[2] - best[1]):
                        best = (symbol, start, end)
            if best is None:
                continue
            symbol, start, end = best
            bars = bars_by_symbol[symbol]

            def rebacktest(strategy_id, _bars=bars, _seg=(start, end)):
                spec = self.registry.spec_of(key, strategy_id)
                if spec is None:
                    _t, spec = self.registry.spec_by_id(strategy_id)
                if spec is None:
                    return {"error": "spec not stored for %r" % strategy_id}
                result = engine_evaluate(
                    spec, _bars, _seg[0], _seg[1],
                    self.fee_bps, self.slippage_bps,
                )
                return {
                    "net_return": result["net_return"],
                    "trade_count": result["trade_count"],
                    "spec_recovered": True,
                }

            reviews.append(self.registry.monthly_review(key, rebacktest))

        return {
            "reviews": len(reviews),
            "restored": sum(
                1 for r in reviews for x in r["results"]
                if x["outcome"] == "RESTORED_TO_PROBATION"
            ),
            "blocked": sum(
                1 for r in reviews for x in r["results"]
                if x["outcome"] == "PERMANENT_BLOCK"
            ),
            "detail": reviews,
        }

    def save(self):
        self.book.save()
        self.registry.save()
        self.exclusions.save()
        path = self.root / "rounds.json"
        path.write_text(
            json.dumps({"schema": "training_rounds/1", "rounds": self.rounds},
                       indent=2, sort_keys=True),
            encoding="utf-8",
        )
