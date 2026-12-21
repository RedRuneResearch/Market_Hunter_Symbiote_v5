"""Per-environment failure/exclusion ledger ("what NOT to do" memory).

Records explicit negative evidence per (regime_label, strategy_family) so any
strategy family that fails OOS validation in a regime is blocked from running
there and excluded from future search in that environment, narrowing the open
strategy space to untested or viable families.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from evo.retired_families import is_retired

DEFAULT_CANDIDATE_FAMILIES = (
    "vol_break",
    "bounce",
    "range_mean_reversion",
    "momentum_4h_1d",
    "funding_basis",
    "volatility_expansion",
    "deep_pool_memecoin_scalp",
)


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8") as out:
        json.dump(value, out, indent=2, sort_keys=True, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, path)


class RegimeExclusionLedger:
    """Persistent per-regime pass/exclusion ledger and open-space tracker."""

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else None
        self.data = {
            "schema": "regime_exclusions/1",
            "updated_at": time.time(),
            "regimes": {},
        }
        if self.path is not None and self.path.exists():
            self.load()

    def _bucket(self, regime_label: str) -> dict:
        key = str(regime_label)
        return self.data["regimes"].setdefault(
            key, {"passed": {}, "excluded": {}}
        )

    def record_failure(
        self,
        regime_label: str,
        strategy_family: str,
        *,
        reason: str,
        failed_gates=(),
        oos_metrics: dict | None = None,
    ) -> dict:
        """Record an explicit DO_NOT_RUN exclusion for (regime_label, strategy_family)."""
        bucket = self._bucket(regime_label)
        bucket["passed"].pop(strategy_family, None)
        entry = {
            "strategy_family": strategy_family,
            "regime_label": str(regime_label),
            "status": "DO_NOT_RUN",
            "reason": str(reason),
            "failed_gates": list(failed_gates),
            "oos_metrics": dict(oos_metrics or {}),
            "recorded_at": time.time(),
        }
        bucket["excluded"][strategy_family] = entry
        self.data["updated_at"] = time.time()
        return entry

    def record_pass(
        self,
        regime_label: str,
        strategy_family: str,
        *,
        status: str = "PASS_TO_PAPER",
        oos_metrics: dict | None = None,
    ) -> dict:
        """Record a passing strategy family in a regime (refused if already excluded)."""
        bucket = self._bucket(regime_label)
        if strategy_family in bucket["excluded"]:
            raise ValueError(
                f"{strategy_family!r} is EXCLUDED (DO_NOT_RUN) in {regime_label!r}"
            )
        entry = {
            "strategy_family": strategy_family,
            "regime_label": str(regime_label),
            "status": status,
            "oos_metrics": dict(oos_metrics or {}),
            "recorded_at": time.time(),
        }
        bucket["passed"][strategy_family] = entry
        self.data["updated_at"] = time.time()
        return entry

    def is_excluded(self, regime_label: str, strategy_family: str) -> bool:
        bucket = self.data["regimes"].get(str(regime_label))
        if not bucket:
            return False
        return strategy_family in bucket.get("excluded", {})

    def exclusion_reason(self, regime_label: str, strategy_family: str) -> str | None:
        bucket = self.data["regimes"].get(str(regime_label))
        if not bucket:
            return None
        entry = bucket.get("excluded", {}).get(strategy_family)
        return None if entry is None else entry.get("reason")

    def excluded_families(self, regime_label: str) -> list[str]:
        bucket = self.data["regimes"].get(str(regime_label))
        if not bucket:
            return []
        return sorted(bucket.get("excluded", {}).keys())

    def passed_families(self, regime_label: str) -> list[str]:
        bucket = self.data["regimes"].get(str(regime_label))
        if not bucket:
            return []
        return sorted(bucket.get("passed", {}).keys())

    def open_strategy_space(
        self,
        regime_label: str,
        candidate_families=None,
    ) -> list[str]:
        """Return candidate strategy families that are NOT excluded and NOT retired here."""
        candidates = (
            DEFAULT_CANDIDATE_FAMILIES
            if candidate_families is None
            else tuple(candidate_families)
        )
        excluded = set(self.excluded_families(regime_label))
        passed = set(self.passed_families(regime_label))
        return [
            fam
            for fam in candidates
            if fam not in excluded and fam not in passed and not is_retired(fam)
        ]

    def summary(self) -> dict:
        out = {}
        for regime_label, bucket in sorted(self.data["regimes"].items()):
            out[regime_label] = {
                "passed": sorted(bucket.get("passed", {}).keys()),
                "excluded": sorted(bucket.get("excluded", {}).keys()),
                "open_space": self.open_strategy_space(regime_label),
            }
        return out

    def save(self) -> None:
        if self.path is not None:
            _atomic_json(self.path, self.data)

    def load(self) -> "RegimeExclusionLedger":
        if self.path is not None and self.path.exists():
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if loaded.get("schema") != "regime_exclusions/1":
                raise ValueError("unknown regime_exclusions schema")
            self.data = loaded
        return self
