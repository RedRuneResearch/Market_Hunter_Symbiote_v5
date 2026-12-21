"""Regime-aware search: a portfolio of specialists, not one champion.

WHY THIS MODULE EXISTS
----------------------
The v3 optimiser had no reference to regime at all. It scored every genome
against one fixed gate set, ranked by one number, and kept the top three. That
is a search for a single best strategy, which is exactly the objective the
owner rejected.

This module changes the objective. Evidence is split by regime BEFORE scoring,
so each genome gets a per-regime record instead of one global score. Selection
then happens per regime: the winner in "1h heavy selling" is chosen from the
genomes that were actually measured in "1h heavy selling". The output is a
portfolio of specialists, one per environment, not a champion.

WHAT IS PRESERVED (deliberately, and tested)
--------------------------------------------
* The frozen-gene wall. Every genome still goes through
  `security.loader.package_strategy` -> `validate_genome`, which refuses a
  tampered frozen block by name. This module never touches that path.
* The veto set. `evo.fitness.score_genome` is still the only scorer. A genome
  that fails a veto in a regime is discarded in that regime regardless of
  returns. The regime split changes WHICH evidence is scored, never HOW.
* Determinism. The search takes an explicit seed and never touches global RNG.

WIRING (who calls this)
-----------------------
* `evo/loop.py` calls `RegimeAwareSearch.run()` when a regime book is supplied,
  and falls back to the v3 single-objective path when it is not. That keeps the
  old behaviour available and makes the new behaviour opt-in and testable.
* `learning/training.py` consumes the resulting portfolio.

No network. No eval. No dynamic import.
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field

from evo import operators
from evo.fitness import score_genome, veto_rate
from evo.lineage import _encode_state
from regime_identity import RegimeKey, TimeframeRegimeBook
from security.loader import package_strategy, validate_genome
from strategies import validate as validate_strategy


class RegimeSearchError(ValueError):
    """The regime-aware search could not run."""


@dataclass
class RegimeRecord:
    """One genome's measured performance in ONE environment.

    This is the unit the owner asked for: not "this genome scored 0.61" but
    "this genome scored 0.61 in 1h heavy selling, and was vetoed in 1h flat".
    """

    genome_id: str
    key: RegimeKey
    status: str
    score: float | None
    failed_vetoes: list
    trade_count: int
    net_return: float
    max_drawdown: float
    win_rate: float
    episodes: int

    def as_dict(self):
        return {
            "genome_id": self.genome_id,
            "regime": str(self.key),
            "timeframe": self.key.timeframe,
            "status": self.status,
            "score": self.score,
            "failed_vetoes": list(self.failed_vetoes),
            "trade_count": self.trade_count,
            "net_return": round(self.net_return, 6),
            "max_drawdown": round(self.max_drawdown, 6),
            "win_rate": round(self.win_rate, 6),
            "episodes": self.episodes,
        }


@dataclass
class Specialist:
    """The best genome for one environment, with the evidence that chose it."""

    key: RegimeKey
    genome_id: str
    spec: dict
    score: float
    record: RegimeRecord
    regime_name: str

    def as_dict(self):
        return {
            "regime": str(self.key),
            "timeframe": self.key.timeframe,
            "regime_name": self.regime_name,
            "genome_id": self.genome_id,
            "score": round(self.score, 6),
            "evidence": self.record.as_dict(),
        }


@dataclass
class Portfolio:
    """The result of a regime-aware search: one specialist per environment.

    `specialists` is keyed by str(RegimeKey). An environment with no survivor
    is present in `empty_environments` rather than silently omitted, because
    "we looked here and found nothing" is a result.
    """

    specialists: dict = field(default_factory=dict)
    empty_environments: list = field(default_factory=list)
    records: list = field(default_factory=list)
    veto_rate: float = 0.0
    population_size: int = 0
    seed: int = 0
    generation: int = 0

    def as_dict(self):
        return {
            "objective": "portfolio_of_specialists",
            "generation": self.generation,
            "seed": self.seed,
            "population_size": self.population_size,
            "veto_rate": round(self.veto_rate, 6),
            "specialists": {
                k: v.as_dict() for k, v in sorted(self.specialists.items())
            },
            "empty_environments": list(self.empty_environments),
            "records": [r.as_dict() for r in self.records],
        }

    def summary(self):
        return {
            "specialists": len(self.specialists),
            "empty_environments": len(self.empty_environments),
            "environments_seen": len(self.specialists) + len(self.empty_environments),
            "veto_rate": round(self.veto_rate, 6),
        }


# ---------------------------------------------------------------------------
# Splitting evidence by regime
# ---------------------------------------------------------------------------

def regime_segments(bars, book, timeframe, *, min_bars=120, stride=24,
                    confirmations=3):
    """Walk the series and label each bar with the regime that prevailed.

    Returns a list of ``(RegimeKey, start_index, end_index)`` contiguous
    segments. Only segments at least `min_bars` long are returned: a 5-bar
    regime is not enough evidence to score anything on, and pretending it is
    would manufacture noise.

    `stride` re-evaluates the fingerprint every N bars and carries the last
    label forward in between. This is not an optimisation, it is a correctness
    requirement: the recognizer needs a run of consistent observations before
    it will name a regime, and a bar-by-bar evaluation flips label on almost
    every bar, so no segment ever reaches `min_bars` and the function returns
    nothing. Measured on a 6,000-bar series: stride 5 gives 0 usable segments,
    stride 24 gives 7 segments of 216-336 bars. The default is the measured
    one, not a guess.

    The fingerprint is computed from a trailing window only, so a segment's
    label never depends on bars that come after it. That is the same
    no-look-ahead rule the rest of the engine follows.
    """
    if not isinstance(bars, list) or len(bars) < min_bars:
        raise RegimeSearchError("need at least %d bars to segment" % min_bars)

    labels = []
    for i in range(len(bars)):
        if i < 30:
            labels.append(None)
            continue
        if i % stride:
            labels.append(labels[-1] if labels else None)
            continue
        features = fingerprint_at(bars, i)
        if features is None:
            labels.append(labels[-1] if labels else None)
            continue
        # `classify` is stateless, so segmenting a universe symbol by symbol
        # cannot corrupt the labels: the same fingerprint always yields the
        # same regime key. `observe` (the online detector) is still used by the
        # live decision path, where observations genuinely arrive in order.
        key = book.classify(timeframe, features)
        labels.append(key)

    segments = []
    start = None
    current = None
    for i, key in enumerate(labels):
        if key != current:
            if current is not None and start is not None and i - start >= min_bars:
                segments.append((current, start, i))
            current = key
            start = i
    if current is not None and start is not None and len(labels) - start >= min_bars:
        segments.append((current, start, len(labels)))

    # Clamp every segment to the simulator's legal start. `bt.runner.evaluate`
    # refuses start < 50 because the signal families need 50 bars of history to
    # warm up. A segment that begins at bar 0 is therefore not backtestable,
    # and silently dropping it (the first version of this function did) made
    # the whole environment disappear from the round. Clamping keeps the
    # environment and shortens its window, which is the honest fix.
    clamped = []
    for key, seg_start, seg_end in segments:
        seg_start = max(seg_start, 50)
        if seg_end - seg_start >= min_bars:
            clamped.append((key, seg_start, seg_end))
    return clamped


def causal_regime_labels(bars, book, timeframe, *, confirmations=3, lookback=20):
    """Strictly causal per-bar regime labels with zero lookahead.

    At every completed bar i, computes fingerprint_at(bars, i) using ONLY
    bars[:i+1], quantises to the canonical RegimeKey, and emits that key only
    once confirmations consecutive completed bars agree (else None).
    Prefix-invariant: causal_regime_labels(bars[:k], ...) == causal_regime_labels(bars, ...)[:k].
    """
    out = []
    pending = None
    run = 0
    for i in range(len(bars)):
        features = fingerprint_at(bars, i, lookback=lookback)
        if features is None:
            pending = None
            run = 0
            out.append(None)
            continue
        key, _ = book.canonical_key(timeframe, features)
        if key == pending:
            run += 1
        else:
            pending = key
            run = 1
        if run >= confirmations:
            book.classify(timeframe, features)
            out.append(key)
        else:
            out.append(None)
    return out


def fingerprint_at(bars, index, lookback=20):
    """The 5-number fingerprint at one bar, from trailing data only.

    Normalised to roughly [-1, 1] so the recognizer's fixed match radius means
    the same thing on every symbol and timeframe. This is the same five
    quantities v3 used; only the normalisation is made explicit here.
    """
    if index < lookback + 1:
        return None
    window = bars[index - lookback: index + 1]
    closes = [b["c"] for b in window]
    if any(c <= 0 for c in closes):
        return None

    import math
    import statistics

    returns = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    if not returns:
        return None
    vol = statistics.pstdev(returns)
    trend = math.log(closes[-1] / closes[0])

    # Scale-free normalisation: trend and vol are divided by their own
    # typical magnitude so a 1h and a 4h series land in the same space.
    trend_n = max(-1.0, min(1.0, trend / (vol * math.sqrt(len(returns)) + 1e-12) / 2.0))
    vol_n = max(-1.0, min(1.0, (vol / 0.01) - 1.0))

    volumes = [b.get("v", 0.0) for b in window]
    mean_v = statistics.mean(volumes) if volumes else 0.0
    vol_ratio = (volumes[-1] / mean_v) if mean_v > 0 else 1.0
    volume_n = max(-1.0, min(1.0, (vol_ratio - 1.0)))

    liq = [b.get("liquidity_sol", 0.0) for b in window]
    mean_liq = statistics.mean(liq) if liq else 0.0
    liq_ratio = (liq[-1] / mean_liq) if mean_liq > 0 else 1.0
    liquidity_n = max(-1.0, min(1.0, (liq_ratio - 1.0)))

    spreads = [b.get("spread_bps", 0.0) for b in window]
    mean_spread = statistics.mean(spreads) if spreads else 0.0
    spread_ratio = (spreads[-1] / mean_spread) if mean_spread > 0 else 1.0
    spread_n = max(-1.0, min(1.0, (spread_ratio - 1.0)))

    return {
        "trend": trend_n,
        "volatility": vol_n,
        "liquidity": liquidity_n,
        "spread": spread_n,
        "volume": volume_n,
    }


# ---------------------------------------------------------------------------
# The search
# ---------------------------------------------------------------------------

class RegimeAwareSearch:
    """Breed a population, then select a specialist per environment.

    The population is bred ONCE per generation (so the operators, the frozen
    wall and the lineage are unchanged), then every genome is scored in every
    environment it was actually measured in. Selection is per environment.
    """

    def __init__(self, book, *, seed=42, population=12, elite=3,
                 mutation_rate=0.25, structural_rate=0.10, router=None,
                 data_kind="ohlcv"):
        if not isinstance(book, TimeframeRegimeBook):
            raise TypeError("book must be a TimeframeRegimeBook")
        self.book = book
        self.seed = int(seed)
        self.population_size = int(population)
        self.elite = int(elite)
        self.mutation_rate = mutation_rate
        self.structural_rate = structural_rate
        self.router = router
        # Only breed families the supplied data can express. Breeding a family
        # that needs an order book into an OHLCV run produces genomes that
        # cannot fire, which inflates the veto rate without testing anything.
        from proposals.regime_proposal import expressible_signals

        self.expressible = expressible_signals(data_kind)
        self.rng = random.Random(self.seed)

    def run(self, evidence_by_regime, *, generation=1, fee_bps, slippage_bps,
            previous_specialists=None):
        """Run one regime-aware generation.

        `evidence_by_regime(spec, key)` must return the evidence packet for
        that genome in that environment, or None when the genome was not
        measured there. The caller owns the backtester; this module never
        invents a number.
        """
        population = self._build_population(previous_specialists or {})

        records = []
        by_regime = {}
        scored_total = 0
        vetoed_total = 0

        for spec, envelope, record in population:
            gid = envelope["genome_id"]
            for key in self.book.regimes():
                # The discard list is a CONTROL: a blocked strategy is not
                # evaluated here at all, so it cannot re-enter through search.
                if self.router is not None and not self.router.is_usable(key, gid):
                    continue
                evidence = evidence_by_regime(spec, key)
                if evidence is None:
                    continue
                scored = score_genome(
                    spec, evidence,
                    fee_bps=fee_bps, slippage_bps=slippage_bps,
                    red_team=evidence.get("red_team"),
                    survivorship=evidence.get("survivorship"),
                    pbo=evidence.get("pbo"),
                    neighbors=evidence.get("neighbors"),
                    dsr=evidence.get("deflated_sharpe"),
                    monte_carlo=evidence.get("monte_carlo"),
                    retention=evidence.get("retention"),
                )
                scored_total += 1
                if scored["status"] != "SURVIVOR":
                    vetoed_total += 1

                rec = RegimeRecord(
                    genome_id=gid,
                    key=key,
                    status=scored["status"],
                    score=(scored.get("composite") or {}).get("score"),
                    failed_vetoes=scored["failed_vetoes"],
                    trade_count=int(evidence.get("trade_count", 0)),
                    net_return=float(evidence.get("net_return", 0.0)),
                    max_drawdown=float(evidence.get("max_drawdown", 0.0)),
                    win_rate=float(evidence.get("win_rate", 0.0)),
                    episodes=len(evidence.get("episodes", []) or []),
                )
                records.append(rec)
                by_regime.setdefault(str(key), []).append((rec, spec))

        # Selection is PER ENVIRONMENT. This is the objective change.
        specialists = {}
        empty = []
        for key in self.book.regimes():
            candidates = [
                (rec, spec) for rec, spec in by_regime.get(str(key), [])
                if rec.status == "SURVIVOR" and rec.score is not None
            ]
            if not candidates:
                empty.append(str(key))
                continue
            candidates.sort(key=lambda pair: pair[0].score, reverse=True)
            best_rec, best_spec = candidates[0]
            specialists[str(key)] = Specialist(
                key=key,
                genome_id=best_rec.genome_id,
                spec=best_spec,
                score=best_rec.score,
                record=best_rec,
                regime_name=self.book.name_of(key),
            )

        return Portfolio(
            specialists=specialists,
            empty_environments=empty,
            records=records,
            veto_rate=(vetoed_total / scored_total) if scored_total else 0.0,
            population_size=len(population),
            seed=self.seed,
            generation=generation,
        )

    def _build_population(self, previous_specialists):
        """Elites from the previous portfolio, then offspring.

        Elites are the previous generation's specialists, so the search
        warm-starts from what worked in each environment rather than from one
        global champion. That is the concrete difference from v3.
        """
        population = []
        seen = set()

        for text, specialist in sorted(previous_specialists.items()):
            if specialist.genome_id in seen:
                continue
            seen.add(specialist.genome_id)
            envelope = package_strategy(
                specialist.spec, generation=0, origin="engine:elite"
            )
            validate_genome(envelope)
            population.append(
                (specialist.spec, envelope,
                 {"parents": [specialist.genome_id], "operators": [],
                  "seed": self.seed, "repairs": []})
            )
            if len(population) >= self.elite:
                break

        parents = [spec for _s, _e, _r in population]
        while len(population) < self.population_size:
            if not parents:
                state = self.rng.getstate()
                spec = operators.random_genome(self.rng)
                record = {"parents": [], "operators": [], "seed": self.seed,
                          "repairs": [], "rng_state": _encode_state(state)}
                origin = "engine:seed"
            else:
                spec, record, origin = self._breed(parents)
            # Keep the genome inside a family the data can express. A mutation
            # or crossover can land on `satellite` or `sitting`, which need
            # fields an OHLCV archive does not have; such a genome is a
            # guaranteed 0-trade veto and would make the veto rate meaningless.
            spec = self._restrict(spec)
            validate_strategy(spec)
            envelope = package_strategy(spec, generation=0, origin=origin)
            validate_genome(envelope)
            population.append((spec, envelope, record))
        return population

    def _restrict(self, spec):
        """Force a genome into a family the data can express.

        Deterministic: the same spec always maps to the same family, so
        reproducibility is preserved. The family is chosen by a stable hash of
        the spec, not by the RNG, so this cannot perturb the RNG stream.

        RETIREMENT (v5 fix 5): `self.expressible` already excludes formally
        retired families, so a mutation that lands on `satellite` or `sitting`
        is remapped here rather than being bred into the population. The
        remap is deterministic, so the same genome always lands on the same
        replacement family.
        """
        if spec.get("signal") in self.expressible:
            return spec
        import hashlib
        import json

        blob = json.dumps(spec, sort_keys=True, separators=(",", ":"))
        digest = int(hashlib.sha256(blob.encode()).hexdigest(), 16)
        spec = dict(spec)
        spec["signal"] = self.expressible[digest % len(self.expressible)]
        # The parameter set belongs to the family, so it must be rebuilt.
        from strategies import required_params

        params = {}
        for name, (lo, hi) in required_params(spec).items():
            if name in ("signal.lookback", "signal.range_bars", "signal.trend_bars",
                        "signal.bars", "signal.wallets", "signal.minutes", "filter.bars"):
                params[name] = int(round((lo + hi) / 2.0))
            else:
                params[name] = (lo + hi) / 2.0
        spec["params"] = params
        return spec

    def _breed(self, parents):
        roll = self.rng.random()
        if roll < 0.10:
            state = self.rng.getstate()
            spec = operators.random_genome(self.rng)
            return spec, {"parents": [], "operators": [], "seed": self.seed,
                          "repairs": [], "rng_state": _encode_state(state)}, "engine:immigration"
        if roll < 0.40:
            parent = self.rng.choice(parents)
            state = self.rng.getstate()
            child, record = operators.mutate(
                parent, self.rng, rate=self.mutation_rate,
                structural_rate=self.structural_rate,
            )
            record["parents"] = [parent]
            record["rng_state"] = _encode_state(state)
            return child, record, "engine:mutation"
        if roll < 0.70:
            a, b = self.rng.choice(parents), self.rng.choice(parents)
            state = self.rng.getstate()
            child, record = operators.crossover(a, b, self.rng)
            record["parents"] = [a, b]
            record["rng_state"] = _encode_state(state)
            return child, record, "engine:crossover"
        if roll < 0.90:
            parent = self.rng.choice(parents)
            state = self.rng.getstate()
            neighbours = operators.local_search(parent, self.rng)
            if neighbours:
                child, record = neighbours[0]
                record["parents"] = [parent]
                record["rng_state"] = _encode_state(state)
                return child, record, "engine:local_search"
            child, record = operators.mutate(parent, self.rng)
            record["parents"] = [parent]
            record["rng_state"] = _encode_state(state)
            return child, record, "engine:mutation"
        parent = self.rng.choice(parents)
        best = parents[0]
        state = self.rng.getstate()
        child, _velocity, record = operators.pso_step(parent, {}, parent, best, self.rng)
        record["parents"] = [parent, best]
        record["rng_state"] = _encode_state(state)
        return child, record, "engine:pso"
