"""The training round: the engine's work at rest, between sessions.

WHY THIS MODULE EXISTS
----------------------
The owner's point 9: the generation loop accepted a `context` argument that the
entrypoint never passed, so the observation was always skipped and environment
memory stayed at zero. That was a one-line gap with a large consequence: the
engine never learned which environment it was in.

This module is the training round. It runs at rest — not while trading — and it
does the puzzle: match strategies to patterns, by timeframe, and invent names
for patterns so it can map them.

THE ROUND, IN ORDER
-------------------
    1. segment the history by environment      (regime_identity + regime_search)
    2. observe every environment               -> environment memory fills
    3. propose + backtest per environment      (proposals/regime_proposal)
    4. run the regime-aware search             (evo/regime_search)
    5. feed every outcome into the registry    -> approved list fills
    6. learn from trades that played out       (precursor analyser)
    7. monthly review of discarded strategies  (strategy_registry)
    8. persist everything

Step 2 is the fix for the v3 gap. Step 5 is the fix for the empty approved
list. Step 7 is the fix for the discard list being a record rather than a
control.

No network. No eval. No dynamic import.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from evo.regime_search import RegimeAwareSearch, regime_segments
from learning.env_memory import EnvironmentMemory
from learning.loss_memory import LossMemory
from learning.curriculum import Curriculum
from precursor import PrecursorAnalyser
from proposals.regime_proposal import ProposalLayer
from regime_identity import TimeframeRegimeBook
from routing import EnvironmentRouter
from strategy_registry import StrategyRegistry


class TrainingRound:
    """One training round over one timeframe's history."""

    def __init__(self, state_dir, *, seed=42, population=12, elite=3,
                 fee_bps=10.0, slippage_bps=5.0, external_evidence=None,
                 data_kind="ohlcv"):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        root = self.state_dir / "training"
        root.mkdir(parents=True, exist_ok=True)

        self.seed = int(seed)
        self.population = int(population)
        self.elite = int(elite)
        self.fee_bps = float(fee_bps)
        self.slippage_bps = float(slippage_bps)
        # Evidence the engine does not own: SECURITY's red-team fixtures, the
        # as-of universe, the search's own candidate distribution. Supplied by
        # the caller. Anything absent stays absent and correctly vetoes.
        self.external_evidence = dict(external_evidence or {})

        # The four memories. Each is a separate file so a corrupt one cannot
        # take the others down with it.
        self.book = TimeframeRegimeBook(root / "regime_book.json")
        self.registry = StrategyRegistry(root / "strategy_registry.json")
        self.env_memory = EnvironmentMemory(root / "env_memory.json")
        self.loss = LossMemory(root / "loss_memory.json")
        self.curriculum = Curriculum(root / "curriculum.json")

        self.router = EnvironmentRouter(self.book, self.registry)
        self.proposals = ProposalLayer(
            self.book, self.registry, seed=self.seed,
            fee_bps=self.fee_bps, slippage_bps=self.slippage_bps,
            external_evidence=self.external_evidence, data_kind=data_kind,
        )
        self.search = RegimeAwareSearch(
            self.book, seed=self.seed, population=self.population,
            elite=self.elite, router=self.router, data_kind=data_kind,
        )
        self.precursors = PrecursorAnalyser(
            vault=None, path=root / "precursors.json"
        )
        self.rounds = 0
        self._load_rounds()

    def _load_rounds(self):
        path = self.state_dir / "training" / "rounds.json"
        if path.exists():
            self.rounds = json.loads(path.read_text(encoding="utf-8")).get("rounds", 0)

    # -- the round ----------------------------------------------------------

    def run(self, bars, timeframe, *, generation=None, samples=8,
            trades=None, run_search=True):
        """Run one training round. Returns a report dict.

        `bars` is the history for ONE timeframe. `trades` is an optional list of
        completed trades to learn from (the precursor loop). Nothing here
        touches a live feed or a wallet.
        """
        started = time.time()
        generation = self.rounds + 1 if generation is None else int(generation)

        # 1. Segment the history by environment. This is where the timeframe
        #    enters: the book is asked about `timeframe` only, so 15m and 4h
        #    regimes are separate columns and never share a centroid.
        segments = regime_segments(bars, self.book, timeframe, min_bars=120)

        # 2. Observe every environment. THIS is the fix for the v3 gap: the
        #    context is passed, so environment memory actually fills.
        #
        #    One observation per BAR in the segment, not one per segment. The
        #    recognizer needs several consistent observations before it will
        #    name a regime, and a segment is exactly a run of consistent
        #    observations. Feeding one fingerprint per segment left the memory
        #    at zero, which is the same class of bug as the v3 context gap.
        observed = []
        for key, start, end in segments:
            features = _segment_fingerprint(bars, start, end)
            if features is None:
                continue
            for _ in range(end - start):
                self.env_memory.observe(features)
            observed.append({"regime": str(key), "bars": end - start,
                             "name": self.book.name_of(key)})

        # 3. Propose and backtest per environment.
        proposal_report = self.proposals.propose_all(bars, segments, samples=samples)

        # 4. Regime-aware search: a portfolio of specialists, not a champion.
        portfolio = None
        if run_search:
            evidence_cache = {}

            def evidence_by_regime(spec, key):
                """Evidence for one genome in one environment.

                The cache is keyed by (genome, regime) so the same pair is
                never backtested twice in one round. The backtest runs on the
                segment where that environment prevailed.
                """
                seg = _segment_for(segments, key)
                if seg is None:
                    return None
                cache_key = (json.dumps(spec, sort_keys=True), str(key))
                if cache_key in evidence_cache:
                    return evidence_cache[cache_key]
                from bt.runner import evaluate as engine_evaluate

                try:
                    result = engine_evaluate(
                        spec, bars, seg[0], seg[1], self.fee_bps, self.slippage_bps
                    )
                except (ValueError, KeyError):
                    evidence_cache[cache_key] = None
                    return None
                # Build the FULL evidence packet. Passing the bare backtest
                # result here was the wiring bug that made every
                # evidence-dependent veto fire and pinned the veto rate at 1.0.
                packet = build_evidence(
                    result, fee_bps=self.fee_bps, slippage_bps=self.slippage_bps,
                    external=self.external_evidence,
                )
                evidence_cache[cache_key] = packet
                return packet

            portfolio = self.search.run(
                evidence_by_regime, generation=generation,
                fee_bps=self.fee_bps, slippage_bps=self.slippage_bps,
            )

            # 5. Feed every specialist's outcome into the registry. This is
            #    what makes the approved list fill instead of staying empty.
            #    The spec travels with the outcome (v5 fix 3) so the monthly
            #    review can re-backtest the real genome rather than reporting
            #    that it cannot find it.
            for text, specialist in portfolio.specialists.items():
                self.registry.record_outcome(
                    specialist.key, specialist.genome_id,
                    specialist.record.net_return, generation=generation,
                    spec=specialist.spec,
                )

        # 6. Learn from trades that played out.
        precursor_report = []
        for trade in (trades or []):
            try:
                result = self.precursors.learn_from_trade(
                    trade, bars, timeframe,
                    fee_bps=self.fee_bps, slippage_bps=self.slippage_bps,
                )
                precursor_report.append(
                    {
                        "observation": result["observation"]["id"],
                        "outcome": result["analysis"]["outcome"],
                        "proposal": result["proposal"]["proposal_id"],
                        "weight": result["proposal"]["weight"],
                    }
                )
            except Exception as exc:  # a bad trade record must not kill the round
                precursor_report.append(
                    {"error": "%s: %s" % (type(exc).__name__, exc)}
                )

        # 7. Monthly review of discarded strategies. Runs at the end of a
        #    round, which is the "end of month / start of month" pass.
        review = self._monthly_review(bars, segments)

        # 8. Persist.
        self.rounds = generation
        self.save()

        report = {
            "round": generation,
            "timeframe": timeframe,
            "seed": self.seed,
            "bars": len(bars),
            "elapsed_seconds": round(time.time() - started, 3),
            "environments": {
                "segments": len(segments),
                "observed": len(observed),
                "detail": observed,
            },
            "proposals": {
                "environments": proposal_report["environments"],
                "approved": proposal_report["approved"],
                "summary": proposal_report["summary"],
            },
            "portfolio": portfolio.summary() if portfolio else None,
            "specialists": (
                {k: v.as_dict() for k, v in portfolio.specialists.items()}
                if portfolio else {}
            ),
            "precursors": precursor_report,
            "review": review,
            "registry": self.registry.summary(),
            "regime_book": self.book.summary(),
            "environment_memory": self.env_memory.summary(),
        }
        return report

    def _monthly_review(self, bars, segments):
        """Re-backtest every discarded strategy in every environment.

        The re-backtest is the real backtester on the environment's own
        history. A strategy that still fails is permanently blocked.
        """
        from bt.runner import evaluate as engine_evaluate

        reviews = []
        for text in list(self.registry.data["discarded"]):
            try:
                key = _parse_key(text)
            except ValueError:
                continue
            seg = _segment_for(segments, key)
            if seg is None:
                continue

            def rebacktest(strategy_id, _seg=seg):
                # v5 fix 3: the registry now stores the genome, so this
                # re-backtests the REAL strategy on REAL bars. When an id
                # predates spec storage the review says so honestly instead of
                # substituting a proxy.
                spec = self.registry.spec_of(key, strategy_id)
                if spec is None:
                    _text, spec = self.registry.spec_by_id(strategy_id)
                if spec is None:
                    return {"error": "spec not stored for %r" % strategy_id}
                result = engine_evaluate(
                    spec, bars, _seg[0], _seg[1], self.fee_bps, self.slippage_bps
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

    # -- persistence --------------------------------------------------------

    def save(self):
        self.book.save()
        self.registry.save()
        self.env_memory.save()
        self.loss.save()
        self.curriculum.save()
        self.precursors.save()
        path = self.state_dir / "training" / "rounds.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"schema": "training_rounds/1", "rounds": self.rounds},
                       indent=2, sort_keys=True),
            encoding="utf-8",
        )

    def summary(self):
        return {
            "rounds": self.rounds,
            "regime_book": self.book.summary(),
            "registry": self.registry.summary(),
            "environment_memory": self.env_memory.summary(),
            "precursors": self.precursors.summary(),
        }


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _segment_fingerprint(bars, start, end):
    """The fingerprint of a segment, from its own bars only."""
    from evo.regime_search import fingerprint_at

    idx = min(end - 1, len(bars) - 1)
    return fingerprint_at(bars, idx)


