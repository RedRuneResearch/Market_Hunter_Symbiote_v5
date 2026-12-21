"""Environment memory: the market environments the engine has observed.

A strategy is only meaningful in the regime it was measured in. This memory
records the regime fingerprints the engine has seen and how strategies
performed in each, so a proposal can say "this was measured in a RANGE regime"
rather than "this backtested well".

It reuses the desk's own `RegimeRecognizer` and `AdaptiveStrategyController`
from `market_regime_adaptation`, so the engine and the shadow desk speak the
same regime vocabulary. No new regime model is invented here.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from market_regime_adaptation import (
    RegimeRecognizer,
    AdaptiveStrategyController,
    StrategyVersion,
)

FEATURES = ("trend", "volatility", "liquidity", "spread", "volume")


def _atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8") as out:
        json.dump(value, out, indent=2, sort_keys=True, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, path)


class EnvironmentMemory:
    """Persistent regime fingerprints and per-regime strategy outcomes."""

    def __init__(self, path):
        self.path = Path(path)
        self.snapshot_path = self.path.with_name("regimes.json")
        if self.snapshot_path.exists():
            self.control = AdaptiveStrategyController.load_snapshot(self.snapshot_path)
        else:
            self.control = AdaptiveStrategyController(
                RegimeRecognizer(FEATURES, match_radius=0.8, confirmations=3),
                min_episodes=20,
                minimum_win_bound=0.50,
                max_allowed_episode_loss=0.04,
            )
        self.observations = 0
        if self.path.exists():
            self.observations = json.loads(self.path.read_text(encoding="utf-8")).get(
                "observations", 0
            )

    def observe(self, features):
        """Observe one market fingerprint. Returns the regime detection."""
        detection = self.control.recognizer.observe(features)
        self.observations += 1
        return detection

    def register_strategy(self, strategy_id, optimizer_version=1, configuration_id=None):
        if strategy_id in self.control.strategies:
            return
        self.control.register_strategy(
            StrategyVersion(strategy_id, optimizer_version, configuration_id or strategy_id)
        )

    def record_outcome(self, regime_id, strategy_id, net_return):
        """Record one completed episode's outcome in a regime."""
        self.register_strategy(strategy_id)
        self.control.record_outcome(regime_id, strategy_id, float(net_return))

    def regimes(self):
        return sorted(self.control.recognizer.regimes)

    def save(self):
        self.control.save_snapshot(self.snapshot_path)
        _atomic_json(self.path, {"schema": "env_memory/1", "observations": self.observations,
                                 "features": list(FEATURES)})

    def summary(self):
        return {
            "regimes_observed": len(self.control.recognizer.regimes),
            "observations": self.observations,
            "regime_ids": self.regimes(),
        }
