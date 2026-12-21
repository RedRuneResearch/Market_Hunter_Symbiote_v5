"""Market-regime adaptation layer for versioned optimizers (research / paper mode).

No price feed, broker access, orders, or autonomous deployment. Feature inputs
must be normalized using past-only market data. For trading purposes, register
only reviewed, immutable strategy/version IDs; this controller never executes code.

Integration: hand off Decision.regime_id and regime-specific historical segments
to a fresh RecordingProblem and an EvolvingGeneticAlgorithm. Evaluate new
strategies out-of-sample before adding outcomes with record_outcome().
"""

from __future__ import annotations

from collections import deque
import json
from pathlib import Path
from dataclasses import dataclass, field
from math import isfinite, sqrt
from statistics import mean
from typing import Mapping


def euclidean(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


@dataclass
class MarketRegime:
    id: str
    centroid: tuple[float, ...]
    observations: int = 0

    def incorporate(self, vector: tuple[float, ...], rate: float = 0.03) -> None:
        self.centroid = tuple((1 - rate) * a + rate * b
                              for a, b in zip(self.centroid, vector))
        self.observations += 1


@dataclass(frozen=True)
class RegimeDetection:
    regime_id: str | None
    status: str  # STABLE, TRANSITION, or NOVEL
    distance: float | None


class RegimeRecognizer:
    """Online nearest-fingerprint detector with switching confirmation.

    Unfamiliar regimes are saved as new prototypes only after a consistent
    sequence of observations. This is an intentionally simple starting point,
    not a statistically calibrated drift detector.
    """

    def __init__(self, features: tuple[str, ...], *,
                 match_radius: float = 0.8, confirmations: int = 3):
        if not features or len(set(features)) != len(features):
            raise ValueError("features must be nonempty and distinct")
        if match_radius <= 0 or confirmations < 1:
            raise ValueError("invalid recognizer settings")
        self.features = features
        self.radius = match_radius
        self.confirmations = confirmations
        self.regimes: dict[str, MarketRegime] = {}
        self.active: str | None = None
        self._pending_id: str | None = None
        self._pending_vector: tuple[float, ...] | None = None
        self._pending_count = 0
        self._next_id = 1

    def observe(self, signals: Mapping[str, float]) -> RegimeDetection:
        vector = tuple(float(signals[name]) for name in self.features)
        if not all(isfinite(v) for v in vector):
            raise ValueError("market signals must be finite")
        nearest_id = None
        nearest_distance = float("inf")
        for name, regime in self.regimes.items():
            d = euclidean(vector, regime.centroid)
            if d < nearest_distance:
                nearest_id, nearest_distance = name, d
        recognized = nearest_id if nearest_distance <= self.radius else None

        if recognized == self.active and recognized is not None:
            self._clear_pending()
            self.regimes[recognized].incorporate(vector)
            return RegimeDetection(recognized, "STABLE", nearest_distance)

        if recognized is not None:
            pending_match = self._pending_id == recognized
            label = recognized
        else:
            # A novel fingerprint must remain similar to its initial examples.
            pending_match = (self._pending_id == "__novel__" and
                             self._pending_vector is not None and
                             euclidean(vector, self._pending_vector) <= self.radius)
            label = "__novel__"

        if pending_match:
            self._pending_count += 1
            if label == "__novel__" and self._pending_vector is not None:
                n = self._pending_count
                self._pending_vector = tuple(((n - 1) * x + y) / n
                                             for x, y in zip(self._pending_vector, vector))
        else:
            self._pending_id = label
            self._pending_vector = vector
            self._pending_count = 1

        if self._pending_count < self.confirmations:
            return RegimeDetection(None, "TRANSITION", None if recognized is None
                                   else nearest_distance)

        if recognized is None:
            recognized = f"regime-{self._next_id}"
            self._next_id += 1
            self.regimes[recognized] = MarketRegime(
                recognized, self._pending_vector or vector, self._pending_count
            )
            status = "NOVEL"
        else:
            status = "STABLE"
            self.regimes[recognized].incorporate(vector)
        self.active = recognized
        self._clear_pending()
        return RegimeDetection(recognized, status, 0.0 if status == "NOVEL"
                               else nearest_distance)

    def _clear_pending(self) -> None:
        self._pending_id = None
        self._pending_vector = None
        self._pending_count = 0


def wilson_lower_bound(wins: int, count: int, z: float = 1.645) -> float:
    """One-sided approximate 95% lower bound on win probability.

    Assumes independent outcomes; correlated trades require grouping into
    independent sessions or suitably separated evaluation episodes.
    """
    if count < 1:
        return 0.0
    p = wins / count
    z2 = z * z
    return max(0.0, (p + z2 / (2 * count) - z *
                     sqrt(p * (1 - p) / count + z2 / (4 * count * count))) /
               (1 + z2 / count))


@dataclass(frozen=True)
class StrategyVersion:
    """Approved version identifier, not executable trading code."""
    strategy_id: str
    optimizer_version: int
    configuration_id: str


@dataclass
class RegimePerformance:
    returns: deque[float] = field(default_factory=lambda: deque(maxlen=120))

    def record(self, net_return: float) -> None:
        if not isfinite(net_return):
            raise ValueError("net return must be finite")
        self.returns.append(float(net_return))

    @property
    def episodes(self) -> int:
        return len(self.returns)

    @property
    def wins(self) -> int:
        return sum(value > 0 for value in self.returns)

    @property
    def lower_win_bound(self) -> float:
        return wilson_lower_bound(self.wins, self.episodes)

    @property
    def mean_net_return(self) -> float:
        return mean(self.returns) if self.returns else 0.0

    @property
    def worst_net_return(self) -> float:
        return min(self.returns, default=0.0)


@dataclass(frozen=True)
class Decision:
    action: str   # PAPER_USE, RESEARCH, or HOLD
    regime_id: str | None
    strategy_id: str | None
    reason: str
    score: float | None = None


class AdaptiveStrategyController:
    """Auditable regime-to-strategy router for paper-trading research.

    A strategy needs repeated independently validated net-positive episodes
    before it can be used by the paper policy. Unproven or shifting conditions
    return RESEARCH / HOLD, never a broker order.
    """

    def __init__(self, recognizer: RegimeRecognizer, *,
                 min_episodes: int = 20,
                 minimum_win_bound: float = 0.5,
                 max_allowed_episode_loss: float = 0.04,
                 switch_cooldown_bars: int = 4,
                 improvement_margin: float = 0.001):
        if min_episodes < 1 or not 0 <= minimum_win_bound <= 1:
            raise ValueError("invalid evidence thresholds")
        if max_allowed_episode_loss <= 0 or switch_cooldown_bars < 0:
            raise ValueError("invalid risk / cooldown thresholds")
        self.recognizer = recognizer
        self.min_episodes = min_episodes
        self.minimum_win_bound = minimum_win_bound
        self.max_allowed_episode_loss = max_allowed_episode_loss
        self.switch_cooldown_bars = switch_cooldown_bars
        self.improvement_margin = improvement_margin
        self.strategies: dict[str, StrategyVersion] = {}
        self.records: dict[tuple[str, str], RegimePerformance] = {}
        self.active_strategy: str | None = None
        self.active_regime: str | None = None
        self._bars_since_switch = switch_cooldown_bars
        self.events: list[Decision] = []

    def register_strategy(self, version: StrategyVersion) -> None:
        if version.strategy_id in self.strategies:
            raise ValueError("strategy IDs are immutable and must be unique")
        self.strategies[version.strategy_id] = version

    def record_outcome(self, regime_id: str, strategy_id: str,
                       net_return_after_costs: float) -> None:
        """Record ONE completed independent evaluation episode.

        Caller must know which regime prevailed when the strategy decision
        was made; avoid looking ahead at information available only after it.
        """
        if strategy_id not in self.strategies:
            raise ValueError("unknown strategy")
        if regime_id not in self.recognizer.regimes:
            raise ValueError("unknown regime")
        self.records.setdefault((regime_id, strategy_id), RegimePerformance()).record(
            net_return_after_costs
        )

    def eligible(self, regime: str, strategy: str) -> bool:
        record = self.records.get((regime, strategy))
        return bool(record and record.episodes >= self.min_episodes
                    and record.lower_win_bound >= self.minimum_win_bound
                    and record.mean_net_return > 0
                    and record.worst_net_return >= -self.max_allowed_episode_loss)

    def save_snapshot(self, path: str | Path) -> None:
        """Save regime fingerprints and strategy track records between sessions.

        Snapshots contain data/IDs only, not executable trading code.
        For deployment, add integrity checks and single-writer coordination.
        """
        recognizer = self.recognizer
        data = {
            "format_version": 1,
            "recognizer": {
                "features": list(recognizer.features),
                "match_radius": recognizer.radius,
                "confirmations": recognizer.confirmations,
                "regimes": [
                    {"id": r.id, "centroid": list(r.centroid),
                     "observations": r.observations}
                    for r in recognizer.regimes.values()
                ],
                "active": recognizer.active,
                "next_id": recognizer._next_id,
            },
            "settings": {
                "min_episodes": self.min_episodes,
                "minimum_win_bound": self.minimum_win_bound,
                "max_allowed_episode_loss": self.max_allowed_episode_loss,
                "switch_cooldown_bars": self.switch_cooldown_bars,
                "improvement_margin": self.improvement_margin,
            },
            "strategies": [vars(s) for s in self.strategies.values()],
            "records": [
                {"regime_id": regime, "strategy_id": strategy,
                 "returns": list(record.returns)}
                for (regime, strategy), record in self.records.items()
            ],
        }
        destination = Path(path)
        temporary = destination.with_name(destination.name + ".tmp")
        temporary.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
        temporary.replace(destination)

    @classmethod
    def load_snapshot(cls, path: str | Path) -> AdaptiveStrategyController:
        """Restore previously saved data; no source code is loaded/executed."""
        data = json.loads(Path(path).read_text())
        if data.get("format_version") != 1:
            raise ValueError("Unknown strategy snapshot format")
        config = data["recognizer"]
        recognizer = RegimeRecognizer(
            tuple(config["features"]),
            match_radius=config["match_radius"],
            confirmations=config["confirmations"],
        )
        for item in config["regimes"]:
            if len(item["centroid"]) != len(recognizer.features):
                raise ValueError("Corrupted feature dimensions")
            recognizer.regimes[item["id"]] = MarketRegime(
                item["id"], tuple(item["centroid"]), item["observations"]
            )
        recognizer.active = config["active"]
        recognizer._next_id = config["next_id"]
        controller = cls(recognizer, **data["settings"])
        for item in data["strategies"]:
            controller.register_strategy(StrategyVersion(**item))
        for item in data["records"]:
            for value in item["returns"]:
                controller.record_outcome(
                    item["regime_id"], item["strategy_id"], value
                )
        # Do not instantly resume a previous live/paper choice after restart:
        # it must be recognized and verified against current market features.
        return controller

    def decide(self, signals: Mapping[str, float]) -> Decision:
        detected = self.recognizer.observe(signals)
        self._bars_since_switch += 1
        if detected.regime_id is None:
            decision = Decision("HOLD", None, None,
                                "Market regime is changing; confirmation pending")
        else:
            regime = detected.regime_id
            proven = [sid for sid in self.strategies if self.eligible(regime, sid)]
            if not proven:
                self.active_strategy = None
                self.active_regime = None
                decision = Decision("RESEARCH", regime, None,
                                    "No sufficiently validated strategy for this regime")
            else:
                best_id = max(proven, key=lambda sid: self.records[(regime, sid)].mean_net_return)
                best_score = self.records[(regime, best_id)].mean_net_return
                active_valid = (self.active_regime == regime and
                                self.active_strategy in proven)
                if active_valid:
                    current_score = self.records[(regime, self.active_strategy)].mean_net_return
                    if (self._bars_since_switch < self.switch_cooldown_bars or
                            best_score < current_score + self.improvement_margin):
                        best_id = self.active_strategy
                        best_score = current_score
                if self.active_strategy != best_id or self.active_regime != regime:
                    self._bars_since_switch = 0
                self.active_strategy = best_id
                self.active_regime = regime
                decision = Decision("PAPER_USE", regime, best_id,
                                    "Selected from independently evaluated strategy versions",
                                    best_score)
        self.events.append(decision)
        return decision


if __name__ == "__main__":
    # Illustrative normalized market fingerprints and independent results;
    # there is deliberately no broker integration or order submission.
    detector = RegimeRecognizer(("trend", "volatility", "liquidity"), confirmations=3)
    ctl = AdaptiveStrategyController(detector, min_episodes=20)
    ctl.register_strategy(StrategyVersion("trend-v1", 1, "params-a"))
    ctl.register_strategy(StrategyVersion("trend-v2", 2, "params-b"))
    for _ in range(3):
        first = ctl.decide({"trend": 0.4, "volatility": -0.4, "liquidity": 0.2})
    assert first.regime_id == "regime-1"
    assert first.action == "RESEARCH"
    for _ in range(25):
        ctl.record_outcome("regime-1", "trend-v1", 0.004)
    selected = ctl.decide({"trend": 0.4, "volatility": -0.4, "liquidity": 0.2})
    assert selected.action == "PAPER_USE"
    assert selected.strategy_id == "trend-v1"
    print("Known conditions:", selected)
    for _ in range(3):
        change = ctl.decide({"trend": -0.8, "volatility": 1.2, "liquidity": -0.6})
    assert change.regime_id == "regime-2"
    assert change.action == "RESEARCH"
    print("New conditions:", change)
    print("Five wins out of five Wilson lower bound:", round(wilson_lower_bound(5, 5), 3))
    print("Two wins out of seven Wilson lower bound:", round(wilson_lower_bound(2, 7), 3))