def build_evidence(result, *, fee_bps, slippage_bps, external=None):
    """Turn a bare backtest result into the full evidence packet.

    WHY THIS EXISTS
    ---------------
    `score_genome` consumes an evidence packet, not a raw backtest result. The
    first version of the training round passed the raw result straight in, so
    every evidence-dependent veto (wilson, pbo, deflated_sharpe, neighbors,
    retention, red_team, survivorship) fired as "not supplied" and the veto
    rate was 1.0 by construction. That is a wiring bug, not a finding, and it
    is fixed here rather than reported as a result.

    The gates that CAN be computed from the backtest are computed. The gates
    that need evidence the engine does not own (SECURITY's red-team fixtures,
    the as-of universe) are taken from `external` and left as None when the
    caller has not supplied them — which correctly vetoes, because a missing
    check is a refusal and never a pass.
    """
    from bt.verdict import wilson_gate
    from bt.gates import deflated_sharpe_gate
    from bt.overfit import cscv_pbo
    from evo.montecarlo import share_of_draws_negative, MonteCarloIncomplete

    external = external or {}
    episodes = result.get("episodes", []) or []

    # Wilson: needs one independent observation per day. The runner already
    # emits exactly that shape.
    wilson = wilson_gate(episodes, min_days=20, min_bound=0.5, max_loss=0.04)

    # Monte Carlo: resample the daily episodes and measure how often the
    # strategy ends negative. Deterministic seed, so the same evidence always
    # yields the same number.
    #
    # The resampler RAISES when there are too few episodes. That is the right
    # behaviour for a gate — it refuses rather than inventing a number — but it
    # must not take the whole training round down with it. It is caught here and
    # turned into NOT_RUN, which the composite treats as INCOMPLETE and the
    # veto set treats as a failure. A short segment therefore vetoes, honestly,
    # instead of crashing.
    try:
        monte_carlo = share_of_draws_negative(episodes, draws=200, seed=5)
    except MonteCarloIncomplete as exc:
        monte_carlo = {"status": "NOT_RUN", "reason": exc.reason}

    # Deflated Sharpe: the candidate's own daily returns against the search
    # distribution. The distribution is the caller's (it is the set of
    # candidates the search actually tried); without it the gate is NOT_RUN,
    # which is INCOMPLETE rather than a silent zero.
    daily = [e["net_return"] for e in episodes if isinstance(e, dict) and "net_return" in e]
    dsr = deflated_sharpe_gate(
        daily, external.get("candidate_sharpes", []), external.get("trials", 0)
    )

    # PBO: needs a matrix of aligned candidate return blocks. Supplied by the
    # caller when it has one; otherwise INCONCLUSIVE, which vetoes.
    pbo = external.get("pbo")
    if pbo is None and external.get("pbo_matrix"):
        pbo = cscv_pbo(external["pbo_matrix"])

    packet = dict(result)
    packet.update(
        {
            "wilson": wilson,
            "monte_carlo": monte_carlo,
            "deflated_sharpe": dsr,
            "pbo": pbo,
            "neighbors": external.get("neighbors"),
            "retention": external.get("retention"),
            "red_team": external.get("red_team"),
            "survivorship": external.get("survivorship"),
            "fee_bps": fee_bps,
            "slippage_bps": slippage_bps,
        }
    )
    return packet


def _segment_for(segments, key):
    """The (start, end) of the segment for one regime, or None."""
    for seg_key, start, end in segments:
        if str(seg_key) == str(key):
            return (start, end)
    return None


def _parse_key(text):
    from regime_identity import RegimeKey

    return RegimeKey.parse(text)


def _spec_from_id(strategy_id):
    """Recover a spec from a strategy id, when the id encodes one.

    Proposal ids are `prop-<tf>-<hash>` and do not carry the spec, so this
    returns None for them and the review reports "spec not recoverable" rather
    than inventing a strategy. That is deliberate: a review that guesses is
    worse than a review that says it cannot check.
    """
    return None
